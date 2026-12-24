"""Детерминированный нормализатор сырого JSON прайсов в формат таблицы offers (БД).

Не вызывает LLM: при обновлении правил (rules/v1.json -> v2.json) весь архив
extracted/*.json пересчитывается за доли секунды.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from parser.schemas import (
    default_conditions,
    default_page_conditions,
    validate_offer_record,
)

DEFAULT_RULES_PATH = Path(__file__).parent / "rules" / "v1.json"

NUMBER_RE = re.compile(r"\d+(?:[\s\u00a0]\d{3})*(?:[.,]\d+)?")
RANGE_RE = re.compile(
    r"(?:от\s*)?(\d+(?:[\s\u00a0]\d{3})*(?:[.,]\d+)?)\s*(?:[-–—]|до)\s*(\d+(?:[\s\u00a0]\d{3})*(?:[.,]\d+)?)",
    re.IGNORECASE,
)


def load_rules(rules_path: Path | None = None) -> dict[str, Any]:
    path = rules_path or DEFAULT_RULES_PATH
    return json.loads(path.read_text(encoding="utf-8"))


def _norm_text(text: str | None) -> str:
    if not text:
        return ""
    return re.sub(r"[\s\u00a0]+", " ", text).strip().casefold()


def _is_known(text: str | None) -> bool:
    norm = _norm_text(text)
    return bool(norm) and norm != "unknown"


def _matches_any(text: str, patterns: list[str]) -> bool:
    return any(re.search(pat, text, flags=re.IGNORECASE) for pat in patterns)


def _parse_number(raw_num: str) -> float:
    cleaned = re.sub(r"[\s\u00a0]+", "", raw_num).replace(",", ".")
    return float(cleaned)


def _extract_numbers(text: str) -> list[float]:
    return [_parse_number(match.group(0)) for match in NUMBER_RE.finditer(text)]


def _normalize_currency(price_raw: str | None, page_currency: str) -> str:
    combined = f"{price_raw or ''} {page_currency or ''}".casefold()
    if any(tok in combined for tok in ("₽", "руб", "rub", "р.")):
        return "RUB"
    if "$" in combined or "usd" in combined:
        return "USD"
    if "€" in combined or "eur" in combined:
        return "EUR"
    return "RUB"


def _is_pure_part(service_norm: str, rules: dict[str, Any]) -> bool:
    if any(verb in service_norm for verb in rules["service_action_verbs"]):
        return False
    return _matches_any(service_norm, rules["pure_part_patterns"])


def _is_non_laptop_device(service_norm: str, rules: dict[str, Any]) -> bool:
    # Если явно упомянут ноутбук/ультрабук/нетбук/macbook — не отбрасываем
    if re.search(r"\b(?:ноутбук\w*|ультрабук\w*|нетбук\w*|macbook|макбук\w*)\b", service_norm):
        return False
    return _matches_any(service_norm, rules.get("non_laptop_device_patterns", []))


def _match_operation(service_norm: str, rules: dict[str, Any]) -> str | None:
    if _is_pure_part(service_norm, rules) or _is_non_laptop_device(service_norm, rules):
        return None
    matched: list[str] = []
    for op_code, op_cfg in rules["operations"].items():
        excl = op_cfg.get("exclude_patterns", [])
        if excl and _matches_any(service_norm, excl):
            continue
        if _matches_any(service_norm, op_cfg["patterns"]):
            matched.append(op_code)
    if not matched:
        return None
    if rules.get("reject_composite_operations") and len(matched) > 1:
        return None
    return matched[0]


def _classify_unit(
    unit_raw: str,
    service_norm: str,
    price_raw: str | None,
    evidence_quote: str,
    rules: dict[str, Any],
) -> str:
    price_norm = _norm_text(price_raw)
    unit_norm = _norm_text(unit_raw)
    combined_non_service = f"{unit_norm} {service_norm} {price_norm}".strip()
    for unit_code in ("per_hour", "per_item"):
        if _matches_any(combined_non_service, rules["unit_patterns"][unit_code]):
            return unit_code
    if rules.get("require_explicit_per_service"):
        grounded_text = f"{service_norm} {price_norm} {_norm_text(evidence_quote)}".strip()
        if _matches_any(grounded_text, rules["unit_patterns"]["per_service"]):
            return "per_service"
        return "unknown"
    if _matches_any(combined_non_service, rules["unit_patterns"]["per_service"]):
        return "per_service"
    return "unknown"


def _classify_scope(
    service_norm: str,
    condition_norm: str,
    parts_note_norm: str,
    pricing_note_norm: str,
    operation_code: str | None,
    rules: dict[str, Any],
) -> tuple[str, str]:
    """Возвращает (work_scope, parts_condition)."""
    if _matches_any(service_norm, rules["scope_patterns"]["diagnostics_only"]):
        return "diagnostics_only", "unknown"
    if _matches_any(service_norm, rules["scope_patterns"]["callout_only"]):
        return "callout_only", "unknown"

    item_text = f"{service_norm} {condition_norm}".strip()
    if _matches_any(item_text, rules["scope_patterns"]["work_only"]):
        return "work_only", "excluded"
    if _matches_any(item_text, rules["scope_patterns"]["with_parts"]):
        return "with_parts", "included"

    # Программные услуги (Windows) не наследуют общую оговорку про аппаратные запчасти/комплектующие
    if operation_code in set(rules.get("software_operations", [])):
        return "unknown", "unknown"

    # Если в самой строке нет указания, проверяем общую заметку страницы о деталях (и pricing_note)
    page_parts_text = " ".join(t for t in (parts_note_norm, pricing_note_norm) if _is_known(t))
    if page_parts_text:
        if _matches_any(page_parts_text, rules["scope_patterns"]["work_only"]):
            return "work_only", "excluded"
        if _matches_any(page_parts_text, rules["scope_patterns"]["with_parts"]):
            return "with_parts", "included"

    return "unknown", "unknown"


def _classify_price(
    price_raw: str | None,
    condition_norm: str,
    service_norm: str,
    page_conditions: dict[str, str],
    rules: dict[str, Any],
) -> tuple[str, float | None, float | None, str]:
    """Возвращает (price_type, price_min, price_max, zero_condition)."""
    price_patterns = rules["price_patterns"]
    price_norm = _norm_text(price_raw)

    if not price_norm or price_norm in ("-", "—", "–", "unknown", "н/д", "нет цены"):
        return "missing", None, None, "unknown"

    # Отсекаем длительность выполнения ("30 мин", "2 часа"), если нет валюты
    if _matches_any(price_norm, rules.get("duration_only_patterns", [])):
        return "missing", None, None, "unknown"

    if _matches_any(price_norm, price_patterns["negotiable"]):
        return "negotiable", None, None, "unknown"

    # Проверка бесплатных предложений и «нуля при условии»
    is_free_price = _matches_any(price_norm, price_patterns["free"]) or bool(
        re.search(r"(?:^|\s)0(?:[.,]0+)?\s*(?:руб\.?|р\.?|₽)(?=\s|$|[.,;)])", price_norm)
    )
    if is_free_price:
        relevant_notes = [price_norm, condition_norm]
        if _matches_any(service_norm, rules["scope_patterns"]["diagnostics_only"]):
            relevant_notes.append(_norm_text(page_conditions.get("diagnostics_note")))
        if _matches_any(service_norm, rules["scope_patterns"]["callout_only"]):
            relevant_notes.append(_norm_text(page_conditions.get("callout_note")))
        combined_cond = " ".join(n for n in relevant_notes if _is_known(n))

        if combined_cond and _matches_any(
            combined_cond, price_patterns["zero_conditional_markers"]
        ):
            # Сохраняем исходную формулировку условия (приоритет: текст самой цены -> заметка страницы -> condition_raw)
            if _matches_any(price_norm, price_patterns["zero_conditional_markers"]):
                raw_zero_note: Any = price_raw
            elif _matches_any(
                service_norm, rules["scope_patterns"]["diagnostics_only"]
            ) and _is_known(page_conditions.get("diagnostics_note")):
                raw_zero_note = page_conditions.get("diagnostics_note")
            elif _matches_any(
                service_norm, rules["scope_patterns"]["callout_only"]
            ) and _is_known(page_conditions.get("callout_note")):
                raw_zero_note = page_conditions.get("callout_note")
            else:
                raw_zero_note = condition_norm
            return "zero_conditional", 0.0, 0.0, str(raw_zero_note)
        return "exact", 0.0, 0.0, "unknown"

    # Диапазон: "1500 - 3000" или "от 1500 до 3000"
    range_match = RANGE_RE.search(price_norm)
    if range_match:
        low = _parse_number(range_match.group(1))
        high = _parse_number(range_match.group(2))
        if low > high:
            low, high = high, low
        return "range", low, high, "unknown"

    nums = _extract_numbers(price_norm)
    if not nums:
        # Нестандартная текстовая формулировка без чисел
        return "negotiable", None, None, "unknown"

    first_num = nums[0]

    # Верхняя граница без нижней («до 1500 ₽», «не более 1500», «<= 1500») не является точной ценой
    upper_bound_markers = price_patterns.get(
        "upper_bound_markers",
        [
            r"(?:^|\s)до\s+\d",
            r"\bне\s+(?:более|выше)\s+\d",
            r"(?:<=|≤)\s*\d",
        ],
    )
    if _matches_any(price_norm, upper_bound_markers):
        return "range", 0.0, first_num, "unknown"

    # Явный маркер нижней границы («от», «>=», «не менее», «от N+») или ориентировочной оценки
    lower_bound_markers = [
        *price_patterns["from_markers"],
        r"(?:>=|≥)\s*\d",
        r"\bне\s+ниже\s+\d",
    ]
    if _matches_any(price_norm, lower_bound_markers):
        return "from", first_num, None, "unknown"

    # Скрытая цена «от» из условия записи или общей оговорки страницы («стартовые расценки»)
    pricing_note_norm = _norm_text(page_conditions.get("pricing_note"))
    if _matches_any(condition_norm, price_patterns["page_starting_price_markers"]) or (
        _is_known(pricing_note_norm)
        and _matches_any(pricing_note_norm, price_patterns["page_starting_price_markers"])
    ):
        return "from", first_num, None, "unknown"

    return "exact", first_num, first_num, "unknown"


def _accept_page_note(note_key: str, note_val: str | None, rules: dict[str, Any]) -> bool:
    if not _is_known(note_val):
        return False
    filters = rules.get("page_condition_filters", {})
    pats = filters.get(note_key)
    if not pats:
        return True
    return _matches_any(_norm_text(note_val), pats)


def _build_conditions(
    service_norm: str,
    condition_raw: str,
    parts_condition: str,
    zero_condition: str,
    page_conditions: dict[str, str],
    rules: dict[str, Any],
) -> dict[str, str]:
    conds = default_conditions()
    conds["parts"] = parts_condition
    conds["zero_condition"] = zero_condition

    if _accept_page_note("callout_note", page_conditions.get("callout_note"), rules):
        conds["callout"] = page_conditions["callout_note"]
    if _accept_page_note("diagnostics_note", page_conditions.get("diagnostics_note"), rules):
        conds["diagnostics"] = page_conditions["diagnostics_note"]
    if _accept_page_note("disassembly_note", page_conditions.get("disassembly_note"), rules):
        conds["disassembly"] = page_conditions["disassembly_note"]
    if _accept_page_note("min_order_note", page_conditions.get("min_order_note"), rules):
        conds["min_order"] = page_conditions["min_order_note"]
    if _accept_page_note("surcharges_note", page_conditions.get("surcharges_note"), rules):
        conds["surcharges"] = page_conditions["surcharges_note"]

    # Распространяем условие бесплатной диагностики/выезда на все строки прайса страницы
    if conds["zero_condition"] == "unknown" and rules.get("propagate_page_zero_condition"):
        zm = rules["price_patterns"]["zero_conditional_markers"]
        for note_key in ("diagnostics_note", "callout_note"):
            note_val = page_conditions.get(note_key)
            if _is_known(note_val) and _matches_any(_norm_text(note_val), zm):
                conds["zero_condition"] = str(note_val)
                break

    cond_norm = _norm_text(condition_raw)
    combined_disasm = f"{service_norm} {cond_norm}".strip()
    cp = rules["condition_patterns"]

    if conds["disassembly"] == "unknown" and _is_known(combined_disasm):
        if _matches_any(combined_disasm, cp["disassembly_included"]):
            conds["disassembly"] = "included"
        elif _matches_any(combined_disasm, cp["disassembly_excluded"]):
            conds["disassembly"] = "excluded"

    if conds["min_order"] == "unknown" and _is_known(cond_norm):
        for pat in cp["min_order"]:
            m = re.search(pat, cond_norm, flags=re.IGNORECASE)
            if m:
                conds["min_order"] = m.group(0)
                break

    if conds["surcharges"] == "unknown" and _is_known(cond_norm) and _matches_any(cond_norm, cp["surcharges"]):
        conds["surcharges"] = condition_raw

    return conds


def _assess_comparability(
    *,
    is_pure_part: bool,
    is_non_laptop: bool,
    operation_code: str | None,
    price_type: str,
    work_scope: str,
    security_flags: dict[str, Any] | None = None,
) -> tuple[bool, str | None]:
    if security_flags and (
        security_flags.get("injection_suspect") or security_flags.get("price_grounded") is False
    ):
        return False, "ungrounded_or_injection_suspect"
    if is_pure_part:
        return False, "part_only_not_service"
    if is_non_laptop:
        return False, "non_laptop_device"
    if operation_code is None:
        return False, "out_of_target_operations"
    if price_type in ("missing", "negotiable"):
        return False, f"price_type_{price_type}"
    if price_type == "range":
        return False, "price_range_only"
    if price_type == "from":
        return False, "lower_bound_only"
    if work_scope == "unknown":
        return False, "unknown_work_scope"
    return True, None


def _coerce_extracted_input(data: Any) -> dict[str, Any]:
    """Принимает как новый extracted.json (объект), так и старый JSON-массив из parser_0_4.py."""
    if isinstance(data, list):
        items = [
            {
                "service_raw": row.get("service_raw") or row.get("service") or "",
                "price_raw": row.get("price_raw"),
                "unit_raw": row.get("unit_raw", "unknown"),
                "condition_raw": row.get("condition_raw", "unknown"),
                "evidence_quote": row.get("evidence_quote", "unknown"),
            }
            for row in data
        ]
        return {
            "llm_model": "qwen3.5:4b-q4_K_M",
            "source_file": "",
            "source_url": None,
            "source_meta": {},
            "page_currency": "RUB",
            "page_conditions": default_page_conditions(),
            "items": items,
        }
    if isinstance(data, dict) and "items" in data:
        return data
    raise ValueError("Неподдерживаемый формат входного JSON для нормализатора.")


def normalize_single_item(
    item: dict[str, Any],
    *,
    doc: dict[str, Any],
    page_conditions: dict[str, str],
    page_currency: str,
    active_rules: dict[str, Any],
    is_excluded_url: bool,
    laptop_ops_on_page: set[str],
    parsed_at: str,
) -> dict[str, Any] | None:
    """Нормализует одну позицию услуги из extracted.json в запись формата offers."""
    service_raw = (item.get("service_raw") or item.get("service") or "").strip()
    if not service_raw:
        return None

    price_raw = item.get("price_raw")
    unit_raw = item.get("unit_raw") or "unknown"
    condition_raw = item.get("condition_raw") or "unknown"
    evidence_quote = item.get("evidence_quote") or "unknown"

    service_norm = _norm_text(service_raw)
    condition_norm = _norm_text(condition_raw)
    parts_note_norm = _norm_text(page_conditions.get("parts_note"))
    pricing_note_norm = _norm_text(page_conditions.get("pricing_note"))

    is_part = _is_pure_part(service_norm, active_rules)
    is_non_laptop = _is_non_laptop_device(service_norm, active_rules)
    operation_code = None if is_excluded_url else _match_operation(service_norm, active_rules)
    if (
        operation_code is not None
        and operation_code in laptop_ops_on_page
        and re.search(r"\b(?:компьютер\w*|пк)\b", service_norm)
        and not re.search(
            r"\b(?:ноутбук\w*|ультрабук\w*|нетбук\w*|macbook|макбук\w*)\b", service_norm
        )
    ):
        operation_code = None
        is_non_laptop = True

    unit = _classify_unit(unit_raw, service_norm, price_raw, evidence_quote, active_rules)
    work_scope, parts_cond = _classify_scope(
        service_norm, condition_norm, parts_note_norm, pricing_note_norm, operation_code, active_rules
    )
    price_type, price_min, price_max, zero_cond = _classify_price(
        price_raw, condition_norm, service_norm, page_conditions, active_rules
    )
    conditions = _build_conditions(
        service_norm, condition_raw, parts_cond, zero_cond, page_conditions, active_rules
    )
    currency = _normalize_currency(price_raw, page_currency)

    security_flags = item.get("security_flags")
    is_comparable, incomparable_reason = _assess_comparability(
        is_pure_part=is_part,
        is_non_laptop=is_non_laptop,
        operation_code=operation_code,
        price_type=price_type,
        work_scope=work_scope,
        security_flags=security_flags,
    )

    condition_parts = [
        txt
        for txt in (
            condition_raw if _is_known(condition_raw) else "",
            page_conditions.get("pricing_note")
            if price_type == "from" and _is_known(page_conditions.get("pricing_note"))
            else "",
        )
        if txt
    ]
    condition_text = "; ".join(condition_parts) if condition_parts else None

    offer: dict[str, Any] = {
        "source_file": doc.get("source_file", ""),
        "source_url": doc.get("source_url"),
        "source_meta": doc.get("source_meta", {}),
        "operation_code": operation_code,
        "raw_operation": service_raw,
        "raw_price": price_raw,
        "price_type": price_type,
        "price_min": price_min,
        "price_max": price_max,
        "currency": currency,
        "unit": unit,
        "work_scope": work_scope,
        "conditions": conditions,
        "condition_text": condition_text,
        "evidence_quote": evidence_quote if _is_known(evidence_quote) else None,
        "security_flags": security_flags,
        "is_comparable": is_comparable,
        "incomparable_reason": incomparable_reason,
        "rule_version": active_rules["rule_version"],
        "llm_model": doc.get("llm_model"),
        "parsed_at": parsed_at,
    }
    validate_offer_record(offer)
    return offer


def normalize_extracted_payload(
    extracted_data: Any,
    *,
    rules: dict[str, Any] | None = None,
    rules_path: Path | None = None,
) -> list[dict[str, Any]]:
    """Нормализует один extracted.json в список записей формата таблицы offers."""
    active_rules = rules if rules is not None else load_rules(rules_path)
    doc = _coerce_extracted_input(extracted_data)

    page_conditions = doc.get("page_conditions") or default_page_conditions()
    page_currency = doc.get("page_currency", "RUB")
    parsed_at = datetime.now(UTC).isoformat()

    source_url = doc.get("source_url") or ""
    is_excluded_url = bool(
        source_url and _matches_any(source_url, active_rules.get("excluded_url_patterns", []))
    )
    if is_excluded_url:
        page_conditions = default_page_conditions()

    # Предвычисляем, по каким операциям на странице есть явные ноутбучные строки (чтобы отделять раздел ПК)
    laptop_ops_on_page: set[str] = set()
    if active_rules.get("exclude_desktop_when_page_has_laptop") and not is_excluded_url:
        for raw_item in doc["items"]:
            sn = _norm_text(raw_item.get("service_raw") or raw_item.get("service"))
            if sn and re.search(r"\b(?:ноутбук\w*|ультрабук\w*|нетбук\w*|macbook|макбук\w*)\b", sn):
                op = _match_operation(sn, active_rules)
                if op:
                    laptop_ops_on_page.add(op)

    offers: list[dict[str, Any]] = []
    # Ключ дедупликации учитывает единицу, состав и условие, чтобы разные тарифы с одной суммой не склеивались
    seen_page_items: dict[tuple[str, str | None, str, str, str], int] = {}

    for item in doc["items"]:
        offer = normalize_single_item(
            item,
            doc=doc,
            page_conditions=page_conditions,
            page_currency=page_currency,
            active_rules=active_rules,
            is_excluded_url=is_excluded_url,
            laptop_ops_on_page=laptop_ops_on_page,
            parsed_at=parsed_at,
        )
        if offer is None:
            continue

        service_norm = _norm_text(offer["raw_operation"])
        price_key = _norm_text(offer["raw_price"]) or None
        cond_key = _norm_text(item.get("condition_raw")) if _is_known(item.get("condition_raw")) else ""
        dedup_key = (service_norm, price_key, offer["unit"], offer["work_scope"], cond_key)
        if dedup_key in seen_page_items:
            continue

        # Если есть такая же строка без цены — отдаём приоритет строке с ценой
        if offer["price_type"] != "missing":
            for existing_key in [
                k
                for k in seen_page_items
                if k[0] == service_norm
                and k[1] is None
                and k[4] in ("", cond_key)
            ]:
                replace_idx = seen_page_items.pop(existing_key)
                offers[replace_idx] = None  # type: ignore[assignment]
        elif any(
            k[0] == service_norm and k[1] is not None and k[4] in ("", cond_key)
            for k in seen_page_items
        ):
            continue

        seen_page_items[dedup_key] = len(offers)
        offers.append(offer)

    return [o for o in offers if o is not None]


def main() -> None:
    cli = argparse.ArgumentParser(
        description="Нормализация сырого extracted JSON в формат таблицы offers (без LLM)."
    )
    cli.add_argument("input_json", type=Path, help="Входной extracted JSON файл")
    cli.add_argument(
        "-o",
        "--output",
        type=Path,
        default=None,
        help="Выходной JSONL файл (по умолчанию <input_json>.normalized.jsonl)",
    )
    cli.add_argument(
        "--rules",
        type=Path,
        default=DEFAULT_RULES_PATH,
        help="Путь к JSON-файлу правил (по умолчанию parser/rules/v1.json)",
    )
    args = cli.parse_args()

    raw_data = json.loads(args.input_json.read_text(encoding="utf-8"))
    offers = normalize_extracted_payload(raw_data, rules_path=args.rules)

    output_path = args.output or args.input_json.with_suffix(".normalized.jsonl")
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("w", encoding="utf-8") as out:
        for offer in offers:
            out.write(json.dumps(offer, ensure_ascii=False) + "\n")

    comparable_count = sum(1 for o in offers if o["is_comparable"])
    print(
        f"Нормализовано {len(offers)} записей (сопоставимых: {comparable_count}) -> {output_path}"
    )


if __name__ == "__main__":
    main()
