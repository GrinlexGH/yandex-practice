"""Генерация выборки для ручного эталона, оценка точности и расчёт сценария 10–15 компаний.

Поддерживает оба формата входных данных:
- CSV-экспорт из PostgreSQL (`pipeline.cli analyze` -> `offers_snap1_v1.csv`);
- JSONL из `parser.batch normalize` (`data/normalized/full.jsonl`).

Подкоманды:
1. sample   — формирует `etalon_sample.csv` (>= 30 строк и >= 20% условных цен) для ручной проверки.
2. evaluate — считает точность заполненного `etalon_checked.csv` (с числителем/знаменателем) и выводит ошибки.
3. scenario — строит таблицу проверки одного сценария на 10–15 компаниях строго по правилам кейса.
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import random
import statistics
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

# Типы цен, которые в кейсе относятся к условным (для требования «>= 20% условных цен»)
CONDITIONAL_PRICE_TYPES = frozenset({"from", "zero_conditional", "negotiable"})

ETALON_FIELDNAMES = [
    "sample_id",
    "company_name",
    "company_group",
    "url",
    "raw_operation",
    "raw_price",
    "condition_text",
    "evidence_quote",
    "pred_operation_code",
    "pred_price_type",
    "pred_price_min",
    "pred_price_max",
    "pred_work_scope",
    "pred_parts_condition",
    "true_operation_code",
    "true_price_type",
    "true_price_min",
    "true_price_max",
    "true_work_scope",
    "true_parts_condition",
    "error_comment",
]

SCENARIO_FIELDNAMES = [
    "company_group",
    "company_name",
    "url",
    "operation_code",
    "raw_operation",
    "raw_price",
    "price_type",
    "work_scope",
    "base_price_min_rub",
    "parts_condition",
    "callout_condition",
    "diagnostics_condition",
    "separate_diagnostics_fee_rub",
    "confirmed_min_rub",
    "status_note",
]


def _parse_float(value: Any) -> float | None:
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip().replace(",", ".")
    if not text or text.lower() in ("none", "null", "unknown", "nan"):
        return None
    try:
        return float(text)
    except ValueError:
        return None


def _parse_conditions(raw: Any) -> dict[str, str]:
    if isinstance(raw, dict):
        return {str(k): str(v) for k, v in raw.items()}
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, dict):
                return {str(k): str(v) for k, v in parsed.items()}
        except ValueError:
            pass
    return {}


def _normalize_row(row: dict[str, Any]) -> dict[str, Any]:
    """Приводит строку из CSV (БД) или JSONL (normalizer) к единому внутреннему словарю."""
    meta = row.get("source_meta") if isinstance(row.get("source_meta"), dict) else {}
    conditions = _parse_conditions(row.get("conditions"))

    url = str(row.get("url") or row.get("source_url") or row.get("source_file") or "").strip()
    company_name = str(
        row.get("company_name") or meta.get("company_name") or row.get("company_group") or url
    ).strip()
    company_group = str(
        row.get("company_group") or meta.get("company_group") or company_name
    ).strip()

    op_raw = row.get("operation_code")
    op_code = str(op_raw).strip() if op_raw not in (None, "", "None", "null") else ""

    return {
        "company_name": company_name,
        "company_group": company_group,
        "url": url,
        "operation_code": op_code,
        "raw_operation": str(row.get("raw_operation") or "").strip(),
        "raw_price": "" if row.get("raw_price") in (None, "None") else str(row.get("raw_price")).strip(),
        "price_type": str(row.get("price_type") or "missing").strip(),
        "price_min": _parse_float(row.get("price_min")),
        "price_max": _parse_float(row.get("price_max")),
        "unit": str(row.get("unit") or "unknown").strip(),
        "work_scope": str(row.get("work_scope") or "unknown").strip(),
        "conditions": conditions,
        "condition_text": str(row.get("condition_text") or "").strip(),
        "evidence_quote": str(row.get("evidence_quote") or "").strip(),
    }


def load_offers(path: Path) -> list[dict[str, Any]]:
    """Читает offers из `.jsonl` или `.csv`."""
    suffix = path.suffix.lower()
    rows: list[dict[str, Any]] = []
    if suffix == ".jsonl":
        with path.open("r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if line:
                    rows.append(_normalize_row(json.loads(line)))
    elif suffix == ".csv":
        with path.open("r", encoding="utf-8-sig", newline="") as fh:
            for raw in csv.DictReader(fh):
                rows.append(_normalize_row(raw))
    else:
        raise ValueError(f"Ожидался файл .csv или .jsonl, получен: {path.name}")
    return rows


def build_etalon_sample(
    offers: list[dict[str, Any]],
    *,
    min_rows: int = 35,
    min_conditional_share: float = 0.22,
    only_mapped_operations: bool = False,
    seed: int = 42,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Стратифицированно отбирает выборку для ручного эталона (>=30 строк и >=20% условных цен)."""
    pool = (
        [o for o in offers if o["operation_code"]]
        if only_mapped_operations
        else list(offers)
    )
    if not pool:
        raise ValueError("Входной датасет пуст — нечего отбирать для эталона.")

    rng = random.Random(seed)
    conditional_pool = [o for o in pool if o["price_type"] in CONDITIONAL_PRICE_TYPES]
    other_pool = [o for o in pool if o["price_type"] not in CONDITIONAL_PRICE_TYPES]

    required_conditional = (
        min(len(conditional_pool), math.ceil(len(conditional_pool) * min_conditional_share))
        if conditional_pool
        else 0
    )
    target_total = min(len(pool), max(min_rows, required_conditional))

    # Приоритет: целевые операции и разные компании, чтобы выборка была репрезентативной
    def _stratified_pick(items: list[dict[str, Any]], k: int) -> list[dict[str, Any]]:
        if k <= 0 or not items:
            return []
        if k >= len(items):
            picked = list(items)
            rng.shuffle(picked)
            return picked

        # Сначала по одной строке из разных (operation_code, company_group)
        buckets: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for item in items:
            key = f"{item['operation_code'] or 'other'}|{item['price_type']}"
            buckets[key].append(item)
        for bucket in buckets.values():
            rng.shuffle(bucket)

        selected: list[dict[str, Any]] = []
        bucket_keys = sorted(buckets.keys())
        while len(selected) < k:
            progressed = False
            for bk in bucket_keys:
                if buckets[bk] and len(selected) < k:
                    selected.append(buckets[bk].pop())
                    progressed = True
            if not progressed:
                break
        return selected

    picked_conditional = _stratified_pick(conditional_pool, required_conditional)
    remaining_slots = max(0, target_total - len(picked_conditional))
    picked_other = _stratified_pick(other_pool, remaining_slots)

    # Если обычных строк не хватило до target_total, добираем оставшимися условными
    picked = picked_conditional + picked_other
    if len(picked) < target_total:
        used_ids = {id(x) for x in picked}
        leftovers = [o for o in conditional_pool if id(o) not in used_ids]
        picked.extend(_stratified_pick(leftovers, target_total - len(picked)))

    rng.shuffle(picked)

    sample_rows: list[dict[str, Any]] = []
    for idx, o in enumerate(picked, start=1):
        sample_rows.append(
            {
                "sample_id": idx,
                "company_name": o["company_name"],
                "company_group": o["company_group"],
                "url": o["url"],
                "raw_operation": o["raw_operation"],
                "raw_price": o["raw_price"],
                "condition_text": o["condition_text"],
                "evidence_quote": o["evidence_quote"],
                "pred_operation_code": o["operation_code"] or "none",
                "pred_price_type": o["price_type"],
                "pred_price_min": "" if o["price_min"] is None else o["price_min"],
                "pred_price_max": "" if o["price_max"] is None else o["price_max"],
                "pred_work_scope": o["work_scope"],
                "pred_parts_condition": o["conditions"].get("parts", "unknown"),
                "true_operation_code": "",
                "true_price_type": "",
                "true_price_min": "",
                "true_price_max": "",
                "true_work_scope": "",
                "true_parts_condition": "",
                "error_comment": "",
            }
        )

    cond_in_sample = sum(1 for r in sample_rows if r["pred_price_type"] in CONDITIONAL_PRICE_TYPES)
    cond_total = len(conditional_pool)
    cond_share_pct = round(100.0 * cond_in_sample / cond_total, 2) if cond_total else 100.0

    meta = {
        "pool_total_rows": len(pool),
        "pool_conditional_rows": cond_total,
        "sample_rows": len(sample_rows),
        "sample_conditional_rows": cond_in_sample,
        "conditional_coverage_pct": cond_share_pct,
        "meets_min_30_rows": len(sample_rows) >= 30,
        "meets_min_20pct_conditional": cond_share_pct >= 20.0,
    }
    return sample_rows, meta


