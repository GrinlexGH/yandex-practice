from __future__ import annotations

import argparse
import heapq
from collections.abc import Iterator
from decimal import Decimal
from typing import Any, Literal

from database.connection import get_connection
from price_arbiter import Offer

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
        score = -offer.price_min # нам нужна max куча, чтобы определть худшую цену из уже записанных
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
            price_type=args.price_type[0],
        )
        top = top_n_by_price(stream, args.top)

        print(f"Отобрано: {len(top)} с типом цены {price_type}")
        for o in top:
            print(f"  id={o.id}  {o.price_min}  {o.raw_operation}")

if __name__ == "__main__":
    main()
