from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Hashable, Iterable
from dataclasses import dataclass
from decimal import Decimal
from typing import TYPE_CHECKING

from price_arbiter import Offer.py

TARGET_COMPANIES = 10


@dataclass(frozen=True, slots=True)
class GroupStats:
    offer_count: int  # сколько предложений с числовой ценой вошло в расчёт
    independent_companies: int  # сколько независимых компаний (сети считаются одной)
    price_min: Decimal
    p25: Decimal
    median: Decimal
    p75: Decimal
    price_max: Decimal
    meets_target: bool  # независимых компаний не меньше целевого числа


def percentile(sorted_values: list[Decimal], q: Decimal) -> Decimal:
    """Процентиль q (от 0 до 1) с линейной интерполяцией.

    Совпадает по смыслу с percentile_cont в PostgreSQL: позиция = q * (n - 1),
    если она попадает между двумя значениями, результат лежит между ними
    пропорционально дробной части позиции.
    """
    if not sorted_values:
        raise ValueError("Нельзя считать процентиль пустого набора")
    if not Decimal(0) <= q <= Decimal(1):
        raise ValueError("q должно быть в диапазоне от 0 до 1")

    pos = q * (len(sorted_values) - 1)
    lo = int(pos)  # для неотрицательного числа int() даёт округление вниз
    hi = min(lo + 1, len(sorted_values) - 1)
    frac = pos - lo
    return sorted_values[lo] + (sorted_values[hi] - sorted_values[lo]) * frac


def group_stats(
    offers: Iterable[Offer],
    company_of: Callable[[Offer], Hashable],
    *,
    target_companies: int = TARGET_COMPANIES,
) -> GroupStats | None:
    """Статистика по одной группе предложений.

    offers      - предложения ОДНОГО типа цены и ОДНОЙ группы сопоставимости
                  (город, операция, единица, состав работ). Это проверяется
                  только для типа цены; группировку обеспечивает вызывающий код.
    company_of  - функция, возвращающая ключ независимой компании для предложения
                  (company_group, а если его нет, то company_name).

    Возвращает None, если в группе нет ни одной числовой цены.
    """
    items = list(offers)

    # Нельзя смешивать, например, точные цены и нижние границы «от».
    price_types = {o.price_type for o in items}
    if len(price_types) > 1:
        raise ValueError(f"В группе смешаны типы цен: {sorted(price_types)}")

    # Предложения без числовой цены (negotiable, missing) в статистику не входят.
    priced = [o for o in items if o.price_min is not None]
    if not priced:
        return None

    prices = sorted(o.price_min for o in priced)
    companies = {company_of(o) for o in priced}

    return GroupStats(
        offer_count=len(prices),
        independent_companies=len(companies),
        price_min=prices[0],
        p25=percentile(prices, Decimal("0.25")),
        median=percentile(prices, Decimal("0.50")),
        p75=percentile(prices, Decimal("0.75")),
        price_max=prices[-1],
        meets_target=len(companies) >= target_companies,
    )


def stats_by_group(
    offers: Iterable[Offer],
    group_key: Callable[[Offer], Hashable],
    company_of: Callable[[Offer], Hashable],
    *,
    price_type: str = "exact",
) -> dict[Hashable, GroupStats]:
    """Раскладывает предложения нужного типа цены по группам и считает group_stats."""
    buckets: dict[Hashable, list[Offer]] = defaultdict(list)
    for offer in offers:
        if offer.price_type == price_type:
            buckets[group_key(offer)].append(offer)

    result: dict[Hashable, GroupStats] = {}
    for key, items in buckets.items():
        stats = group_stats(items, company_of)
        if stats is not None:
            result[key] = stats
    return dict(sorted(result.items(), key=lambda kv: str(kv[0])))


def load_company_keys() -> dict[int, str]:
    """Словарь {source_id: ключ компании}: company_group, а при его отсутствии company_name."""
    from database import get_connection  # импорт внутри, чтобы модуль работал без БД

    sql = "SELECT id, COALESCE(company_group, company_name) AS company_key FROM sources"
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute(sql)
        return {row["id"]: row["company_key"] for row in cur.fetchall()}