def _norm_label(val: Any) -> str:
    text = str(val or "").strip().casefold()
    return "" if text in ("none", "null", "") else text


def _same_number(a: Any, b: Any) -> bool:
    fa, fb = _parse_float(a), _parse_float(b)
    if fa is None and fb is None:
        return True
    if fa is None or fb is None:
        return False
    return abs(fa - fb) < 1e-6


def evaluate_etalon_csv(checked_csv: Path) -> dict[str, Any]:
    """Считает точность по заполненной таблице эталона с явным числителем и знаменателем."""
    with checked_csv.open("r", encoding="utf-8-sig", newline="") as fh:
        rows = list(csv.DictReader(fh))

    checked_rows = [
        r
        for r in rows
        if any(
            (r.get(col) or "").strip()
            for col in (
                "true_operation_code",
                "true_price_type",
                "true_price_min",
                "true_work_scope",
                "true_parts_condition",
            )
        )
    ]
    n = len(checked_rows)
    if n == 0:
        raise ValueError("В файле эталона нет заполненных колонок true_*.")

    hits = {
        "operation_code": 0,
        "price_type": 0,
        "price_min": 0,
        "work_scope": 0,
        "parts_condition": 0,
        "full_row": 0,
    }
    cond_total = 0
    cond_price_type_hits = 0
    errors: list[dict[str, Any]] = []

    for r in checked_rows:
        op_ok = _norm_label(r.get("pred_operation_code")) == _norm_label(r.get("true_operation_code"))
        pt_ok = _norm_label(r.get("pred_price_type")) == _norm_label(r.get("true_price_type"))
        pm_ok = _same_number(r.get("pred_price_min"), r.get("true_price_min"))
        ws_ok = _norm_label(r.get("pred_work_scope")) == _norm_label(r.get("true_work_scope"))
        parts_ok = _norm_label(r.get("pred_parts_condition")) == _norm_label(r.get("true_parts_condition"))

        hits["operation_code"] += int(op_ok)
        hits["price_type"] += int(pt_ok)
        hits["price_min"] += int(pm_ok)
        hits["work_scope"] += int(ws_ok)
        hits["parts_condition"] += int(parts_ok)

        all_ok = op_ok and pt_ok and pm_ok and ws_ok
        hits["full_row"] += int(all_ok)

        true_pt = _norm_label(r.get("true_price_type"))
        if true_pt in CONDITIONAL_PRICE_TYPES:
            cond_total += 1
            cond_price_type_hits += int(pt_ok)

        if not all_ok or not parts_ok:
            mismatches = []
            if not op_ok:
                mismatches.append(f"op: {r.get('pred_operation_code')} != {r.get('true_operation_code')}")
            if not pt_ok:
                mismatches.append(f"price_type: {r.get('pred_price_type')} != {r.get('true_price_type')}")
            if not pm_ok:
                mismatches.append(f"price_min: {r.get('pred_price_min')} != {r.get('true_price_min')}")
            if not ws_ok:
                mismatches.append(f"work_scope: {r.get('pred_work_scope')} != {r.get('true_work_scope')}")
            if not parts_ok:
                mismatches.append(f"parts: {r.get('pred_parts_condition')} != {r.get('true_parts_condition')}")
            errors.append(
                {
                    "sample_id": r.get("sample_id"),
                    "company_name": r.get("company_name"),
                    "url": r.get("url"),
                    "raw_operation": r.get("raw_operation"),
                    "raw_price": r.get("raw_price"),
                    "mismatches": mismatches,
                    "comment": (r.get("error_comment") or "").strip(),
                }
            )

    def _ratio(num: int, den: int) -> dict[str, Any]:
        return {
            "numerator": num,
            "denominator": den,
            "accuracy_pct": round(100.0 * num / den, 2) if den else None,
        }

    return {
        "checked_rows": n,
        "meets_min_30_rows": n >= 30,
        "metrics": {k: _ratio(v, n) for k, v in hits.items()},
        "conditional_price_type_accuracy": _ratio(cond_price_type_hits, cond_total),
        "error_count": len(errors),
        "errors": errors,
    }


