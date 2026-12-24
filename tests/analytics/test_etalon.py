"""Юнит-тесты для генератора эталона, оценщика точности и расчёта сценария 10–15 компаний."""

import csv
import json
import tempfile
import unittest
from pathlib import Path

from analytics.etalon import (
    BLIND_FIELDNAMES,
    SOURCE_FIELDNAMES,
    _write_csv,
    apply_sources,
    build_etalon_sample,
    build_scenario_table,
    evaluate_etalon,
    evaluate_recall,
    load_offers,
    load_sources,
)
from parser.normalizer import normalize_extracted_payload

PAGE = {
    "source_url": "https://a.ru/price",
    "source_file": "a.html",
    "page_conditions": {"callout_note": "Выезд бесплатный при ремонте"},
    "items": [
        {"service_raw": "Замена термопасты", "price_raw": "от 1 300 руб."},
        {"service_raw": "Чистка ноутбука от пыли", "price_raw": "1500-2000 руб."},
        {"service_raw": "Выезд мастера", "price_raw": "бесплатно", "condition_raw": "при ремонте"},
        {"service_raw": "Замена ОЗУ за модуль", "price_raw": "500 руб."},
    ],
}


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
                "price_max": pmin if pt in ("exact", "zero_conditional") else (pmin + 500 if pt == "range" else None),
                "unit": "per_service",
                "work_scope": "work_only" if i % 2 == 0 else "unknown",
                "conditions": {"parts": "excluded" if i % 2 == 0 else "unknown", "diagnostics": "unknown", "callout": "unknown"},
                "condition_text": "деталь отдельно" if i % 2 == 0 else "",
                "evidence_quote": f"Услуга {i}",
            }
        )
    return rows


class TestEtalonAndScenario(unittest.TestCase):
    def test_sample_is_blind_and_covers_conditionals(self) -> None:
        offers = _sample_offers(100)
        blind, key, meta = build_etalon_sample(offers)

        self.assertGreaterEqual(len(blind), 40)
        self.assertTrue(meta["meets_min_20pct_conditional"])
        self.assertEqual(set(blind[0]), set(BLIND_FIELDNAMES))
        self.assertTrue(all(not r[c] for r in blind for c in r if c.startswith("true_")))
        for stratum, info in meta["strata"].items():
            if stratum != "exact":
                self.assertGreaterEqual(info["sample"] / info["pool"], 0.2)
        # порядок входных строк не влияет на выборку
        self.assertEqual(key, build_etalon_sample(offers[::-1])[1])

    def _write_run(self, tmp: Path, mutate) -> tuple[Path, Path, Path]:
        blind, key, meta = build_etalon_sample(_sample_offers(100))
        for row, pred in zip(blind, key):
            row["row_exists"] = "yes"
            for name in BLIND_FIELDNAMES:
                if name.startswith("true_"):
                    row[name] = pred[name.removeprefix("true_")]
        mutate(blind)
        paths = (tmp / "b.csv", tmp / "k.csv", tmp / "m.json")
        _write_csv(paths[0], BLIND_FIELDNAMES, blind, ";")
        _write_csv(paths[1], list(key[0]), key, ";")
        paths[2].write_text(json.dumps(meta), encoding="utf-8")
        return paths

    def test_evaluate_counts_errors(self) -> None:
        def mutate(rows):
            rows[0]["true_unit"] = "unknown"
            rows[1]["row_exists"] = "no"

        with tempfile.TemporaryDirectory() as tmp:
            report = evaluate_etalon(*self._write_run(Path(tmp), mutate))
            n = report["checked_rows"]
            self.assertEqual(report["error_count"], 2)
            self.assertEqual(report["full_row"]["numerator"], n - 2)
            self.assertEqual(report["metrics"]["unit"]["numerator"], n - 2)
            self.assertEqual(report["row_exists"]["numerator"], n - 1)

    def test_evaluate_rejects_partial_labels(self) -> None:
        for mutate in (lambda r: r.pop(), lambda r: r[0].update(true_work_scope="")):
            with tempfile.TemporaryDirectory() as tmp, self.assertRaises(ValueError):
                evaluate_etalon(*self._write_run(Path(tmp), mutate))

    def test_recall_finds_missed_rows(self) -> None:
        offers = _sample_offers(5)
        first = offers[0]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "r.csv"
            names = ["url", "operation_code", "raw_operation", "price_min", "price_max"]
            found = {n: first[n] for n in names}
            missed = dict(found, price_min=99999)
            _write_csv(path, names, [found, missed], ";")
            report = evaluate_recall(path, offers)
            self.assertEqual(report["recall"]["numerator"], 1)
            self.assertEqual(report["recall"]["denominator"], 2)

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
        self.assertEqual([(r["company_group"], r["rank"]) for r in rows], [("C1", 1), ("C2", "")])

        free = dict(offers[1], price_type="zero_conditional", price_min=0.0, price_max=0.0)
        rows, _ = build_scenario_table(offers + [free], operation_code="ram_replacement")
        self.assertEqual({r["company_group"]: r["confirmed_min_rub"] for r in rows}["C1"], 1000.0)

    def test_scenario_ignores_unrelated_or_ambiguous_paid_diagnostics(self) -> None:
        base_ram = {
            "company_name": "C3",
            "company_group": "C3",
            "url": "https://c3.ru/ram",
            "operation_code": "ram_replacement",
            "raw_operation": "Замена ОЗУ ноутбука",
            "raw_price": "1000 руб.",
            "price_type": "exact",
            "price_min": 1000.0,
            "price_max": 1000.0,
            "unit": "per_service",
            "work_scope": "work_only",
            "conditions": {"parts": "excluded", "callout": "unknown", "diagnostics": "unknown"},
            "condition_text": "",
            "evidence_quote": "",
        }
        unrelated_diag = {
            **base_ram,
            "operation_code": "",
            "raw_operation": "Диагностика после залития",
            "raw_price": "1500 руб.",
            "price_min": 1500.0,
            "price_max": 1500.0,
            "work_scope": "diagnostics_only",
        }
        other_page_diag = {
            **base_ram,
            "url": "https://c3.ru/phones",
            "operation_code": "",
            "raw_operation": "Диагностика",
            "raw_price": "700 руб.",
            "price_min": 700.0,
            "price_max": 700.0,
            "work_scope": "diagnostics_only",
        }
        rows, _ = build_scenario_table(
            [base_ram, unrelated_diag, other_page_diag],
            operation_code="ram_replacement",
        )
        self.assertEqual(rows[0]["separate_diagnostics_fee_rub"], "unknown")
        self.assertEqual(rows[0]["confirmed_min_rub"], 1000.0)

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
            rec_fields = [k for k in rec if k not in ("source_url", "source_meta")]
            jsonl_path.write_text(json.dumps(rec, ensure_ascii=False) + "\n", encoding="utf-8")
            with csv_path.open("w", encoding="utf-8-sig", newline="") as fh:
                w = csv.DictWriter(fh, fieldnames=["company_name", "url", *rec_fields])
                w.writeheader()
                w.writerow({
                    "company_name": "X",
                    "url": "https://x.ru",
                    "operation_code": "dust_cleaning",
                    "raw_operation": "Чистка",
                    "price_type": "exact",
                    "price_min": "1500",
                    "price_max": "1500",
                    "raw_price": "1500",
                    "unit": "per_service",
                    "work_scope": "work_only",
                    "conditions": json.dumps({"parts": "excluded"}),
                })

            self.assertEqual(len(load_offers(jsonl_path)), 1)
            self.assertEqual(len(load_offers(csv_path)), 1)
            self.assertEqual(load_offers(csv_path)[0]["conditions"]["parts"], "excluded")


