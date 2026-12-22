"""Потоковое чтение offers и отбор топ-N по цене без загрузки всей таблицы.

Запуск из корня проекта:

    uv run python -m price_arbiter.stream_top_offers --price-type exact --top 500
"""

from __future__ import annotations

import argparse
import heapq
import sys
from collections.abc import Iterator
from dataclasses import dataclass, fields
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal, get_args

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from database.connection import get_connection

PriceType = Literal["exact", "from", "range", "zero_conditional", "negotiable", "missing"]
PRICE_TYPE_ORDER: dict[str, int] = {t: i for i, t in enumerate(get_args(PriceType))}


@dataclass(slots=True)
class Offer:
    """Одна строка таблицы offers. Поля совпадают с колонками таблицы."""

    id: int
    snapshot_id: int | None
    source_id: int
    raw_page_id: int | None
    extracted_page_id: int | None
    operation_id: int | None
    raw_operation: str
    raw_price: str | None
    price_type: str  # одно из значений PriceType
    price_min: Decimal | None
    price_max: Decimal | None
    currency: str
    unit: str
    work_scope: str
    conditions: dict[str, Any]
    condition_text: str | None
    evidence_quote: str | None
    rule_version: str
    llm_model: str | None
    parsed_at: datetime | None

    @classmethod
    def from_row(cls, row: dict[str, Any]) -> Offer:
        """Колонки, которых нет в строке, получают None; лишние колонки игнорируются."""
        return cls(**{f.name: row.get(f.name) for f in fields(cls)})


def iter_offers(
    snapshot_id: int | None = None,
    rule_version: str | None = None,
    price_type: str | None = None,
    batch_size: int = 1000,
) -> Iterator[Offer]:
    where = ["price_type <> 'missing'"]  # предложения без цены не участвуют в сортировке
    params: dict[str, Any] = {}
    if snapshot_id is not None:
        where.append("snapshot_id = %(snapshot_id)s")
        params["snapshot_id"] = snapshot_id
    if rule_version is not None:
        where.append("rule_version = %(rule_version)s")
        params["rule_version"] = rule_version
    if price_type is not None:
        where.append("price_type = %(price_type)s")
        params["price_type"] = price_type

    sql = "SELECT * FROM offers WHERE " + " AND ".join(where)

    with get_connection() as conn, conn.cursor(name="offers_stream") as cur:
        cur.itersize = batch_size
        cur.execute(sql, params)
        for row in cur:
            yield Offer.from_row(row)


def top_n_by_price(
    offers: Iterator[Offer],
    n: int = 500,
) -> list[Offer]:
    if n <= 0:
        return []
    heap: list[tuple[Decimal, int, Offer]] = []  # (оценка, id, предложение)
    for offer in offers:
        if offer.price_min is None:
            continue
        score = -offer.price_min  # max-куча через инверсию знака: держим N самых дешёвых
        item = (score, offer.id, offer)  # id нужен, чтобы при равных ценах не сравнивать Offer
        if len(heap) < n:
            heapq.heappush(heap, item)
        elif score > heap[0][0]:
            heapq.heapreplace(heap, item)

    heap.sort(reverse=True)
    return [offer for _, _, offer in heap]


def main() -> None:
    parser = argparse.ArgumentParser(description="Топ-N предложений по цене")
    parser.add_argument("--snapshot-id", type=int, default=None)
    parser.add_argument("--rule-version", default=None)
    parser.add_argument("--top", type=int, default=500)
    parser.add_argument("--price-type", default=["exact"], nargs="*", type=str)
    args = parser.parse_args()

    for price_type in args.price_type:
        stream = iter_offers(
            snapshot_id=args.snapshot_id,
            rule_version=args.rule_version,
            price_type=price_type,
        )
        top = top_n_by_price(stream, args.top)

        print(f"Отобрано: {len(top)} с типом цены {price_type}")
        for o in top:
            print(f"  id={o.id}  {o.price_min}  {o.raw_operation}")


if __name__ == "__main__":
    main()
