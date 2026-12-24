"""Тесты пакетной нормализации (порции vs целиком) и сравнения снимков (Часть 2)."""

import json
import tempfile
import unittest
from pathlib import Path

from parser.batch import compute_group_stats, run_batch_normalize
from parser.diff_snapshots import diff_snapshots, incremental_recalculate


def _make_extracted(company: str, city: str, price: str) -> dict:
    return {
        "llm_model": "qwen3.5:4b-q4_K_M",
        "source_file": f"{company}.html",
        "source_url": f"https://{company}.example.ru/price",
        "source_meta": {"company_name": company, "company_group": company, "city": city},
        "page_currency": "RUB",
        "page_conditions": {
            "pricing_note": "unknown",
            "parts_note": "unknown",
            "callout_note": "unknown",
            "diagnostics_note": "unknown",
            "disassembly_note": "unknown",
            "min_order_note": "unknown",
            "surcharges_note": "unknown",
        },
        "items": [
            {
                "service_raw": "Замена термопасты с материалом",
                "price_raw": price,
                "unit_raw": "за услугу",
                "condition_raw": "термопаста включена",
                "evidence_quote": f"Замена термопасты — {price}",
            }
        ],
    }


class TestBatchAndDiff(unittest.TestCase):
    def test_chunked_equals_full_and_shows_mean_of_medians_difference(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            ext_dir = tmp_path / "extracted"
            ext_dir.mkdir()

            # 5 компаний с перекошенным распределением: [100, 100, 100, 1000, 5000]
            # Общая медиана = 100.0
            # При chunk_size=2: батч1=[100,100]->100, батч2=[100,1000]->550, батч3=[5000]->5000
            # Среднее медиан порций = (100 + 550 + 5000) / 3 = 1883.33 != 100.0
            prices = ["100 ₽", "100 ₽", "100 ₽", "1000 ₽", "5000 ₽"]
            for i, price in enumerate(prices, start=1):
                (ext_dir / f"c{i}.extracted.json").write_text(
                    json.dumps(_make_extracted(f"c{i}", "СПб", price), ensure_ascii=False),
                    encoding="utf-8",
                )

            full_report = run_batch_normalize(ext_dir, tmp_path / "full.jsonl", chunk_size=None)
            chunk_report = run_batch_normalize(ext_dir, tmp_path / "chunk.jsonl", chunk_size=2)

            key = "СПб|thermal_paste_replacement|per_service|with_parts|exact"
            self.assertEqual(full_report["group_stats"][key]["median"], 100.0)
            self.assertEqual(chunk_report["group_stats"][key]["median"], 100.0)
            self.assertEqual(full_report["group_stats"][key]["p25"], chunk_report["group_stats"][key]["p25"])
            self.assertEqual(full_report["group_stats"][key]["p75"], chunk_report["group_stats"][key]["p75"])
            self.assertNotEqual(
                chunk_report["group_stats"][key]["median"],
                chunk_report["group_stats"][key]["naive_mean_of_chunk_medians"],
            )

    def test_snapshot_diff_and_partial_recalc(self) -> None:
        prev = [
            {
                "source_url": "https://a.ru",
                "source_meta": {"city": "СПб", "company_group": "a"},
                "raw_operation": "Замена термопасты",
                "operation_code": "thermal_paste_replacement",
                "price_type": "exact",
                "price_min": 1000.0,
                "price_max": 1000.0,
                "unit": "per_service",
                "work_scope": "with_parts",
                "conditions": {"parts": "included"},
            },
            {
                "source_url": "https://down.ru",
                "source_meta": {"city": "СПб", "company_group": "down"},
                "raw_operation": "Замена ОЗУ",
                "operation_code": "ram_replacement",
                "price_type": "exact",
                "price_min": 500.0,
                "price_max": 500.0,
                "unit": "per_service",
                "work_scope": "work_only",
                "conditions": {"parts": "excluded"},
            },
        ]
        curr = [
            {
                "source_url": "https://a.ru",
                "source_meta": {"city": "СПб", "company_group": "a"},
                "raw_operation": "Замена термопасты",
                "operation_code": "thermal_paste_replacement",
                "price_type": "exact",
                "price_min": 1200.0,  # changed
                "price_max": 1200.0,
                "unit": "per_service",
                "work_scope": "with_parts",
                "conditions": {"parts": "included"},
            },
            {
                "source_url": "https://b.ru",
                "source_meta": {"city": "СПб", "company_group": "b"},
                "raw_operation": "Установка Windows",
                "operation_code": "windows_installation",
                "price_type": "exact",
                "price_min": 2000.0,  # new
                "price_max": 2000.0,
                "unit": "per_service",
                "work_scope": "work_only",
                "conditions": {"parts": "unknown"},
            },
        ]

        diff = diff_snapshots(prev, curr, unavailable_sources={"https://down.ru"})
        self.assertEqual(diff["counts"]["new"], 1)
        self.assertEqual(diff["counts"]["changed"], 1)
        self.assertEqual(diff["counts"]["removed"], 0)
        self.assertEqual(diff["counts"]["unavailable_page"], 1)

        prev_stats = compute_group_stats(prev)
        updated, cost = incremental_recalculate(prev_stats, curr, set(diff["affected_groups"]))
        self.assertEqual(
            updated["СПб|thermal_paste_replacement|per_service|with_parts|exact"]["median"],
            1200.0,
        )
        # Группа единственной недоступной страницы помечена на пересчёт и очищена
        self.assertNotIn("СПб|ram_replacement|per_service|work_only|exact", updated)
        self.assertEqual(cost["recomputed_groups"], 3)
        self.assertIsNone(cost["full_recalc_sec"])


if __name__ == "__main__":
    unittest.main()