class TestSources(unittest.TestCase):
    def test_three_channels_and_url_match(self) -> None:
        header = ",".join(SOURCE_FIELDNAMES)
        rows = [
            "A,A,https://a.ru/price/,Tavily,search,q,company_site,СПб",
            "B,B,https://b.ru,Яндекс,search,q,company_site,СПб",
            "C,C,https://2gis.ru/spb/firm/1,2ГИС,catalog,,catalog_card,СПб",
        ]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "s.csv"
            path.write_text("\n".join([header, *rows]), encoding="utf-8-sig")
            sources = load_sources(path)

        urls = ["https://a.ru/price", "https://b.ru", "https://2gis.ru/spb/firm/1", "https://zzz.ru"]
        kept, info = apply_sources([{"url": u} for u in urls], sources)
        self.assertEqual([o["channel"] for o in kept], ["tavily", "manual", "catalog"])
        self.assertEqual(info, {"unknown_urls": ["https://zzz.ru"], "local_file_rows": 0})


class TestFormats(unittest.TestCase):
    def test_rows_without_url_are_kept(self) -> None:
        kept, info = apply_sources([{"url": "pozitiv_selected.html"}], {})
        self.assertEqual(kept[0]["company_group"], "pozitiv_selected.html")
        self.assertEqual(info["local_file_rows"], 1)

    def test_jsonl_and_csv_give_the_same_etalon(self) -> None:
        records = normalize_extracted_payload(PAGE)
        with tempfile.TemporaryDirectory() as tmp:
            jsonl, table = Path(tmp) / "o.jsonl", Path(tmp) / "o.csv"
            jsonl.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in records), encoding="utf-8")
            with table.open("w", encoding="utf-8", newline="") as fh:
                writer = csv.DictWriter(fh, fieldnames=list(records[0]))
                writer.writeheader()
                for r in records:
                    writer.writerow({**r, "conditions": json.dumps(r["conditions"], ensure_ascii=False)})

            from_jsonl = build_etalon_sample(load_offers(jsonl))[1]
            self.assertEqual(from_jsonl, build_etalon_sample(load_offers(table))[1])

        self.assertEqual({r["callout"] for r in from_jsonl}, {"stated"})
        self.assertIn("callout_only", {r["work_scope"] for r in from_jsonl})

    def test_missing_column_is_an_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            table = Path(tmp) / "o.csv"
            table.write_text("url,operation_id\nhttps://a.ru,1\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                load_offers(table)

if __name__ == "__main__":
    unittest.main()