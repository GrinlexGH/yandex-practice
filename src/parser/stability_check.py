"""Проверка стабильности и воспроизводимости локальной LLM на повторных прогонах.

Запускает extractor + normalizer N раз подряд на одних и тех же HTML-страницах
и считает метрики стабильности:
- schema_success_rate (доля валидных прогонов без ошибок JSON/контекста);
- service_set_jaccard_avg (совпадение набора найденных услуг между прогонами);
- price_agreement_rate (доля услуг с идентичными price_type, price_min, price_max во всех прогонах);
- full_normalized_agreement_rate (совпадение операции, типа цены, границ и work_scope);
- grounding_ok_rate (доля числовых цен, подтверждённых текстом страницы);
- статистика времени ответа (min / median / max).
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
from itertools import combinations
from pathlib import Path
from typing import Any
from urllib.error import URLError

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from parser.extractor import (
    DEFAULT_MODEL,
    DEFAULT_OLLAMA_URL,
    ContextLimitError,
    extract_from_html,
)
from parser.normalizer import (
    DEFAULT_RULES_PATH,
    load_rules,
    normalize_extracted_payload,
)


def _jaccard(a: set[str], b: set[str]) -> float:
    if not a and not b:
        return 1.0
    union = a | b
    return len(a & b) / len(union) if union else 1.0


def _offer_price_sig(offer: dict[str, Any]) -> tuple[Any, ...]:
    return (offer["price_type"], offer["price_min"], offer["price_max"])


def _offer_full_sig(offer: dict[str, Any]) -> tuple[Any, ...]:
    return (
        offer["operation_code"],
        offer["price_type"],
        offer["price_min"],
        offer["price_max"],
        offer["unit"],
        offer["work_scope"],
    )


def analyze_runs(
    extracted_runs: list[dict[str, Any]],
    *,
    failed_runs: list[str] | None = None,
    rules: dict[str, Any] | None = None,
    rules_path: Path = DEFAULT_RULES_PATH,
) -> dict[str, Any]:
    """Считает метрики стабильности по серии повторных прогонов одного HTML."""
    active_rules = rules if rules is not None else load_rules(rules_path)
    errors = failed_runs or []
    total_runs = len(extracted_runs) + len(errors)
    succeeded = len(extracted_runs)

    if succeeded == 0:
        return {
            "runs_requested": total_runs,
            "runs_succeeded": 0,
            "schema_success_rate": 0.0,
            "errors": errors,
        }

    normalized_runs = [
        normalize_extracted_payload(run, rules=active_rules) for run in extracted_runs
    ]

    item_counts = [len(offers) for offers in normalized_runs]
    service_sets = [
        {o["raw_operation"].strip().casefold() for o in offers}
        for offers in normalized_runs
    ]

    if len(service_sets) >= 2:
        pair_jaccards = [_jaccard(a, b) for a, b in combinations(service_sets, 2)]
        jaccard_avg = round(sum(pair_jaccards) / len(pair_jaccards), 4)
    else:
        jaccard_avg = 1.0

    # Собираем подписи по каждой уникальной услуге across runs
    all_services = sorted(set().union(*service_sets))
    price_stable = 0
    full_stable = 0
    diffs: list[dict[str, Any]] = []

    run_maps = [
        {o["raw_operation"].strip().casefold(): o for o in offers}
        for offers in normalized_runs
    ]

    for svc in all_services:
        present_in = [rm[svc] for rm in run_maps if svc in rm]
        if len(present_in) == succeeded:
            price_sigs = {_offer_price_sig(o) for o in present_in}
            full_sigs = {_offer_full_sig(o) for o in present_in}
            if len(price_sigs) == 1:
                price_stable += 1
            if len(full_sigs) == 1:
                full_stable += 1
            else:
                diffs.append(
                    {
                        "service": present_in[0]["raw_operation"],
                        "reason": "value_drift_across_runs",
                        "variants": [list(sig) for sig in sorted(full_sigs, key=str)],
                    }
                )
        else:
            diffs.append(
                {
                    "service": present_in[0]["raw_operation"],
                    "reason": f"present_in_{len(present_in)}_of_{succeeded}_runs",
                }
            )

    n_services = len(all_services)
    price_agreement = round(price_stable / n_services, 4) if n_services else 1.0
    full_agreement = round(full_stable / n_services, 4) if n_services else 1.0

    # Проверка стабильности общих условий страницы
    page_conds_sigs = [
        json.dumps(run.get("page_conditions", {}), ensure_ascii=False, sort_keys=True)
        for run in extracted_runs
    ]
    page_conditions_identical = len(set(page_conds_sigs)) == 1

    # Grounding / отсутствие галлюцинаций и инъекций
    total_priced = 0
    grounded_ok = 0
    injection_flags = 0
    for run in extracted_runs:
        for item in run.get("items", []):
            flags = item.get("security_flags") or {}
            if flags.get("injection_suspect"):
                injection_flags += 1
            if flags.get("price_grounded") is not None:
                total_priced += 1
                if flags.get("price_grounded") is True:
                    grounded_ok += 1

    grounding_rate = round(grounded_ok / total_priced, 4) if total_priced else 1.0

    elapsed_list = [
        float(run["llm_stats"]["elapsed_sec"])
        for run in extracted_runs
        if isinstance(run.get("llm_stats"), dict)
        and run["llm_stats"].get("elapsed_sec") is not None
    ]
    timing = (
        {
            "min_sec": round(min(elapsed_list), 3),
            "median_sec": round(statistics.median(elapsed_list), 3),
            "max_sec": round(max(elapsed_list), 3),
        }
        if elapsed_list
        else None
    )

    return {
        "runs_requested": total_runs,
        "runs_succeeded": succeeded,
        "schema_success_rate": round(succeeded / total_runs, 4) if total_runs else 0.0,
        "items_count_per_run": item_counts,
        "items_count_identical": len(set(item_counts)) == 1,
        "unique_services_union": n_services,
        "service_set_jaccard_avg": jaccard_avg,
        "price_agreement_rate": price_agreement,
        "full_normalized_agreement_rate": full_agreement,
        "page_conditions_identical": page_conditions_identical,
        "grounding_ok_rate": grounding_rate,
        "injection_suspect_total": injection_flags,
        "timing": timing,
        "diffs_count": len(diffs),
        "diffs_sample": diffs[:15],
        "errors": errors,
    }


def run_stability_benchmark(
    html_files: list[Path],
    *,
    runs: int = 3,
    model: str = DEFAULT_MODEL,
    ollama_url: str = DEFAULT_OLLAMA_URL,
    rules_path: Path = DEFAULT_RULES_PATH,
    verbose: bool = True,
) -> dict[str, Any]:
    """Прогоняет список HTML-файлов по N раз через Ollama и собирает сводный отчёт."""
    rules = load_rules(rules_path)
    per_file: dict[str, dict[str, Any]] = {}

    for html_path in html_files:
        html = html_path.read_text(encoding="utf-8")
        extracted_runs: list[dict[str, Any]] = []
        failed_runs: list[str] = []

        for run_idx in range(1, runs + 1):
            if verbose:
                print(
                    f"[{html_path.name}] Прогон {run_idx}/{runs}...",
                    flush=True,
                )
            try:
                res = extract_from_html(
                    html,
                    source_file=html_path.name,
                    model=model,
                    ollama_url=ollama_url,
                    verbose=False,
                )
                extracted_runs.append(res)
            except (ContextLimitError, URLError, OSError, ValueError, TypeError, KeyError) as err:
                failed_runs.append(f"run_{run_idx}: {err}")

        per_file[html_path.name] = analyze_runs(
            extracted_runs,
            failed_runs=failed_runs,
            rules=rules,
        )

    valid_metrics = [m for m in per_file.values() if m["runs_succeeded"] > 0]
    summary = {
        "model": model,
        "runs_per_file": runs,
        "files_tested": len(html_files),
        "avg_schema_success_rate": round(
            sum(m["schema_success_rate"] for m in per_file.values()) / len(per_file), 4
        )
        if per_file
        else 0.0,
        "avg_service_jaccard": round(
            sum(m["service_set_jaccard_avg"] for m in valid_metrics) / len(valid_metrics), 4
        )
        if valid_metrics
        else 0.0,
        "avg_price_agreement": round(
            sum(m["price_agreement_rate"] for m in valid_metrics) / len(valid_metrics), 4
        )
        if valid_metrics
        else 0.0,
        "avg_full_agreement": round(
            sum(m["full_normalized_agreement_rate"] for m in valid_metrics) / len(valid_metrics), 4
        )
        if valid_metrics
        else 0.0,
        "avg_grounding_ok": round(
            sum(m["grounding_ok_rate"] for m in valid_metrics) / len(valid_metrics), 4
        )
        if valid_metrics
        else 0.0,
    }

    return {"summary": summary, "per_file": per_file}


def format_markdown_table(report: dict[str, Any]) -> str:
    """Форматирует отчёт стабильности в Markdown-таблицу для отчёта/слайдов."""
    lines = [
        "| Файл | Успех JSON | Услуг по прогонам | Jaccard услуг | Совпадение цен | Полное совпадение | Grounding | Медиана времени |",
        "|---|---:|---|---:|---:|---:|---:|---:|",
    ]
    for fname, m in report["per_file"].items():
        if m["runs_succeeded"] == 0:
            lines.append(f"| {fname} | 0% | — | — | — | — | — | — |")
            continue
        counts = ",".join(str(c) for c in m["items_count_per_run"])
        med_time = f"{m['timing']['median_sec']}с" if m.get("timing") else "—"
        lines.append(
            f"| {fname} "
            f"| {m['schema_success_rate']*100:.0f}% "
            f"| [{counts}] "
            f"| {m['service_set_jaccard_avg']*100:.1f}% "
            f"| {m['price_agreement_rate']*100:.1f}% "
            f"| {m['full_normalized_agreement_rate']*100:.1f}% "
            f"| {m['grounding_ok_rate']*100:.1f}% "
            f"| {med_time} |"
        )
    return "\n".join(lines)


def main() -> None:
    cli = argparse.ArgumentParser(
        description="Проверка стабильности локальной LLM на N повторных прогонах HTML."
    )
    cli.add_argument("html_files", nargs="+", type=Path, help="Один или несколько HTML-файлов")
    cli.add_argument("--runs", type=int, default=3, help="Число повторных прогонов каждого файла (по умолчанию 3)")
    cli.add_argument("--model", type=str, default=DEFAULT_MODEL, help="Имя модели в Ollama")
    cli.add_argument("--ollama-url", type=str, default=DEFAULT_OLLAMA_URL, help="URL Ollama /api/generate")
    cli.add_argument("--rules", type=Path, default=DEFAULT_RULES_PATH, help="Файл правил нормализатора")
    cli.add_argument("-o", "--output", type=Path, default=None, help="Путь для сохранения JSON-отчёта")
    args = cli.parse_args()

    report = run_stability_benchmark(
        args.html_files,
        runs=args.runs,
        model=args.model,
        ollama_url=args.ollama_url,
        rules_path=args.rules,
        verbose=True,
    )

    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    print("\n" + format_markdown_table(report))
    print("\nСводка:", json.dumps(report["summary"], ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
