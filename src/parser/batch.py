"""Пакетная обработка HTML и нормализация с замером времени и пиковой памяти.

Поддерживает:
- extract: пакетный прогон папки с HTML через extractor.py с возобновлением без дублей
  (по content_hash и parser_version) и паузами между запросами;
- normalize: пересчёт архива extracted/*.json целиком или порциями (--chunk-size)
  с расчётом статистик (n_companies, median, p25, p75) и сравнением среднего медиан
  порций с точной общей медианой (требование Части 2 кейса).
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import tracemalloc
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any
from urllib.error import URLError

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from parser.extractor import (
    DEFAULT_MODEL,
    DEFAULT_OLLAMA_URL,
    ContextLimitError,
    append_scrape_error,
    compute_content_hash,
    extract_from_html,
)
from parser.normalizer import (
    DEFAULT_RULES_PATH,
    load_rules,
    normalize_extracted_payload,
)
from parser.schemas import PARSER_VERSION


def _value_at_rank(sorted_items: list[tuple[float, int]], rank: int) -> float:
    acc = 0
    for val, cnt in sorted_items:
        acc += cnt
        if acc > rank:
            return val
    return sorted_items[-1][0]


def _weighted_quantile(freq: Counter[float], q: float) -> float | None:
    """Точный квантиль (0..1) по частотному словарю без разворачивания в полный массив."""
    total = sum(freq.values())
    if total == 0:
        return None
    sorted_items = sorted(freq.items())
    pos = (total - 1) * q
    low_idx = int(pos)
    high_idx = min(low_idx + 1, total - 1)
    frac = pos - low_idx
    low_val = _value_at_rank(sorted_items, low_idx)
    high_val = low_val if high_idx == low_idx else _value_at_rank(sorted_items, high_idx)
    return round(low_val + (high_val - low_val) * frac, 2)


def is_offer_allowed_for_stats(offer: dict[str, Any]) -> bool:
    """Единое правило допуска строк к статистике (отсекает инъекции и ungrounded)."""
    sec = offer.get("security_flags") or {}
    return not (sec.get("injection_suspect") or sec.get("price_grounded") is False)


def _group_key(offer: dict[str, Any]) -> tuple[str, str, str, str, str]:
    meta = offer.get("source_meta") or {}
    city = str(meta.get("city") or "unknown")
    operation = str(offer.get("operation_code") or "unmapped")
    unit = str(offer.get("unit") or "unknown")
    work_scope = str(offer.get("work_scope") or "unknown")
    price_type = str(offer.get("price_type") or "unknown")
    return (city, operation, unit, work_scope, price_type)


def offer_group_label(offer: dict[str, Any]) -> str:
    return "|".join(_group_key(offer))


def _company_key(offer: dict[str, Any]) -> str:
    meta = offer.get("source_meta") or {}
    return str(
        meta.get("company_group")
        or meta.get("company_name")
        or offer.get("source_url")
        or offer.get("source_file")
        or "unknown"
    )


def compute_group_stats(offers: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Считает число независимых исполнителей, медиану и p25–p75 по группам."""
    group_freqs: dict[tuple[str, str, str, str, str], Counter[float]] = defaultdict(Counter)
    group_companies: dict[tuple[str, str, str, str, str], set[str]] = defaultdict(set)

    for offer in offers:
        if not is_offer_allowed_for_stats(offer):
            continue
        price = offer.get("price_min")
        if price is None:
            continue
        key = _group_key(offer)
        group_freqs[key][float(price)] += 1
        group_companies[key].add(_company_key(offer))

    result: dict[str, dict[str, Any]] = {}
    for key, freq in sorted(group_freqs.items()):
        label = "|".join(key)
        result[label] = {
            "city": key[0],
            "operation_code": key[1],
            "unit": key[2],
            "work_scope": key[3],
            "price_type": key[4],
            "n_offers": sum(freq.values()),
            "n_companies": len(group_companies[key]),
            "p25": _weighted_quantile(freq, 0.25),
            "median": _weighted_quantile(freq, 0.50),
            "p75": _weighted_quantile(freq, 0.75),
        }
    return result


