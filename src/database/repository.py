from __future__ import annotations

from collections.abc import Iterable, Iterator, Mapping
from functools import lru_cache
from pathlib import Path
from typing import Any

from psycopg import Connection
from psycopg.types.json import Jsonb

QUERIES_DIR = Path(__file__).resolve().parent / "queries"
Row = dict[str, Any]


@lru_cache(maxsize=1)
def load_queries(queries_dir: Path = QUERIES_DIR) -> dict[str, str]:
    queries: dict[str, str] = {}
    for sql_file in sorted(queries_dir.glob("*.sql")):
        current_name: str | None = None
        buffer: list[str] = []

        def flush() -> None:
            if current_name is not None:
                sql = "\n".join(buffer).strip()
                if not sql:
                    raise ValueError(f"Пустой SQL-запрос '{current_name}' в {sql_file.name}")
                if current_name in queries:
                    raise ValueError(f"Дублирующееся имя запроса '{current_name}' в {sql_file.name}")
                queries[current_name] = sql

        for line in sql_file.read_text(encoding="utf-8").splitlines():
            stripped = line.strip()
            if stripped.startswith("-- name:"):
                flush()
                current_name = stripped.removeprefix("-- name:").strip()
                buffer = []
            elif current_name is not None:
                buffer.append(line)

        flush()
    return queries


def _wrap_jsonb(value: Any) -> Jsonb | None:
    if value is None:
        return None
    if isinstance(value, Jsonb):
        return value
    return Jsonb(value)


