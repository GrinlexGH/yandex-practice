"""Контракты данных и валидация под схему БД (ветка database)."""

from __future__ import annotations

from typing import Any

EXTRACTION_SCHEMA_VERSION = "1.0"
PARSER_VERSION = "1.0"

# Единый справочник целевых операций (соответствует migrations/20261207101919_seed_operations.sql)
OPERATION_NAMES: dict[str, str] = {
    "battery_replacement": "Замена аккумулятора",
    "thermal_paste_replacement": "Замена термопасты",
    "windows_installation": "Установка Windows",
    "dust_cleaning": "Чистка от пыли",
    "ram_replacement": "Замена ОЗУ",
}
OPERATION_CODES = tuple(OPERATION_NAMES)

# CHECK-ограничения из migrations/20261207101850_init_schema.sql
PRICE_TYPES = (
    "exact",
    "from",
    "range",
    "zero_conditional",
    "negotiable",
    "missing",
)

UNITS = (
    "per_service",
    "per_hour",
    "per_item",
    "unknown",
)

WORK_SCOPES = (
    "work_only",
    "with_parts",
    "diagnostics_only",
    "callout_only",
    "unknown",
)

CONDITION_KEYS = (
    "parts",
    "callout",
    "diagnostics",
    "disassembly",
    "min_order",
    "surcharges",
    "zero_condition",
)

SCRAPE_ERROR_STAGES = (
    "fetch",
    "extract",
    "llm_parse",
    "save",
)

PAGE_CONDITION_KEYS = (
    "pricing_note",
    "parts_note",
    "callout_note",
    "diagnostics_note",
    "disassembly_note",
    "min_order_note",
    "surcharges_note",
)

# JSON-схема ответа Ollama для extractor.py
EXTRACTION_JSON_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "page_currency": {"type": "string"},
        "page_conditions": {
            "type": "object",
            "properties": {key: {"type": "string"} for key in PAGE_CONDITION_KEYS},
            "required": list(PAGE_CONDITION_KEYS),
            "additionalProperties": False,
        },
        "items": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "service_raw": {"type": "string"},
                    "price_raw": {"anyOf": [{"type": "string"}, {"type": "null"}]},
                    "unit_raw": {"type": "string"},
                    "condition_raw": {"type": "string"},
                    "evidence_quote": {"type": "string"},
                },
                "required": [
                    "service_raw",
                    "price_raw",
                    "unit_raw",
                    "condition_raw",
                    "evidence_quote",
                ],
                "additionalProperties": False,
            },
        },
    },
    "required": ["page_currency", "page_conditions", "items"],
    "additionalProperties": False,
}


def default_conditions() -> dict[str, str]:
    """Словарь условий с обязательным значением 'unknown' для всех 7 ключей."""
    return {key: "unknown" for key in CONDITION_KEYS}


def default_page_conditions() -> dict[str, str]:
    """Словарь общих примечаний страницы по умолчанию."""
    return {key: "unknown" for key in PAGE_CONDITION_KEYS}


def validate_extracted_payload(payload: Any) -> dict[str, Any]:
    """Проверяет и нормализует пустые строки в ответе LLM."""
    if not isinstance(payload, dict):
        raise TypeError("Ожидался JSON-объект с полями page_currency, page_conditions, items.")

    expected_top = {"page_currency", "page_conditions", "items"}
    if set(payload.keys()) != expected_top:
        raise ValueError(
            f"Ожидались поля {', '.join(sorted(expected_top))}, получены: {', '.join(sorted(payload.keys()))}."
        )

    currency = payload["page_currency"]
    if not isinstance(currency, str) or not currency.strip():
        payload["page_currency"] = "unknown"
    else:
        payload["page_currency"] = currency.strip()

    page_conds = payload["page_conditions"]
    if not isinstance(page_conds, dict) or set(page_conds.keys()) != set(PAGE_CONDITION_KEYS):
        raise ValueError("Поле page_conditions должно содержать все обязательные ключи.")
    for key in PAGE_CONDITION_KEYS:
        val = page_conds[key]
        if not isinstance(val, str):
            raise TypeError(f"page_conditions.{key} должно быть строкой.")
        page_conds[key] = val.strip() if val.strip() else "unknown"

    items = payload["items"]
    if not isinstance(items, list):
        raise TypeError("Поле items должно быть массивом.")

    item_fields = ("service_raw", "price_raw", "unit_raw", "condition_raw", "evidence_quote")
    expected_item_keys = set(item_fields)
    cleaned_items: list[dict[str, Any]] = []
    for idx, row in enumerate(items, start=1):
        if not isinstance(row, dict) or set(row.keys()) != expected_item_keys:
            raise ValueError(f"Запись {idx}: ожидаются поля {', '.join(item_fields)}.")

        service_raw = row["service_raw"]
        if not isinstance(service_raw, str) or not service_raw.strip():
            raise ValueError(f"Запись {idx}: поле service_raw должно быть непустой строкой.")
        row["service_raw"] = service_raw.strip()

        price_raw = row["price_raw"]
        if price_raw is not None:
            if not isinstance(price_raw, str):
                raise ValueError(f"Запись {idx}: поле price_raw должно быть строкой или null.")
            row["price_raw"] = price_raw.strip() or None

        for opt_field in ("unit_raw", "condition_raw", "evidence_quote"):
            val = row[opt_field]
            if not isinstance(val, str):
                raise TypeError(f"Запись {idx}: поле {opt_field} должно быть строкой.")
            row[opt_field] = val.strip() if val.strip() else "unknown"

        cleaned_items.append(row)

    payload["items"] = cleaned_items
    return payload


def validate_offer_record(offer: dict[str, Any]) -> None:
    """Проверяет соответствие нормализованной записи CHECK-ограничениям таблицы offers."""
    op_code = offer.get("operation_code")
    if op_code is not None and op_code not in OPERATION_CODES:
        raise ValueError(f"Неизвестный operation_code: {op_code!r}")

    raw_operation = offer.get("raw_operation")
    if not isinstance(raw_operation, str) or not raw_operation.strip():
        raise ValueError("raw_operation должен быть непустой строкой.")

    price_type = offer.get("price_type")
    if price_type not in PRICE_TYPES:
        raise ValueError(f"Недопустимый price_type: {price_type!r}")

    price_min = offer.get("price_min")
    price_max = offer.get("price_max")
    if price_min is not None and price_min < 0:
        raise ValueError(f"price_min не может быть отрицательным: {price_min}")
    if price_max is not None and price_max < 0:
        raise ValueError(f"price_max не может быть отрицательным: {price_max}")
    if price_max is not None and (price_min is None or price_max < price_min):
        raise ValueError(
            f"Нарушено chk_offers_price_bounds: price_min={price_min}, price_max={price_max}"
        )

    unit = offer.get("unit")
    if unit not in UNITS:
        raise ValueError(f"Недопустимый unit: {unit!r}")

    work_scope = offer.get("work_scope")
    if work_scope not in WORK_SCOPES:
        raise ValueError(f"Недопустимый work_scope: {work_scope!r}")

    conditions = offer.get("conditions")
    if not isinstance(conditions, dict) or set(conditions.keys()) != set(CONDITION_KEYS):
        raise ValueError(
            f"conditions должен содержать ровно ключи: {', '.join(CONDITION_KEYS)}"
        )

    rule_version = offer.get("rule_version")
    if not isinstance(rule_version, str) or not rule_version.strip():
        raise ValueError("rule_version должен быть непустой строкой.")