def run_batch_extract(
    input_dir: Path,
    output_dir: Path,
    *,
    error_log: Path,
    model: str = DEFAULT_MODEL,
    ollama_url: str = DEFAULT_OLLAMA_URL,
    pause_sec: float = 0.0,
    resume: bool = True,
    save_compressed: bool = True,
    verbose: bool = True,
) -> dict[str, Any]:
    """Пакетно извлекает сырые данные из всех HTML в папке с пропуском уже готовых."""
    output_dir.mkdir(parents=True, exist_ok=True)
    html_files = sorted(input_dir.glob("*.html"))

    processed = 0
    skipped = 0
    failed = 0
    started = time.perf_counter()

    for idx, html_path in enumerate(html_files, start=1):
        out_path = output_dir / f"{html_path.stem}.extracted.json"
        compressed_path = (
            output_dir / f"{html_path.stem}.compressed.txt" if save_compressed else None
        )
        html = html_path.read_text(encoding="utf-8")
        content_hash = compute_content_hash(html)

        if resume and out_path.exists():
            try:
                existing = json.loads(out_path.read_text(encoding="utf-8"))
                if (
                    existing.get("content_hash") == content_hash
                    and existing.get("parser_version") == PARSER_VERSION
                ):
                    skipped += 1
                    if verbose:
                        print(f"[{idx}/{len(html_files)}] Пропуск (уже обработан): {html_path.name}")
                    continue
            except (OSError, ValueError):
                pass

        if verbose:
            print(f"[{idx}/{len(html_files)}] Обработка: {html_path.name}", flush=True)

        try:
            result = extract_from_html(
                html,
                source_file=html_path.name,
                model=model,
                ollama_url=ollama_url,
                verbose=verbose,
                compressed_output_path=compressed_path,
            )
            out_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
            processed += 1
        except (ContextLimitError, URLError) as error:
            append_scrape_error(
                error_log,
                stage="llm_parse",
                url=str(html_path.resolve()),
                error_message=str(error),
            )
            failed += 1
        except (OSError, ValueError, TypeError, KeyError) as error:
            append_scrape_error(
                error_log,
                stage="extract",
                url=str(html_path.resolve()),
                error_message=str(error),
            )
            failed += 1

        if pause_sec > 0 and idx < len(html_files):
            time.sleep(pause_sec)

    return {
        "total_files": len(html_files),
        "processed": processed,
        "skipped": skipped,
        "failed": failed,
        "elapsed_sec": round(time.perf_counter() - started, 3),
    }