class DatabaseRepository:
    def __init__(self, conn: Connection[Row]) -> None:
        self.conn = conn
        self._queries = load_queries()

    def _query_one(self, name: str, params: Mapping[str, Any] | None = None) -> Row | None:
        with self.conn.cursor() as cur:
            cur.execute(self._queries[name], params)
            return cur.fetchone()

    def _query_all(self, name: str, params: Mapping[str, Any] | None = None) -> list[Row]:
        with self.conn.cursor() as cur:
            cur.execute(self._queries[name], params)
            return list(cur.fetchall())

    def _execute(self, name: str, params: Mapping[str, Any] | None = None) -> int:
        with self.conn.cursor() as cur:
            cur.execute(self._queries[name], params)
            return cur.rowcount

    # --- snapshots ---

    def create_snapshot(self, name: str, description: str | None = None) -> Row:
        row = self._query_one("create_snapshot", {"name": name, "description": description})
        assert row is not None
        return row

    def finish_snapshot(self, snapshot_id: int, status: str = "completed") -> Row | None:
        return self._query_one("finish_snapshot", {"snapshot_id": snapshot_id, "status": status})

    def get_snapshot_by_name(self, name: str) -> Row | None:
        return self._query_one("get_snapshot_by_name", {"name": name})

    def get_latest_snapshot(self) -> Row | None:
        return self._query_one("get_latest_snapshot")

    def list_snapshots(self) -> list[Row]:
        return self._query_all("list_snapshots")

    # --- sources & operations ---

    def upsert_source(
        self,
        *,
        company_name: str,
        city: str,
        url: str,
        discovery_type: str,
        source_platform: str,
        source_kind: str = "company_site",
        company_group: str | None = None,
        search_query: str | None = None,
    ) -> Row:
        row = self._query_one(
            "upsert_source",
            {
                "company_name": company_name,
                "company_group": company_group,
                "city": city,
                "url": url,
                "source_kind": source_kind,
                "discovery_type": discovery_type,
                "source_platform": source_platform,
                "search_query": search_query,
            },
        )
        assert row is not None
        return row

    def get_source_by_url(self, url: str) -> Row | None:
        return self._query_one("get_source_by_url", {"url": url})

    def get_sources_by_city(self, city: str) -> list[Row]:
        return self._query_all("get_sources_by_city", {"city": city})

    def get_sources_pending_fetch(
        self, snapshot_id: int, city: str | None = None, limit: int | None = None
    ) -> list[Row]:
        return self._query_all(
            "get_sources_pending_fetch",
            {"snapshot_id": snapshot_id, "city": city, "limit": limit},
        )

    def get_operations_map(self) -> dict[str, int]:
        """Возвращает словарь {operation_code: operation_id}."""
        rows = self._query_all("get_operations_map")
        return {row["code"]: row["id"] for row in rows}

    # --- raw_pages ---

    def upsert_raw_page(
        self,
        *,
        snapshot_id: int | None,
        source_id: int,
        url: str,
        http_status: int | None = None,
        is_available: bool = True,
        content_hash: str | None = None,
        raw_html: str | None = None,
        raw_text: str | None = None,
    ) -> Row:
        row = self._query_one(
            "upsert_raw_page",
            {
                "snapshot_id": snapshot_id,
                "source_id": source_id,
                "url": url,
                "http_status": http_status,
                "is_available": is_available,
                "content_hash": content_hash,
                "raw_html": raw_html,
                "raw_text": raw_text,
            },
        )
        assert row is not None
        return row

    def save_selected_html(
        self,
        *,
        raw_page_id: int,
        selected_html: str,
        selector_version: str = "v9",
        selector_meta: Mapping[str, Any] | None = None,
    ) -> Row | None:
        return self._query_one(
            "save_selected_html",
            {
                "raw_page_id": raw_page_id,
                "selected_html": selected_html,
                "selector_version": selector_version,
                "selector_meta": _wrap_jsonb(selector_meta),
            },
        )

    def get_pages_pending_select(
        self, snapshot_id: int, selector_version: str = "v9", limit: int | None = None
    ) -> list[Row]:
        return self._query_all(
            "get_pages_pending_select",
            {"snapshot_id": snapshot_id, "selector_version": selector_version, "limit": limit},
        )

    def get_pages_pending_extract(
        self,
        snapshot_id: int,
        parser_version: str = "1.0",
        llm_model: str | None = None,
        limit: int | None = None,
    ) -> list[Row]:
        return self._query_all(
            "get_pages_pending_extract",
            {
                "snapshot_id": snapshot_id,
                "parser_version": parser_version,
                "llm_model": llm_model,
                "limit": limit,
            },
        )

    def get_unavailable_pages(self, snapshot_id: int) -> list[Row]:
        return self._query_all("get_unavailable_pages", {"snapshot_id": snapshot_id})

    # --- extracted_pages ---

    def upsert_extracted_page(
        self,
        *,
        raw_page_id: int,
        source_id: int,
        snapshot_id: int | None,
        items: list[dict[str, Any]],
        page_conditions: Mapping[str, Any] | None = None,
        page_currency: str = "RUB",
        parser_version: str = "1.0",
        schema_version: str = "1.0",
        llm_model: str | None = None,
        content_hash: str | None = None,
    ) -> Row:
        row = self._query_one(
            "upsert_extracted_page",
            {
                "raw_page_id": raw_page_id,
                "source_id": source_id,
                "snapshot_id": snapshot_id,
                "parser_version": parser_version,
                "schema_version": schema_version,
                "llm_model": llm_model,
                "content_hash": content_hash,
                "page_currency": page_currency,
                "page_conditions": _wrap_jsonb(page_conditions or {}),
                "items": _wrap_jsonb(items),
            },
        )
        assert row is not None
        return row

    def iter_extracted_pages(self, snapshot_id: int, chunk_size: int = 50) -> Iterator[list[Row]]:
        """Итерирует extracted_pages порциями по id > last_id (keyset pagination)."""
        last_id = 0
        while True:
            batch = self._query_all(
                "iter_extracted_pages",
                {"snapshot_id": snapshot_id, "last_id": last_id, "limit": chunk_size},
            )
            if not batch:
                break
            yield batch
            last_id = batch[-1]["id"]

    def count_extracted_pages(self, snapshot_id: int) -> int:
        row = self._query_one("count_extracted_pages", {"snapshot_id": snapshot_id})
        return int(row["total"]) if row else 0

    def get_cached_extracted_page(
        self,
        *,
        source_id: int,
        content_hash: str,
        parser_version: str = "1.0",
        llm_model: str | None = None,
    ) -> Row | None:
        return self._query_one(
            "get_cached_extracted_page",
            {
                "source_id": source_id,
                "content_hash": content_hash,
                "parser_version": parser_version,
                "llm_model": llm_model,
            },
        )

    # --- offers ---

    def insert_offers_batch(self, offers: Iterable[Mapping[str, Any]]) -> int:
        """Массово вставляет нормализованные предложения через executemany."""
        prepared: list[dict[str, Any]] = []
        for offer in offers:
            prepared.append(
                {
                    "snapshot_id": offer.get("snapshot_id"),
                    "source_id": offer["source_id"],
                    "raw_page_id": offer.get("raw_page_id"),
                    "extracted_page_id": offer.get("extracted_page_id"),
                    "operation_id": offer.get("operation_id"),
                    "raw_operation": offer["raw_operation"],
                    "raw_price": offer.get("raw_price"),
                    "price_type": offer["price_type"],
                    "price_min": offer.get("price_min"),
                    "price_max": offer.get("price_max"),
                    "currency": offer.get("currency", "RUB"),
                    "unit": offer.get("unit", "unknown"),
                    "work_scope": offer.get("work_scope", "unknown"),
                    "conditions": _wrap_jsonb(offer["conditions"]),
                    "condition_text": offer.get("condition_text"),
                    "evidence_quote": offer.get("evidence_quote"),
                    "rule_version": offer.get("rule_version", "v1"),
                    "llm_model": offer.get("llm_model"),
                }
            )
        if not prepared:
            return 0
        with self.conn.cursor() as cur:
            cur.executemany(self._queries["insert_offer"], prepared)
        return len(prepared)

    def delete_offers_by_snapshot_and_rule(self, snapshot_id: int, rule_version: str) -> int:
        return self._execute(
            "delete_offers_by_snapshot_and_rule",
            {"snapshot_id": snapshot_id, "rule_version": rule_version},
        )

    def delete_offers_for_sources(
        self,
        snapshot_id: int,
        rule_version: str,
        source_ids: list[int],
    ) -> int:
        return self._execute(
            "delete_offers_for_sources",
            {
                "snapshot_id": snapshot_id,
                "rule_version": rule_version,
                "source_ids": source_ids,
            },
        )

    def get_normalized_extracted_page_ids(
        self, snapshot_id: int, rule_version: str
    ) -> set[int]:
        rows = self._query_all(
            "get_normalized_extracted_page_ids",
            {"snapshot_id": snapshot_id, "rule_version": rule_version},
        )
        return {int(row["extracted_page_id"]) for row in rows}

    def export_offers(self, snapshot_id: int, rule_version: str = "v1") -> list[Row]:
        return self._query_all(
            "export_offers",
            {"snapshot_id": snapshot_id, "rule_version": rule_version},
        )

    # --- scrape_errors ---

    def insert_scrape_error(
        self,
        *,
        url: str,
        stage: str,
        error_message: str,
        snapshot_id: int | None = None,
        source_id: int | None = None,
        http_status: int | None = None,
    ) -> Row:
        row = self._query_one(
            "insert_scrape_error",
            {
                "snapshot_id": snapshot_id,
                "source_id": source_id,
                "url": url,
                "stage": stage,
                "http_status": http_status,
                "error_message": error_message,
            },
        )
        assert row is not None
        return row

    def get_error_summary(self, snapshot_id: int | None = None) -> list[Row]:
        return self._query_all("get_error_summary", {"snapshot_id": snapshot_id})

    def list_recent_errors(self, snapshot_id: int | None = None, limit: int = 50) -> list[Row]:
        return self._query_all(
            "list_recent_errors",
            {"snapshot_id": snapshot_id, "limit": limit},
        )

    # --- analytics ---

    def stats_exact_by_operation(self, snapshot_id: int, rule_version: str = "v1") -> list[Row]:
        return self._query_all(
            "stats_exact_by_operation",
            {"snapshot_id": snapshot_id, "rule_version": rule_version},
        )

    def stats_from_by_operation(self, snapshot_id: int, rule_version: str = "v1") -> list[Row]:
        return self._query_all(
            "stats_from_by_operation",
            {"snapshot_id": snapshot_id, "rule_version": rule_version},
        )

    def stats_raw_vs_cleaned(self, snapshot_id: int, rule_version: str = "v1") -> list[Row]:
        return self._query_all(
            "stats_raw_vs_cleaned",
            {"snapshot_id": snapshot_id, "rule_version": rule_version},
        )

    def price_type_breakdown(self, snapshot_id: int, rule_version: str = "v1") -> list[Row]:
        return self._query_all(
            "price_type_breakdown",
            {"snapshot_id": snapshot_id, "rule_version": rule_version},
        )

    def price_type_breakdown_target_ops(
        self, snapshot_id: int, rule_version: str = "v1"
    ) -> list[Row]:
        return self._query_all(
            "price_type_breakdown_target_ops",
            {"snapshot_id": snapshot_id, "rule_version": rule_version},
        )

    def stats_by_company_median(self, snapshot_id: int, rule_version: str = "v1") -> list[Row]:
        return self._query_all(
            "stats_by_company_median",
            {"snapshot_id": snapshot_id, "rule_version": rule_version},
        )

    def conditions_completeness(self, snapshot_id: int, rule_version: str = "v1") -> list[Row]:
        return self._query_all(
            "conditions_completeness",
            {"snapshot_id": snapshot_id, "rule_version": rule_version},
        )

    def diff_snapshots(
        self,
        old_snapshot_id: int,
        new_snapshot_id: int,
        rule_version: str = "v1",
    ) -> list[Row]:
        return self._query_all(
            "diff_snapshots",
            {
                "old_snapshot_id": old_snapshot_id,
                "new_snapshot_id": new_snapshot_id,
                "rule_version": rule_version,
            },
        )
