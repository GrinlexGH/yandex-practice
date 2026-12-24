"""Юнит-тесты слоя SQL-запросов и контрактов репозитория БД (без требования живого PostgreSQL)."""

from __future__ import annotations

import unittest

from database.repository import load_queries


class TestDatabaseQueries(unittest.TestCase):
    def test_all_named_queries_load_without_duplicates(self) -> None:
        load_queries.cache_clear()
        queries = load_queries()
        expected = {
            "create_snapshot",
            "finish_snapshot",
            "upsert_source",
            "get_sources_pending_fetch",
            "upsert_raw_page",
            "get_pages_pending_select",
            "get_pages_pending_extract",
            "upsert_extracted_page",
            "get_cached_extracted_page",
            "insert_offer",
            "stats_exact_by_operation",
            "stats_from_by_operation",
            "stats_by_company_median",
            "stats_raw_vs_cleaned",
            "price_type_breakdown",
            "price_type_breakdown_target_ops",
            "conditions_completeness",
            "diff_snapshots",
        }
        missing = expected - set(queries)
        self.assertEqual(missing, set())
        for name, sql in queries.items():
            self.assertTrue(sql.strip(), f"Запрос {name} пустой")

    def test_pending_queries_support_sql_limit(self) -> None:
        load_queries.cache_clear()
        queries = load_queries()
        for qname in (
            "get_sources_pending_fetch",
            "get_pages_pending_select",
            "get_pages_pending_extract",
        ):
            self.assertIn("LIMIT %(limit)s", queries[qname], f"Нет LIMIT в {qname}")

    def test_analytics_separates_company_sites_and_work_scope(self) -> None:
        load_queries.cache_clear()
        queries = load_queries()
        for qname in ("stats_exact_by_operation", "stats_from_by_operation", "stats_by_company_median"):
            self.assertIn("source_kind", queries[qname])
        self.assertIn("o.work_scope", queries["stats_by_company_median"])
        self.assertIn("o.unit", queries["stats_by_company_median"])
        self.assertIn("'unavailable'", queries["diff_snapshots"])


if __name__ == "__main__":
    unittest.main()
