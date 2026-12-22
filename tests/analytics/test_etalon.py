"""Юнит-тесты для генератора эталона, оценщика точности и расчёта сценария 10–15 компаний."""

import csv
import json
import tempfile
import unittest
from pathlib import Path

from analytics.etalon import (
    ETALON_FIELDNAMES,
    build_etalon_sample,
    build_scenario_table,
    evaluate_etalon_csv,
    load_offers,
)


def _sample_offers(count: int = 80) -> list[dict]:
    ops = [
        "battery_replacement",
        "thermal_paste_replacement",
        "windows_installation",
        "dust_cleaning",
        "ram_replacement",
    ]
    price_types = ["exact", "from", "range", "zero_conditional", "negotiable"]
    rows = []
    for i in range(count):
        pt = price_types[i % len(price_types)]
        pmin = None if pt == "negotiable" else (0.0 if pt == "zero_conditional" else float(500 + (i % 10) * 100))
        rows.append(
            {
                "company_name": f"Company {i % 25}",
                "company_group": f"Group {i % 25}",
                "url": f"https://site{i % 25}.spb.ru/price",
                "operation_code": ops[i % len(ops)],
                "raw_operation": f"Услуга {i}",
                "raw_price": "по договорённости" if pmin is None else f"{int(pmin)} руб.",
                "price_type": pt,
                "price_min": pmin,
                "price_max": pmin if pt == "exact" else None,
                "unit": "per_service",
                "work_scope": "work_only" if i % 2 == 0 else "unknown",
                "conditions": {"parts": "excluded" if i % 2 == 0 else "unknown", "diagnostics": "unknown", "callout": "unknown"},
                "condition_text": "деталь отдельно" if i % 2 == 0 else "",
                "evidence_quote": f"Услуга {i}",
            }
        )
    return rows


