"""Юнит-тесты модуля оценки стабильности повторных прогонов LLM."""

import unittest

from parser.stability_check import analyze_runs, format_markdown_table


def _make_run(
    price: str,
    *,
    extra_item: bool = False,
    grounded: bool = True,
    elapsed: float = 20.0,
) -> dict:
    items = [
        {
            "service_raw": "Замена термопасты ноутбука (с материалом)",
            "price_raw": price,
            "unit_raw": "за услугу",
            "condition_raw": "с материалом",
            "evidence_quote": f"Замена термопасты — {price}",
            "security_flags": {
                "price_grounded": grounded,
                "injection_suspect": False,
                "reason": None if grounded else "ungrounded_price_numbers:1",
            },
        }
    ]
    if extra_item:
        items.append(
            {
                "service_raw": "Установка Windows",
                "price_raw": "от 500 руб.",
                "unit_raw": "за услугу",
                "condition_raw": "unknown",
                "evidence_quote": "Установка Windows от 500 руб.",
                "security_flags": {
                    "price_grounded": True,
                    "injection_suspect": False,
                    "reason": None,
                },
            }
        )
    return {
        "llm_model": "qwen3.5:4b-q4_K_M",
        "llm_stats": {"elapsed_sec": elapsed},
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
        "items": items,
    }


class TestStabilityCheck(unittest.TestCase):
    def test_identical_runs_have_perfect_stability(self) -> None:
        runs = [_make_run("1 500 руб.", elapsed=18.5), _make_run("1 500 руб.", elapsed=20.0), _make_run("1 500 руб.", elapsed=21.5)]
        metrics = analyze_runs(runs)

        self.assertEqual(metrics["schema_success_rate"], 1.0)
        self.assertTrue(metrics["items_count_identical"])
        self.assertEqual(metrics["service_set_jaccard_avg"], 1.0)
        self.assertEqual(metrics["price_agreement_rate"], 1.0)
        self.assertEqual(metrics["full_normalized_agreement_rate"], 1.0)
        self.assertEqual(metrics["grounding_ok_rate"], 1.0)
        self.assertEqual(metrics["diffs_count"], 0)
        self.assertEqual(metrics["timing"]["median_sec"], 20.0)

    def test_detects_price_drift_missing_item_and_ungrounded_price(self) -> None:
        runs = [
            _make_run("1 500 руб.", extra_item=True, grounded=True),
            _make_run("1 600 руб.", extra_item=False, grounded=False),
        ]
        metrics = analyze_runs(runs, failed_runs=["run_3: timeout"])

        self.assertEqual(metrics["runs_requested"], 3)
        self.assertEqual(metrics["runs_succeeded"], 2)
        self.assertAlmostEqual(metrics["schema_success_rate"], 0.6667, places=4)
        self.assertFalse(metrics["items_count_identical"])
        self.assertEqual(metrics["service_set_jaccard_avg"], 0.5)
        self.assertEqual(metrics["price_agreement_rate"], 0.0)
        self.assertEqual(metrics["grounding_ok_rate"], round(2 / 3, 4))
        self.assertEqual(metrics["diffs_count"], 2)

        md = format_markdown_table({"per_file": {"sample.html": metrics}})
        self.assertIn("sample.html", md)
        self.assertIn("67%", md)


if __name__ == "__main__":
    unittest.main()