def run_batch_normalize(
    extracted_dir: Path,
    output_jsonl: Path,
    *,
    rules_path: Path = DEFAULT_RULES_PATH,
    chunk_size: int | None = None,
) -> dict[str, Any]:
    """Нормализует архив extracted JSON целиком или порциями с замером времени и памяти."""
    rules = load_rules(rules_path)
    json_files = sorted(extracted_dir.glob("*.json"))
    output_jsonl.parent.mkdir(parents=True, exist_ok=True)

    tracemalloc.start()
    started = time.perf_counter()

    total_offers = 0
    comparable_offers = 0
    # Точное объединение частот по группам (работает одинаково и порциями, и целиком)
    merged_freqs: dict[tuple[str, str, str, str, str], Counter[float]] = defaultdict(Counter)
    merged_companies: dict[tuple[str, str, str, str, str], set[str]] = defaultdict(set)
    # Наивные медианы по порциям — чтобы продемонстрировать расхождение со строгой медианой
    chunk_medians: dict[tuple[str, str, str, str, str], list[float]] = defaultdict(list)

    effective_chunk = chunk_size if chunk_size and chunk_size > 0 else max(len(json_files), 1)

    with output_jsonl.open("w", encoding="utf-8") as out:
        for start_idx in range(0, len(json_files), effective_chunk):
            batch_files = json_files[start_idx : start_idx + effective_chunk]
            chunk_freqs: dict[tuple[str, str, str, str, str], Counter[float]] = defaultdict(Counter)

            for json_path in batch_files:
                raw_data = json.loads(json_path.read_text(encoding="utf-8"))
                offers = normalize_extracted_payload(raw_data, rules=rules)
                for offer in offers:
                    if not is_offer_allowed_for_stats(offer):
                        continue
                    out.write(json.dumps(offer, ensure_ascii=False) + "\n")
                    total_offers += 1
                    if offer["is_comparable"]:
                        comparable_offers += 1

                    price = offer.get("price_min")
                    if price is not None:
                        key = _group_key(offer)
                        merged_freqs[key][float(price)] += 1
                        merged_companies[key].add(_company_key(offer))
                        chunk_freqs[key][float(price)] += 1

            for key, freq in chunk_freqs.items():
                med = _weighted_quantile(freq, 0.50)
                if med is not None:
                    chunk_medians[key].append(med)

    elapsed_sec = round(time.perf_counter() - started, 4)
    _, peak_bytes = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    stats: dict[str, dict[str, Any]] = {}
    for key, freq in sorted(merged_freqs.items()):
        label = "|".join(key)
        exact_median = _weighted_quantile(freq, 0.50)
        per_chunk = chunk_medians.get(key, [])
        naive_mean_of_medians = (
            round(sum(per_chunk) / len(per_chunk), 2) if per_chunk else None
        )
        stats[label] = {
            "city": key[0],
            "operation_code": key[1],
            "unit": key[2],
            "work_scope": key[3],
            "price_type": key[4],
            "n_offers": sum(freq.values()),
            "n_companies": len(merged_companies[key]),
            "p25": _weighted_quantile(freq, 0.25),
            "median": exact_median,
            "p75": _weighted_quantile(freq, 0.75),
            "naive_mean_of_chunk_medians": naive_mean_of_medians,
        }

    return {
        "mode": "chunked" if chunk_size else "full",
        "chunk_size": chunk_size,
        "rule_version": rules["rule_version"],
        "files_processed": len(json_files),
        "total_offers": total_offers,
        "comparable_offers": comparable_offers,
        "elapsed_sec": elapsed_sec,
        "peak_memory_kb": round(peak_bytes / 1024, 2),
        "group_stats": stats,
    }


def main() -> None:
    cli = argparse.ArgumentParser(description="Пакетный запуск extract / normalize с метриками.")
    sub = cli.add_subparsers(dest="command", required=True)

    p_ext = sub.add_parser("extract", help="Пакетное извлечение из папки HTML через Ollama")
    p_ext.add_argument("input_dir", type=Path)
    p_ext.add_argument("output_dir", type=Path)
    p_ext.add_argument("--error-log", type=Path, default=Path("data/logs/scrape_errors.jsonl"))
    p_ext.add_argument("--model", type=str, default=DEFAULT_MODEL)
    p_ext.add_argument("--ollama-url", type=str, default=DEFAULT_OLLAMA_URL)
    p_ext.add_argument("--pause", type=float, default=0.0)
    p_ext.add_argument("--no-resume", action="store_true")
    p_ext.add_argument("--no-save-compressed", action="store_true")

    p_norm = sub.add_parser("normalize", help="Пакетная нормализация архива extracted JSON")
    p_norm.add_argument("extracted_dir", type=Path)
    p_norm.add_argument("output_jsonl", type=Path)
    p_norm.add_argument("--rules", type=Path, default=DEFAULT_RULES_PATH)
    p_norm.add_argument("--chunk-size", type=int, default=None)
    p_norm.add_argument("--report", type=Path, default=None)

    args = cli.parse_args()
    if args.command == "extract":
        summary = run_batch_extract(
            args.input_dir,
            args.output_dir,
            error_log=args.error_log,
            model=args.model,
            ollama_url=args.ollama_url,
            pause_sec=args.pause,
            resume=not args.no_resume,
            save_compressed=not args.no_save_compressed,
        )
        print(json.dumps(summary, ensure_ascii=False, indent=2))
    elif args.command == "normalize":
        report = run_batch_normalize(
            args.extracted_dir,
            args.output_jsonl,
            rules_path=args.rules,
            chunk_size=args.chunk_size,
        )
        if args.report:
            args.report.parent.mkdir(parents=True, exist_ok=True)
            args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