class TestEtalonAndScenario(unittest.TestCase):
    def test_sample_meets_30_rows_and_20pct_conditional_requirement(self) -> None:
        offers = _sample_offers(100)
        sample_rows, meta = build_etalon_sample(offers, min_rows=35, min_conditional_share=0.22)

        self.assertGreaterEqual(len(sample_rows), 35)
        self.assertTrue(meta["meets_min_30_rows"])
        self.assertTrue(meta["meets_min_20pct_conditional"])
        self.assertGreaterEqual(meta["conditional_coverage_pct"], 20.0)
        self.assertEqual(set(sample_rows[0].keys()), set(ETALON_FIELDNAMES))

    def test_evaluate_counts_accuracy_and_errors(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "checked.csv"
            with p.open("w", encoding="utf-8-sig", newline="") as fh:
                w = csv.DictWriter(fh, fieldnames=ETALON_FIELDNAMES)
                w.writeheader()
                w.writerow(
                    {
                        "sample_id": 1,
                        "company_name": "A",
                        "company_group": "A",
                        "url": "https://a.ru",
                        "raw_operation": "Замена ОЗУ",
                        "raw_price": "от 500",
                        "pred_operation_code": "ram_replacement",
                        "pred_price_type": "from",
                        "pred_price_min": "500",
                        "pred_work_scope": "work_only",
                        "pred_parts_condition": "excluded",
                        "true_operation_code": "ram_replacement",
                        "true_price_type": "from",
                        "true_price_min": "500",
                        "true_work_scope": "work_only",
                        "true_parts_condition": "excluded",
                    }
                )
                w.writerow(
                    {
                        "sample_id": 2,
                        "company_name": "B",
                        "company_group": "B",
                        "url": "https://b.ru",
                        "raw_operation": "Замена АКБ",
                        "raw_price": "900",
                        "pred_operation_code": "battery_replacement",
                        "pred_price_type": "exact",
                        "pred_price_min": "900",
                        "pred_work_scope": "unknown",
                        "pred_parts_condition": "unknown",
                        "true_operation_code": "battery_replacement",
                        "true_price_type": "from",
                        "true_price_min": "900",
                        "true_work_scope": "work_only",
                        "true_parts_condition": "excluded",
                        "error_comment": "стартовая цена в подвале",
                    }
                )

            report = evaluate_etalon_csv(p)
            self.assertEqual(report["checked_rows"], 2)
            self.assertEqual(report["metrics"]["operation_code"]["accuracy_pct"], 100.0)
            self.assertEqual(report["metrics"]["price_type"]["accuracy_pct"], 50.0)
            self.assertEqual(report["error_count"], 1)
            self.assertEqual(report["conditional_price_type_accuracy"]["numerator"], 1)
            self.assertEqual(report["conditional_price_type_accuracy"]["denominator"], 2)

    def test_scenario_rules_known_scope_and_separate_diagnostics(self) -> None:
        offers = [
            # Компания 1: известный состав (work_only) + подтверждённая платная диагностика 500 -> 1000 + 500 = 1500
            {
                "company_name": "C1",
                "company_group": "C1",
                "url": "https://c1.ru",
                "operation_code": "ram_replacement",
                "raw_operation": "Замена ОЗУ",
                "raw_price": "1000 руб.",
                "price_type": "exact",
                "price_min": 1000.0,
                "price_max": 1000.0,
                "unit": "per_service",
                "work_scope": "work_only",
                "conditions": {"parts": "excluded", "callout": "unknown", "diagnostics": "paid"},
                "condition_text": "",
                "evidence_quote": "",
            },
            {
                "company_name": "C1",
                "company_group": "C1",
                "url": "https://c1.ru",
                "operation_code": "",
                "raw_operation": "Диагностика ноутбука",
                "raw_price": "500 руб.",
                "price_type": "exact",
                "price_min": 500.0,
                "price_max": 500.0,
                "unit": "per_service",
                "work_scope": "diagnostics_only",
                "conditions": {},
                "condition_text": "",
                "evidence_quote": "",
            },
            # Компания 2: неизвестный состав (work_scope=unknown) -> confirmed_min_rub MUST be "unknown"
            {
                "company_name": "C2",
                "company_group": "C2",
                "url": "https://c2.ru",
                "operation_code": "ram_replacement",
                "raw_operation": "Замена ОЗУ",
                "raw_price": "800 руб.",
                "price_type": "exact",
                "price_min": 800.0,
                "price_max": 800.0,
                "unit": "per_service",
                "work_scope": "unknown",
                "conditions": {"parts": "unknown", "callout": "unknown", "diagnostics": "unknown"},
                "condition_text": "",
                "evidence_quote": "",
            },
        ]
        rows, summary = build_scenario_table(offers, operation_code="ram_replacement", limit_companies=15)
        self.assertEqual(summary["companies_checked"], 2)
        self.assertEqual(summary["confirmed_count"], 1)
        self.assertEqual(summary["unknown_count"], 1)

        by_comp = {r["company_group"]: r for r in rows}
        self.assertEqual(by_comp["C1"]["confirmed_min_rub"], 1500.0)
        self.assertEqual(by_comp["C2"]["confirmed_min_rub"], "unknown")

    def test_load_offers_supports_both_jsonl_and_csv(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            jsonl_path = Path(tmp) / "o.jsonl"
            csv_path = Path(tmp) / "o.csv"
            rec = {
                "source_url": "https://x.ru",
                "source_meta": {"company_name": "X", "company_group": "X"},
                "operation_code": "dust_cleaning",
                "raw_operation": "Чистка",
                "raw_price": "1500",
                "price_type": "exact",
                "price_min": 1500.0,
                "price_max": 1500.0,
                "unit": "per_service",
                "work_scope": "work_only",
                "conditions": {"parts": "excluded"},
            }
            jsonl_path.write_text(json.dumps(rec, ensure_ascii=False) + "\n", encoding="utf-8")
            with csv_path.open("w", encoding="utf-8-sig", newline="") as fh:
                w = csv.DictWriter(fh, fieldnames=["company_name", "url", "operation_code", "raw_operation", "price_type", "price_min", "work_scope", "conditions"])
                w.writeheader()
                w.writerow({
                    "company_name": "X",
                    "url": "https://x.ru",
                    "operation_code": "dust_cleaning",
                    "raw_operation": "Чистка",
                    "price_type": "exact",
                    "price_min": "1500",
                    "work_scope": "work_only",
                    "conditions": json.dumps({"parts": "excluded"}),
                })

            self.assertEqual(len(load_offers(jsonl_path)), 1)
            self.assertEqual(len(load_offers(csv_path)), 1)
            self.assertEqual(load_offers(csv_path)[0]["conditions"]["parts"], "excluded")


if __name__ == "__main__":
    unittest.main()
