"""Сравнение снимков нормализованных прайсов и частичный пересчёт затронутых групп (Часть 2)."""

from __future__ import annotations

import argparse
import json
import sys
import time
from collections import Counter
from pathlib import Path
from typing import Any

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from parser.batch import (
    compute_group_stats,
    is_offer_allowed_for_stats,
    offer_group_label,
)

COMPARED_FIELDS = (
    "operation_code",
    "price_type",
    "price_min",
    "price_max",
    "unit",
    "work_scope",
    "conditions",
)


def _offer_identity(offer: dict[str, Any]) -> tuple[str, str]:
    source = str(offer.get("source_url") or offer.get("source_file") or "unknown")
    raw_op = str(offer.get("raw_operation") or "").strip().casefold()
    return (source, raw_op)


def _index_offers(offers: list[dict[str, Any]]) -> dict[tuple[str, str, int], dict[str, Any]]:
    """Нумерует одноимённые услуги одной страницы, чтобы они не затирали друг друга."""
    seen: Counter[tuple[str, str]] = Counter()
    indexed: dict[tuple[str, str, int], dict[str, Any]] = {}
    for offer in sorted(offers, key=lambda o: json.dumps([o.get(f) for f in COMPARED_FIELDS])):
        identity = _offer_identity(offer)
        indexed[(*identity, seen[identity])] = offer
        seen[identity] += 1
    return indexed


def _offer_group_label(offer: dict[str, Any]) -> str:
    return offer_group_label(offer)


def load_jsonl(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    with path.open("r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


def diff_snapshots(
    prev_offers: list[dict[str, Any]],
    curr_offers: list[dict[str, Any]],
    *,
    unavailable_sources: set[str] | None = None,
) -> dict[str, Any]:
    """Сравнивает два снимка и возвращает new, changed, removed, unavailable и затронутые группы."""
    unavailable = unavailable_sources or set()

    prev_map = _index_offers(prev_offers)
    curr_map = _index_offers(curr_offers)

    new_items: list[dict[str, Any]] = []
    changed_items: list[dict[str, Any]] = []
    removed_items: list[dict[str, Any]] = []
    unavailable_items: list[dict[str, Any]] = []
    affected_groups: set[str] = set()

    for key, curr in curr_map.items():
        if key not in prev_map:
            new_items.append(curr)
            affected_groups.add(_offer_group_label(curr))
        else:
            prev = prev_map[key]
            diffs = {
                field: {"prev": prev.get(field), "curr": curr.get(field)}
                for field in COMPARED_FIELDS
                if prev.get(field) != curr.get(field)
            }
            if diffs:
                changed_items.append(
                    {
                        "source": key[0],
                        "raw_operation": curr["raw_operation"],
                        "changes": diffs,
                    }
                )
                affected_groups.add(_offer_group_label(prev))
                affected_groups.add(_offer_group_label(curr))

    for key, prev in prev_map.items():
        if key not in curr_map:
            if key[0] in unavailable:
                unavailable_items.append(prev)
                affected_groups.add(_offer_group_label(prev))
            else:
                removed_items.append(prev)
                affected_groups.add(_offer_group_label(prev))

    return {
        "counts": {
            "new": len(new_items),
            "changed": len(changed_items),
            "removed": len(removed_items),
            "unavailable_page": len(unavailable_items),
            "affected_groups": len(affected_groups),
        },
        "affected_groups": sorted(affected_groups),
        "new": new_items,
        "changed": changed_items,
        "removed": removed_items,
        "unavailable_page": unavailable_items,
    }


def incremental_recalculate(
    prev_stats: dict[str, dict[str, Any]],
    curr_offers: list[dict[str, Any]],
    affected_groups: set[str],
    *,
    benchmark_full: bool = False,
) -> tuple[dict[str, dict[str, Any]], dict[str, float | int | None]]:
    """Пересчитывает статистики только для затронутых групп (полный прогон — только при benchmark_full=True)."""
    t_partial_start = time.perf_counter()
    updated_stats = dict(prev_stats)
    filtered_offers = [
        o
        for o in curr_offers
        if is_offer_allowed_for_stats(o) and _offer_group_label(o) in affected_groups
    ]
    recomputed = compute_group_stats(filtered_offers)
    for group in affected_groups:
        if group in recomputed:
            updated_stats[group] = recomputed[group]
        else:
            updated_stats.pop(group, None)
    partial_sec = round(time.perf_counter() - t_partial_start, 6)

    full_sec: float | None = None
    if benchmark_full:
        t_full_start = time.perf_counter()
        _ = compute_group_stats(curr_offers)
        full_sec = round(time.perf_counter() - t_full_start, 6)

    return updated_stats, {
        "partial_recalc_sec": partial_sec,
        "full_recalc_sec": full_sec,
        "recomputed_groups": len(affected_groups),
        "total_groups": len(updated_stats),
    }


def main() -> None:
    cli = argparse.ArgumentParser(description="Сравнение двух снимков normalized JSONL.")
    cli.add_argument("prev_jsonl", type=Path, help="Предыдущий снимок")
    cli.add_argument("curr_jsonl", type=Path, help="Новый снимок")
    cli.add_argument(
        "--unavailable",
        nargs="*",
        default=[],
        help="Список недоступных источников (URL или имён файлов)",
    )
    cli.add_argument(
        "--benchmark-full",
        action="store_true",
        help="Дополнительно замерить полный пересчёт для сравнения с частичным",
    )
    cli.add_argument("-o", "--output", type=Path, default=None, help="Файл для отчёта JSON")
    args = cli.parse_args()

    prev_offers = load_jsonl(args.prev_jsonl)
    curr_offers = load_jsonl(args.curr_jsonl)

    diff = diff_snapshots(
        prev_offers,
        curr_offers,
        unavailable_sources=set(args.unavailable),
    )
    prev_stats = compute_group_stats(prev_offers)
    updated_stats, cost = incremental_recalculate(
        prev_stats,
        curr_offers,
        set(diff["affected_groups"]),
        benchmark_full=args.benchmark_full,
    )

    report = {
        "counts": diff["counts"],
        "affected_groups": diff["affected_groups"],
        "recalc_cost": cost,
        "updated_stats": updated_stats,
        "changed_sample": diff["changed"][:20],
    }

    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report["counts"], ensure_ascii=False, indent=2))
    print(json.dumps(report["recalc_cost"], ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()