def _find_separate_paid_diagnostics(company_offers: list[dict[str, Any]]) -> float | None:
    """Возвращает стоимость диагностики только если на странице подтверждена её отдельная оплата > 0."""
    for o in company_offers:
        if o["work_scope"] == "diagnostics_only":
            if o["price_type"] in ("exact", "from") and o["price_min"] is not None and o["price_min"] > 0:
                return o["price_min"]
            if o["price_type"] in ("exact", "zero_conditional") and o["price_min"] == 0.0:
                return 0.0
    return None


def build_scenario_table(
    offers: list[dict[str, Any]],
    *,
    operation_code: str,
    limit_companies: int = 15,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Строит проверку одного сценария на 10–15 независимых компаниях строго по правилам кейса.

    Правила расчёта из PDF:
    - подтверждённый минимум считается ТОЛЬКО при известном составе (`work_scope` != 'unknown');
    - неизвестное оставляется как 'unknown';
    - стоимость диагностики добавляется ТОЛЬКО при подтверждённой отдельной оплате > 0.
    """
    by_company: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for o in offers:
        by_company[o["company_group"].casefold()].append(o)

    scenario_rows: list[dict[str, Any]] = []
    confirmed_values: list[float] = []

    for group_key in sorted(by_company.keys()):
        comp_offers = by_company[group_key]
        op_matches = [o for o in comp_offers if o["operation_code"] == operation_code]
        if not op_matches:
            continue

        # Приоритет выбора предложения компании: exact с известным составом -> from с известным -> остальные
        def _rank(o: dict[str, Any]) -> tuple[int, int, float]:
            pt_rank = {"exact": 0, "from": 1, "range": 2, "zero_conditional": 3, "negotiable": 4, "missing": 5}.get(
                o["price_type"], 6
            )
            scope_rank = 0 if o["work_scope"] in ("with_parts", "work_only") else 1
            price_val = o["price_min"] if o["price_min"] is not None else 1e9
            return (scope_rank, pt_rank, price_val)

        best = min(op_matches, key=_rank)
        sep_diag = _find_separate_paid_diagnostics(comp_offers)

        parts_cond = best["conditions"].get("parts", "unknown")
        callout_cond = best["conditions"].get("callout", "unknown")
        diag_cond = best["conditions"].get("diagnostics", "unknown")

        known_scope = best["work_scope"] in ("work_only", "with_parts")
        has_numeric_base = (
            best["price_type"] in ("exact", "from", "range")
            and best["price_min"] is not None
        )

        if known_scope and has_numeric_base:
            diag_add = sep_diag if (sep_diag is not None and sep_diag > 0) else 0.0
            confirmed_min = round(float(best["price_min"]) + diag_add, 2)
            confirmed_values.append(confirmed_min)
            if diag_add > 0:
                note = f"подтверждён ({best['work_scope']} + отдельная диагностика {diag_add} руб.)"
            else:
                note = f"подтверждён ({best['work_scope']})"
            confirmed_cell: Any = confirmed_min
        else:
            confirmed_cell = "unknown"
            reasons = []
            if not known_scope:
                reasons.append("состав work_scope неизвестен")
            if not has_numeric_base:
                reasons.append(f"нет числовой базы ({best['price_type']})")
            note = "нельзя подтвердить: " + ", ".join(reasons)

        scenario_rows.append(
            {
                "company_group": best["company_group"],
                "company_name": best["company_name"],
                "url": best["url"],
                "operation_code": operation_code,
                "raw_operation": best["raw_operation"],
                "raw_price": best["raw_price"],
                "price_type": best["price_type"],
                "work_scope": best["work_scope"],
                "base_price_min_rub": "unknown" if best["price_min"] is None else best["price_min"],
                "parts_condition": parts_cond,
                "callout_condition": callout_cond,
                "diagnostics_condition": diag_cond,
                "separate_diagnostics_fee_rub": "unknown" if sep_diag is None else sep_diag,
                "confirmed_min_rub": confirmed_cell,
                "status_note": note,
            }
        )
        if len(scenario_rows) >= limit_companies:
            break

    summary = {
        "operation_code": operation_code,
        "companies_checked": len(scenario_rows),
        "confirmed_count": len(confirmed_values),
        "unknown_count": len(scenario_rows) - len(confirmed_values),
        "confirmed_min_rub": min(confirmed_values) if confirmed_values else None,
        "confirmed_median_rub": round(statistics.median(confirmed_values), 2) if confirmed_values else None,
        "confirmed_max_rub": max(confirmed_values) if confirmed_values else None,
    }
    return scenario_rows, summary


def _write_csv(path: Path, fieldnames: list[str], rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def main() -> None:
    cli = argparse.ArgumentParser(
        description="Эталон ручной проверки (sample / evaluate) и сценарий на 10–15 компаниях."
    )
    sub = cli.add_subparsers(dest="command", required=True)

    p_sample = sub.add_parser("sample", help="Сформировать etalon_sample.csv (>=30 строк и >=20% условных цен)")
    p_sample.add_argument("input_file", type=Path, help="Входной offers.csv или normalized.jsonl")
    p_sample.add_argument("-o", "--output", type=Path, default=Path("data/etalon/etalon_sample.csv"))
    p_sample.add_argument("--size", type=int, default=40, help="Минимум строк в выборке (по умолчанию 40)")
    p_sample.add_argument("--cond-share", type=float, default=0.22, help="Минимальная доля условных цен (по умолчанию 0.22)")
    p_sample.add_argument("--only-mapped", action="store_true", help="Отбирать только 5 целевых операций")
    p_sample.add_argument("--seed", type=int, default=42)

    p_eval = sub.add_parser("evaluate", help="Посчитать точность по заполненному etalon_checked.csv")
    p_eval.add_argument("checked_csv", type=Path, help="Заполненный вручную CSV эталона")
    p_eval.add_argument("-o", "--output", type=Path, default=None, help="Сохранить JSON-отчёт метрик")

    p_scen = sub.add_parser("scenario", help="Проверить один сценарий на 10–15 независимых компаниях")
    p_scen.add_argument("input_file", type=Path, help="Входной offers.csv или normalized.jsonl")
    p_scen.add_argument("--operation", type=str, required=True, help="Код операции (например dust_cleaning или ram_replacement)")
    p_scen.add_argument("--limit", type=int, default=15, help="Максимум компаний (по умолчанию 15)")
    p_scen.add_argument("-o", "--output", type=Path, default=Path("data/reports/scenario_10_15.csv"))
    p_scen.add_argument("--summary-out", type=Path, default=None)

    args = cli.parse_args()

    if args.command == "sample":
        offers = load_offers(args.input_file)
        sample_rows, meta = build_etalon_sample(
            offers,
            min_rows=args.size,
            min_conditional_share=args.cond_share,
            only_mapped_operations=args.only_mapped,
            seed=args.seed,
        )
        _write_csv(args.output, ETALON_FIELDNAMES, sample_rows)
        print(f"Сохранено в {args.output}")
        print(json.dumps(meta, ensure_ascii=False, indent=2))

    elif args.command == "evaluate":
        report = evaluate_etalon_csv(args.checked_csv)
        if args.output:
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps(report, ensure_ascii=False, indent=2))

    elif args.command == "scenario":
        offers = load_offers(args.input_file)
        rows, summary = build_scenario_table(
            offers,
            operation_code=args.operation,
            limit_companies=args.limit,
        )
        _write_csv(args.output, SCENARIO_FIELDNAMES, rows)
        if args.summary_out:
            args.summary_out.parent.mkdir(parents=True, exist_ok=True)
            args.summary_out.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"Сценарий сохранён в {args.output}")
        print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
