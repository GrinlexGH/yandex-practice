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
import ast
import csv
import hashlib
import json
import math
import random
import statistics
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from parser.schemas import (
    CONDITION_KEYS,
    OPERATION_CODES,
    PRICE_TYPES,
    UNITS,
    WORK_SCOPES,
)

SOURCE_FIELDNAMES = [
    "company_group", "company_name", "url", "source_platform",
    "discovery_type", "search_query", "source_kind", "city",
]

def search_channel(row: dict[str, str]) -> str:
    """catalog (Zoon, 2ГИС), tavily (поиск через Tavily) или manual (ручной поиск)."""
    platform = row.get("source_platform", "").strip().casefold()
    if row.get("discovery_type") == "catalog" or platform in ("zoon", "2гис", "2gis"):
        return "catalog"
    return "tavily" if platform == "tavily" else "manual"


def url_key(url: str) -> str:
    return url.strip().rstrip("/")


def load_sources(path: Path) -> dict[str, dict[str, str]]:
    """URL -> строка реестра."""
    with path.open("r", encoding="utf-8-sig", newline="") as fh:
        return {url_key(row["url"]): row for row in csv.DictReader(fh)}


def apply_sources(
    offers: list[dict[str, Any]], sources: dict[str, dict[str, str]]
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Дополняет offers компанией и каналом поиска из реестра."""
    kept: list[dict[str, Any]] = []
    unknown: set[str] = set()
    local = 0
    for offer in offers:
        source = sources.get(url_key(offer["url"]))
        if source is not None:
            kept.append(
                {
                    **offer,
                    "url": source["url"],
                    "company_name": source["company_name"],
                    "company_group": source["company_group"] or source["company_name"],
                    "channel": search_channel(source),
                    "source_row": {k: source.get(k, "") for k in SOURCE_FIELDNAMES},
                }
            )
        elif offer["url"] and not offer["url"].startswith(("http://", "https://")):
            # `parser.batch` по папке HTML не знает URL: оставляем строку с именем файла
            local += 1
            kept.append({**offer, "company_name": offer["url"], "company_group": offer["url"]})
        else:
            unknown.add(offer["url"])
    if offers and not kept:
        raise ValueError(
            "Ни одна строка offers не сопоставлена с реестром. "
            f"Пример URL: {next(iter(unknown), '—')!r}"
        )
    return kept, {"unknown_urls": sorted(unknown), "local_file_rows": local}


# Условные цены (берём широко, чтобы требование 20% выполнялось при любой трактовке)
CONDITIONAL_PRICE_TYPES = frozenset({"from", "range", "zero_conditional", "negotiable"})

# Все условия, кроме parts, содержат свободный текст, поэтому в эталоне проверяется
# только факт: условие указано (stated) или нет (unknown).
LABEL_FIELDS = ("operation_code", "price_type", "unit", "work_scope", *CONDITION_KEYS)

# Допустимые значения берутся из parser/schemas.py, то есть из CHECK-ограничений БД
VOCAB = {
    "operation_code": (*OPERATION_CODES, "none"),
    "price_type": PRICE_TYPES,
    "unit": UNITS,
    "work_scope": WORK_SCOPES,
    "parts": ("included", "excluded", "unknown"),
    **{key: ("stated", "unknown") for key in CONDITION_KEYS if key != "parts"},
}

# Без этих колонок метрики были бы посчитаны по значениям по умолчанию
REQUIRED_COLUMNS = (
    "operation_code", "raw_operation", "raw_price", "price_type",
    "price_min", "price_max", "unit", "work_scope", "conditions",
)

def _condition_label(key: str, value: str) -> str:
    if key == "parts":
        return value or "unknown"
    return "unknown" if value in ("", "unknown") else "stated"

BLIND_FIELDNAMES = [
    *SOURCE_FIELDNAMES,
    "sample_id", "raw_operation", "raw_price", "row_exists",
    "true_operation_code", "true_price_type", "true_price_min", "true_price_max",
    "true_unit", "true_work_scope", *(f"true_{key}" for key in CONDITION_KEYS),
    "error_comment",
]

SCENARIO_FIELDNAMES = [
    "rank",
    "channel",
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
    """dict из JSONL, JSON-строка или repr(dict) из CSV; нечитаемое значение — ошибка."""
    if isinstance(raw, str):
        text = raw.strip()
        if not text:
            return {}
        try:
            raw = json.loads(text)
        except ValueError:
            try:
                raw = ast.literal_eval(text)
            except (ValueError, SyntaxError):
                raise ValueError(f"Не удалось разобрать conditions: {text[:80]!r}") from None
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise TypeError(f"conditions должен быть объектом, получено: {raw!r}")
    return {str(k): str(v) for k, v in raw.items()}


def _normalize_row(row: dict[str, Any]) -> dict[str, Any]:
    """Приводит строку из CSV (БД) или JSONL (normalizer) к единому внутреннему словарю."""
    meta = row.get("source_meta") if isinstance(row.get("source_meta"), dict) else {}
    conditions = _parse_conditions(row.get("conditions"))

    url = str(row.get("url") or row.get("source_url") or meta.get("url") or meta.get("source_url")
        or row.get("source_file") or "").strip()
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


def _check_columns(columns: Any, where: str) -> None:
    missing = [name for name in REQUIRED_COLUMNS if name not in columns]
    if not {"url", "source_url"} & set(columns):
        missing.append("url или source_url")
    if missing:
        raise ValueError(f"{where}: нет полей {', '.join(missing)}. Есть: {', '.join(columns)}")


def load_offers(path: Path) -> list[dict[str, Any]]:
    """Читает offers из `.jsonl` или `.csv`."""
    suffix = path.suffix.lower()
    rows: list[dict[str, Any]] = []
    if suffix == ".jsonl":
        with path.open("r", encoding="utf-8") as fh:
            for number, line in enumerate(fh, start=1):
                line = line.strip()
                if line:
                    record = json.loads(line)
                    _check_columns(record, f"{path.name}, строка {number}")
                    rows.append(_normalize_row(record))
    elif suffix == ".csv":
        with path.open("r", encoding="utf-8-sig", newline="") as fh:
            reader = csv.DictReader(fh)
            _check_columns(reader.fieldnames or [], path.name)
            for raw in reader:
                rows.append(_normalize_row(raw))
    else:
        raise ValueError(f"Ожидался файл .csv или .jsonl, получен: {path.name}")
    return rows


def _fingerprint(o: dict[str, Any]) -> tuple[str, str, str]:
    return (o["url"], o["raw_operation"].casefold(), o["raw_price"].casefold())


def _safe_cell(value: str) -> str:
    """Текст с чужих сайтов не должен исполниться как формула в Excel."""
    return "'" + value if value.startswith(("=", "+", "-", "@")) else value


def build_etalon_sample(
    offers: list[dict[str, Any]],
    *,
    min_rows: int = 40,
    min_conditional_share: float = 0.22,
    min_per_other_stratum: int = 5,
    seed: int = 42,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
    """Возвращает (слепой лист, ключ с предсказаниями, манифест)."""
    unique: dict[tuple[str, str, str], dict[str, Any]] = {}
    for o in offers:
        unique.setdefault(_fingerprint(o), o)
    if not unique:
        raise ValueError("Входной датасет пуст — нечего отбирать для эталона.")

    rng = random.Random(seed)
    strata: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for fp in sorted(unique):  # результат не зависит от порядка строк во входном файле
        strata[unique[fp]["price_type"]].append(unique[fp])

    quota: dict[str, int] = {}
    for pt, items in strata.items():
        if pt in CONDITIONAL_PRICE_TYPES:
            quota[pt] = math.ceil(len(items) * min_conditional_share)
        else:
            quota[pt] = min(len(items), min_per_other_stratum)

    # Добор до min_rows: очередная строка идёт в страту с наименьшей долей покрытия
    target = min(min_rows, len(unique))
    while sum(quota.values()) < target:
        pt = min(
            (p for p in sorted(strata) if quota[p] < len(strata[p])),
            key=lambda p: quota[p] / len(strata[p]),
        )
        quota[pt] += 1

    company_hits: Counter[str] = Counter()
    operation_hits: Counter[str] = Counter()
    picked: list[dict[str, Any]] = []
    for pt in sorted(strata):
        items = list(strata[pt])
        rng.shuffle(items)
        for _ in range(quota[pt]):
            # сначала компании и операции, которых в выборке ещё мало
            best = min(
                items,
                key=lambda o: (company_hits[o["company_group"]], operation_hits[o["operation_code"]]),
            )
            items.remove(best)
            picked.append(best)
            company_hits[best["company_group"]] += 1
            operation_hits[best["operation_code"]] += 1
    rng.shuffle(picked)

    blind: list[dict[str, Any]] = []
    key: list[dict[str, Any]] = []
    for idx, o in enumerate(picked, start=1):
        row = {name: "" for name in BLIND_FIELDNAMES}
        row["url"] = o["url"]
        row.update(o.get("source_row", {}))  # значения из реестра как есть
        row.update(
            sample_id=idx,
            raw_operation=_safe_cell(o["raw_operation"]),
            raw_price=_safe_cell(o["raw_price"]),
        )
        blind.append(row)

        pred = {
            "sample_id": idx,
            "url": o["url"],
            "company_group": o["company_group"],
            "channel": o.get("channel", ""),
            "stratum": o["price_type"],
            "weight": round(len(strata[o["price_type"]]) / quota[o["price_type"]], 6),
            "operation_code": o["operation_code"] or "none",
            "price_type": o["price_type"],
            "price_min": "" if o["price_min"] is None else o["price_min"],
            "price_max": "" if o["price_max"] is None else o["price_max"],
            "unit": o["unit"],
            "work_scope": o["work_scope"],
        }
        for cond in CONDITION_KEYS:
            pred[cond] = _condition_label(cond, o["conditions"].get(cond, "unknown"))
        for field in LABEL_FIELDS:
            if pred[field] not in VOCAB[field]:
                raise ValueError(f"Неизвестное значение {field}={pred[field]!r}: обновите VOCAB")
        key.append(pred)

    cond_pool = sum(len(v) for p, v in strata.items() if p in CONDITIONAL_PRICE_TYPES)
    cond_sample = sum(quota[p] for p in strata if p in CONDITIONAL_PRICE_TYPES)
    manifest = {
        "seed": seed,
        "input_rows": len(offers),
        "unique_rows": len(unique),
        "sample_rows": len(picked),
        "sample_companies": len(company_hits),
        "strata": {p: {"pool": len(strata[p]), "sample": quota[p]} for p in sorted(strata)},
        "pool_conditional_rows": cond_pool,
        "sample_conditional_rows": cond_sample,
        "conditional_coverage_pct": round(100.0 * cond_sample / cond_pool, 2) if cond_pool else None,
        "required_conditional_rows": math.ceil(cond_pool * 0.2),
        "meets_min_30_rows": len(picked) >= 30,
        "meets_min_20pct_conditional": cond_sample >= math.ceil(cond_pool * 0.2),
        "vocab": {k: list(v) for k, v in VOCAB.items()},
    }
    return blind, key, manifest


def build_recall_pages(urls: list[str], *, pages: int = 6, seed: int = 42) -> list[dict[str, str]]:
    """Случайные страницы, которые человек размечает целиком, чтобы найти пропуски парсера."""
    unique = sorted({u for u in urls if u})
    chosen = random.Random(seed).sample(unique, min(pages, len(unique)))
    return [{"url": u, "operation_code": "", "raw_operation": "", "price_min": "", "price_max": ""} for u in chosen]


def _read_table(path: Path) -> list[dict[str, str]]:
    """Читает CSV с разделителем ';' или ',' (Excel меняет его в зависимости от локали)."""
    with path.open("r", encoding="utf-8-sig", newline="") as fh:
        header = fh.readline()
        fh.seek(0)
        delimiter = ";" if header.count(";") > header.count(",") else ","
        return [
            {k: (v or "").strip() for k, v in row.items() if k}
            for row in csv.DictReader(fh, delimiter=delimiter)
        ]


def _number(text: Any) -> float | None:
    """'1 300', '1300,0' -> 1300.0; пусто -> None; мусор -> ValueError."""
    cleaned = "".join(str(text or "").split()).replace(",", ".")
    return float(cleaned) if cleaned else None


def _same_number(a: Any, b: Any) -> bool:
    fa, fb = _number(a), _number(b)
    if fa is None or fb is None:
        return fa is fb
    return abs(fa - fb) < 1e-6


def _ratio(num: int, den: int) -> dict[str, Any]:
    """Доля с числителем, знаменателем и 95% интервалом Уилсона."""
    if not den:
        return {"numerator": num, "denominator": 0, "pct": None, "ci95_pct": None}
    z, p = 1.96, num / den
    base = 1 + z * z / den
    center = (p + z * z / (2 * den)) / base
    half = z * math.sqrt(p * (1 - p) / den + z * z / (4 * den * den)) / base
    return {
        "numerator": num,
        "denominator": den,
        "pct": round(100 * p, 2),
        "ci95_pct": [round(100 * max(0.0, center - half), 1), round(100 * min(1.0, center + half), 1)],
    }


def _validate(filled: list[dict[str, str]], key: dict[str, dict[str, str]], vocab: dict[str, list[str]]) -> None:
    problems: list[str] = []
    ids = [r.get("sample_id", "") for r in filled]
    if sorted(ids) != sorted(key):
        problems.append("набор sample_id не совпадает с ключом (строки удалены, добавлены или повторены)")
    for r in filled:
        sid = r.get("sample_id", "")
        if sid not in key:
            continue
        if r.get("url") != key[sid]["url"]:
            problems.append(f"#{sid}: изменён url")
        exists = r.get("row_exists", "").casefold()
        if exists not in ("yes", "no"):
            problems.append(f"#{sid}: row_exists должен быть yes или no")
        if exists != "yes":
            continue
        for field in LABEL_FIELDS:
            value = r.get(f"true_{field}", "").casefold()
            if value not in vocab[field]:
                problems.append(f"#{sid}: true_{field}='{value}', допустимо: {', '.join(vocab[field])}")
        try:
            low, high = _number(r.get("true_price_min")), _number(r.get("true_price_max"))
        except ValueError:
            problems.append(f"#{sid}: цена должна быть числом")
            continue
        ptype = r.get("true_price_type", "").casefold()
        if ptype in ("exact", "from", "range", "zero_conditional") and low is None:
            problems.append(f"#{sid}: для {ptype} нужна true_price_min")
        if ptype in ("exact", "range", "zero_conditional") and high is None:
            problems.append(f"#{sid}: для {ptype} нужна true_price_max")
    if problems:
        raise ValueError("Эталон заполнен с ошибками:\n" + "\n".join(problems))


def evaluate_etalon(filled_csv: Path, key_csv: Path, manifest_json: Path) -> dict[str, Any]:
    """Сравнивает ручную разметку с ключом. Неполная или некорректная разметка отклоняется."""
    filled = _read_table(filled_csv)
    key = {r["sample_id"]: r for r in _read_table(key_csv)}
    manifest = json.loads(manifest_json.read_text(encoding="utf-8"))
    _validate(filled, key, manifest["vocab"])

    existing = [r for r in filled if r["row_exists"].casefold() == "yes"]
    fields = [*LABEL_FIELDS, "price_min", "price_max"]
    hits: Counter[str] = Counter()
    weighted_hits = weight_total = 0.0
    cond_total = cond_hits = 0
    by_channel: dict[str, Counter[str]] = defaultdict(Counter)
    errors: list[dict[str, Any]] = []

    for r in filled:
        sid = r["sample_id"]
        pred = key[sid]
        weight = float(pred["weight"])
        weight_total += weight
        group = by_channel[pred.get("channel") or "unknown"]
        group["total"] += 1
        wrong: list[str] = []
        if r["row_exists"].casefold() == "no":
            wrong.append("строки нет в источнике")
        else:
            for field in fields:
                truth = r.get(f"true_{field}", "")
                if field.startswith("price_") and field != "price_type":
                    ok = _same_number(pred[field], truth)
                else:
                    ok = pred[field].casefold() == truth.casefold()
                hits[field] += ok
                if not ok:
                    wrong.append(f"{field}: {pred[field] or '∅'} -> {truth or '∅'}")
            if r["true_price_type"].casefold() in CONDITIONAL_PRICE_TYPES:
                cond_total += 1
                cond_hits += pred["price_type"] == r["true_price_type"].casefold()
        if wrong:
            errors.append(
                {
                    "sample_id": sid,
                    "url": pred["url"],
                    "raw_operation": r.get("raw_operation", ""),
                    "mismatches": "; ".join(wrong),
                    "comment": r.get("error_comment", ""),
                }
            )
        else:
            weighted_hits += weight
            hits["full_row"] += 1
            group["ok"] += 1

    n = len(filled)
    required = manifest["required_conditional_rows"]
    return {
        "checked_rows": n,
        "meets_min_30_rows": n >= 30,
        "row_exists": _ratio(len(existing), n),
        "metrics": {f: _ratio(hits[f], len(existing)) for f in fields},
        "full_row": _ratio(hits["full_row"], n),
        "full_row_weighted_pct": round(100 * weighted_hits / weight_total, 2),
        "full_row_by_channel": {k: _ratio(c["ok"], c["total"]) for k, c in sorted(by_channel.items())},
        "conditional_price_type_accuracy": _ratio(cond_hits, cond_total),
        "conditional_checked": cond_total,
        "conditional_required": required,
        "meets_min_20pct_conditional": cond_total >= required,
        "error_count": len(errors),
        "errors": errors,
    }


def evaluate_recall(recall_csv: Path, offers: list[dict[str, Any]]) -> dict[str, Any]:
    """Доля найденных парсером строк из тех, что человек нашёл на страницах."""
    manual = [r for r in _read_table(recall_csv) if r.get("raw_operation")]
    available: Counter[tuple[Any, ...]] = Counter()
    for o in {_fingerprint(o): o for o in offers}.values():
        available[(o["url"], o["operation_code"], o["price_min"], o["price_max"])] += 1

    missed: list[dict[str, str]] = []
    for r in manual:
        k = (r["url"], r["operation_code"], _number(r.get("price_min")), _number(r.get("price_max")))
        if available[k] > 0:
            available[k] -= 1
        else:
            missed.append(r)
    return {"recall": _ratio(len(manual) - len(missed), len(manual)), "missed": missed}



def _find_separate_paid_diagnostics(company_offers: list[dict[str, Any]]) -> float | None:
    """Возвращает стоимость диагностики только если на странице подтверждена её отдельная оплата > 0."""
    # «Бесплатно при ремонте»: в стоимость ремонта диагностику не добавляем
    if any(o["work_scope"] == "diagnostics_only" and o["price_type"] == "zero_conditional" for o in company_offers):
        return 0.0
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

    # Случайный, но воспроизводимый порядок: не берём первые компании по алфавиту
    group_keys = sorted(by_company)
    random.Random(42).shuffle(group_keys)
    for group_key in group_keys:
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
                "channel": best.get("channel", ""),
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

    # Ранжируем по цене; при равной цене выше то предложение, где известно больше условий.
    # Неподтверждённые идут в конце без места в рейтинге.
    def _order(row: dict[str, Any]) -> tuple[bool, float, int]:
        unknown = row["confirmed_min_rub"] == "unknown"
        known = sum(row[f"{k}_condition"] != "unknown" for k in ("parts", "callout", "diagnostics"))
        return unknown, 0.0 if unknown else row["confirmed_min_rub"], -known

    scenario_rows.sort(key=_order)
    for place, row in enumerate(scenario_rows, start=1):
        row["rank"] = "" if row["confirmed_min_rub"] == "unknown" else place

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


def _write_csv(
    path: Path, fieldnames: list[str], rows: list[dict[str, Any]], delimiter: str = ","
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames, delimiter=delimiter)
        writer.writeheader()
        writer.writerows(rows)


def main() -> None:
    cli = argparse.ArgumentParser(
        description="Эталон ручной проверки (sample / evaluate) и сценарий на 10–15 компаниях."
    )
    sub = cli.add_subparsers(dest="command", required=True)

    p_sample = sub.add_parser("sample", help="Сформировать слепой лист, ключ и страницы для полноты")
    p_sample.add_argument("input_file", type=Path, help="offers.csv или normalized.jsonl")
    p_sample.add_argument("-d", "--out-dir", type=Path, default=Path("data/etalon"))
    p_sample.add_argument("--size", type=int, default=40)
    p_sample.add_argument("--cond-share", type=float, default=0.22)
    p_sample.add_argument("--recall-pages", type=int, default=6)
    p_sample.add_argument("--seed", type=int, default=42)
    p_sample.add_argument("--force", action="store_true", help="Перезаписать существующую разметку")

    p_eval = sub.add_parser("evaluate", help="Посчитать метрики по заполненному листу")
    p_eval.add_argument("--dir", type=Path, default=Path("data/etalon"))
    p_eval.add_argument("--offers", type=Path, help="offers для расчёта полноты (recall)")
    p_eval.add_argument("-o", "--output", type=Path, default=Path("data/reports/etalon.json"))

    p_scen = sub.add_parser("scenario", help="Проверить один сценарий на 10–15 независимых компаниях")
    p_scen.add_argument("input_file", type=Path, help="Входной offers.csv или normalized.jsonl")
    p_scen.add_argument("--operation", type=str, required=True, help="Код операции (например dust_cleaning или ram_replacement)")
    p_scen.add_argument("--limit", type=int, default=15, help="Максимум компаний (по умолчанию 15)")
    p_scen.add_argument("-o", "--output", type=Path, default=Path("data/reports/scenario_10_15.csv"))
    p_scen.add_argument("--summary-out", type=Path, default=None)

    for command in (p_sample, p_eval, p_scen):
        command.add_argument("--sources", type=Path, default=Path("data/sources_spb.csv"), help="Реестр источников")

    args = cli.parse_args()
    sources = load_sources(args.sources)

    def _offers(path: Path) -> list[dict[str, Any]]:
        offers, info = apply_sources(load_offers(path), sources)
        print(
            f"Реестр: URL не из реестра {len(info['unknown_urls'])}, "
            f"строк без URL (только имя файла) {info['local_file_rows']}",
            file=sys.stderr,
        )
        return offers

    if args.command == "sample":
        out: Path = args.out_dir
        if (out / "etalon_blind.csv").exists() and not args.force:
            cli.error(f"{out}/etalon_blind.csv уже есть; чтобы перезаписать разметку, добавьте --force")
        offers = _offers(args.input_file)
        blind, key, manifest = build_etalon_sample(
            offers, min_rows=args.size, min_conditional_share=args.cond_share, seed=args.seed
        )
        manifest["input_sha256"] = hashlib.sha256(args.input_file.read_bytes()).hexdigest()
        manifest["sources_sha256"] = hashlib.sha256(args.sources.read_bytes()).hexdigest()
        # все страницы из реестра, включая те, где парсер ничего не нашёл
        urls = [row["url"] for row in sources.values()]
        if not any(o["url"].startswith("http") for o in offers):
            urls = [o["url"] for o in offers]  # локальный прогон по HTML-файлам
        recall = build_recall_pages(urls, pages=args.recall_pages, seed=args.seed)
        _write_csv(out / "etalon_blind.csv", BLIND_FIELDNAMES, blind, ";")
        _write_csv(out / "etalon_key.csv", list(key[0]), key, ";")
        _write_csv(out / "etalon_recall.csv", list(recall[0]), recall, ";")
        (out / "etalon_manifest.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        print(json.dumps({k: v for k, v in manifest.items() if k != "vocab"}, ensure_ascii=False, indent=2))

    elif args.command == "evaluate":
        d: Path = args.dir
        report = evaluate_etalon(d / "etalon_blind.csv", d / "etalon_key.csv", d / "etalon_manifest.json")
        if args.offers:
            report.update(evaluate_recall(d / "etalon_recall.csv", _offers(args.offers)))
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps(report, ensure_ascii=False, indent=2))

    elif args.command == "scenario":
        offers = _offers(args.input_file)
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