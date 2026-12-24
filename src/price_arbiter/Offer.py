from __future__ import annotations

from dataclasses import dataclass, fields
from datetime import datetime
from decimal import Decimal
from typing import Any, Literal, get_args

PriceType = Literal["exact", "from", "range", "zero_conditional", "negotiable", "missing"]
PRICE_TYPE_ORDER: dict[str, int] = {t: i for i, t in enumerate(get_args(PriceType))}


@dataclass(slots=True)
class Offer:
    #Одна строка таблицы offers. Поля совпадают с колонками таблицы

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
        # Колонки, которых нет в строке, получают None; лишние колонки игнорируются.
        return cls(**{f.name: row.get(f.name) for f in fields(cls)})