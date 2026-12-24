"""Тесты нормализатора и соответствия CHECK-ограничениям таблицы offers (ветка database)."""

import unittest

from parser.normalizer import normalize_extracted_payload
from parser.schemas import (
    CONDITION_KEYS,
    OPERATION_CODES,
    PRICE_TYPES,
    UNITS,
    WORK_SCOPES,
    validate_offer_record,
)


class TestNormalizer(unittest.TestCase):
    def test_all_six_price_types_and_operations(self) -> None:
        payload = {
            "llm_model": "qwen3.5:4b-q4_K_M",
            "source_file": "sample.html",
            "page_currency": "RUB",
            "page_conditions": {
                "pricing_note": "unknown",
                "parts_note": "unknown",
                "callout_note": "Выезд бесплатно",
                "diagnostics_note": "Диагностика бесплатно при последующем ремонте",
                "disassembly_note": "unknown",
                "min_order_note": "unknown",
                "surcharges_note": "unknown",
            },
            "items": [
                {
                    "service_raw": "Замена термопасты с материалом",
                    "price_raw": "1 500 ₽",
                    "unit_raw": "за услугу",
                    "condition_raw": "термопаста включена",
                    "evidence_quote": "Замена термопасты с материалом — 1 500 ₽",
                },
                {
                    "service_raw": "Смена АКБ ноутбука",
                    "price_raw": "от 900 ₽",
                    "unit_raw": "unknown",
                    "condition_raw": "аккумулятор отдельно",
                    "evidence_quote": "Смена АКБ — от 900 ₽, аккумулятор отдельно",
                },
                {
                    "service_raw": "Чистка ноутбука от пыли",
                    "price_raw": "1200 - 2500 руб.",
                    "unit_raw": "за услугу",
                    "condition_raw": "unknown",
                    "evidence_quote": "Чистка ноутбука от пыли 1200 - 2500 руб.",
                },
                {
                    "service_raw": "Диагностика ноутбука",
                    "price_raw": "Бесплатно",
                    "unit_raw": "unknown",
                    "condition_raw": "unknown",
                    "evidence_quote": "Диагностика ноутбука — Бесплатно",
                },
                {
                    "service_raw": "Установка Windows 11",
                    "price_raw": "по договорённости",
                    "unit_raw": "unknown",
                    "condition_raw": "unknown",
                    "evidence_quote": "Установка Windows 11 — по договорённости",
                },
                {
                    "service_raw": "Замена ОЗУ ноутбука",
                    "price_raw": None,
                    "unit_raw": "за модуль",
                    "condition_raw": "без стоимости ОЗУ",
                    "evidence_quote": "Замена ОЗУ ноутбука",
                },
            ],
        }

        offers = normalize_extracted_payload(payload)
        self.assertEqual(len(offers), 6)

        by_raw = {o["raw_operation"]: o for o in offers}

        # 1. exact + with_parts
        o1 = by_raw["Замена термопасты с материалом"]
        self.assertEqual(o1["operation_code"], "thermal_paste_replacement")
        self.assertEqual(o1["price_type"], "exact")
        self.assertEqual(o1["price_min"], 1500.0)
        self.assertEqual(o1["price_max"], 1500.0)
        self.assertEqual(o1["work_scope"], "with_parts")
        self.assertEqual(o1["unit"], "per_service")
        self.assertTrue(o1["is_comparable"])

        # 2. from + work_only
        o2 = by_raw["Смена АКБ ноутбука"]
        self.assertEqual(o2["operation_code"], "battery_replacement")
        self.assertEqual(o2["price_type"], "from")
        self.assertEqual(o2["price_min"], 900.0)
        self.assertIsNone(o2["price_max"])
        self.assertEqual(o2["work_scope"], "work_only")
        self.assertEqual(o2["conditions"]["parts"], "excluded")
        self.assertFalse(o2["is_comparable"])

        # 3. range
        o3 = by_raw["Чистка ноутбука от пыли"]
        self.assertEqual(o3["operation_code"], "dust_cleaning")
        self.assertEqual(o3["price_type"], "range")
        self.assertEqual(o3["price_min"], 1200.0)
        self.assertEqual(o3["price_max"], 2500.0)

        # 4. zero_conditional from page_conditions.diagnostics_note
        o4 = by_raw["Диагностика ноутбука"]
        self.assertEqual(o4["price_type"], "zero_conditional")
        self.assertEqual(o4["price_min"], 0.0)
        self.assertEqual(o4["price_max"], 0.0)
        self.assertEqual(o4["work_scope"], "diagnostics_only")
        self.assertNotEqual(o4["conditions"]["zero_condition"], "unknown")

        # 5. negotiable
        o5 = by_raw["Установка Windows 11"]
        self.assertEqual(o5["operation_code"], "windows_installation")
        self.assertEqual(o5["price_type"], "negotiable")
        self.assertIsNone(o5["price_min"])

        # 6. missing
        o6 = by_raw["Замена ОЗУ ноутбука"]
        self.assertEqual(o6["operation_code"], "ram_replacement")
        self.assertEqual(o6["price_type"], "missing")
        self.assertEqual(o6["unit"], "per_item")
        self.assertEqual(o6["work_scope"], "work_only")

        # Проверка всех ограничений БД
        for offer in offers:
            validate_offer_record(offer)
            self.assertIn(offer["price_type"], PRICE_TYPES)
            self.assertIn(offer["unit"], UNITS)
            self.assertIn(offer["work_scope"], WORK_SCOPES)
            self.assertEqual(set(offer["conditions"].keys()), set(CONDITION_KEYS))
            if offer["operation_code"] is not None:
                self.assertIn(offer["operation_code"], OPERATION_CODES)

    def test_hidden_starting_price_trap_from_page_note(self) -> None:
        """Кейс run_selected.html: '470 ₽' при оговорке 'Указываются стартовые расценки' -> from."""
        payload = {
            "llm_model": "qwen3.5:4b-q4_K_M",
            "page_currency": "RUB",
            "page_conditions": {
                "pricing_note": "Указываются стартовые расценки. Итоговая стоимость рассчитывается индивидуально.",
                "parts_note": "Стоимость запчастей рассчитывается отдельно",
                "callout_note": "unknown",
                "diagnostics_note": "unknown",
                "disassembly_note": "unknown",
                "min_order_note": "unknown",
                "surcharges_note": "unknown",
            },
            "items": [
                {
                    "service_raw": "Замена аккумулятора ноутбука | Старая Деревня",
                    "price_raw": "470 ₽",
                    "unit_raw": "unknown",
                    "condition_raw": "unknown",
                    "evidence_quote": "Замена аккумулятора ноутбука — 470 ₽",
                }
            ],
        }
        offers = normalize_extracted_payload(payload)
        self.assertEqual(offers[0]["operation_code"], "battery_replacement")
        self.assertEqual(offers[0]["price_type"], "from")
        self.assertEqual(offers[0]["price_min"], 470.0)
        self.assertIsNone(offers[0]["price_max"])
        self.assertEqual(offers[0]["work_scope"], "work_only")

    def test_legacy_pozitiv_json_compatibility(self) -> None:
        """Совместимость со старым форматом массива из parser_0_4.py."""
        raw = [
            {
                "service": "Выезд на дом в Санкт-Петербурге",
                "price_raw": "Бесплатно",
                "unit_raw": "unknown",
                "condition_raw": "unknown",
            },
            {
                "service": "Диагностика ноутбука",
                "price_raw": "Бесплатно",
                "unit_raw": "unknown",
                "condition_raw": "unknown",
            },
            {
                "service": "Замена модуля оперативной памяти (без стоимости ОЗУ)",
                "price_raw": "от 330",
                "unit_raw": "unknown",
                "condition_raw": "unknown",
            },
            {"service": "DDR4 8 Гб", "price_raw": "1500 - 3000", "unit_raw": "unknown", "condition_raw": "unknown"},
            {"service": "DDR4 16 Гб", "price_raw": "3500 - 5500", "unit_raw": "unknown", "condition_raw": "unknown"},
            {"service": "DDR4 32 Гб", "price_raw": "7000 - 11000", "unit_raw": "unknown", "condition_raw": "unknown"},
            {"service": "DDR5 8 Гб", "price_raw": "9000 - 15000", "unit_raw": "unknown", "condition_raw": "unknown"},
        ]
        offers = normalize_extracted_payload(raw)
        self.assertEqual(len(offers), 7)
        ram_rows = [o for o in offers if o["operation_code"] == "ram_replacement"]
        self.assertEqual(len(ram_rows), 1)
        self.assertEqual(ram_rows[0]["price_type"], "from")
        self.assertEqual(ram_rows[0]["price_min"], 330.0)
        # Чистые планки DDR4/DDR5 не должны попадать в ram_replacement
        part_rows = [o for o in offers if o["incomparable_reason"] == "part_only_not_service"]
        self.assertEqual(len(part_rows), 4)

    def test_duration_non_laptop_and_dedup_fixes(self) -> None:
        payload = {
            "llm_model": "qwen3.5:4b-q4_K_M",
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
                    "service_raw": "Срочная диагностика ноутбука",
                    "price_raw": "30 мин",
                    "unit_raw": "unknown",
                    "condition_raw": "unknown",
                    "evidence_quote": "Срочная диагностика 30 мин",
                },
                {
                    "service_raw": "Чистка моноблока от пыли",
                    "price_raw": "1500 ₽",
                    "unit_raw": "за услугу",
                    "condition_raw": "unknown",
                    "evidence_quote": "Чистка моноблока от пыли 1500 ₽",
                },
                {
                    "service_raw": "Установка Windows",
                    "price_raw": None,
                    "unit_raw": "unknown",
                    "condition_raw": "unknown",
                    "evidence_quote": "Установка Windows",
                },
                {
                    "service_raw": "Установка Windows",
                    "price_raw": "от 350 руб.",
                    "unit_raw": "за услугу",
                    "condition_raw": "unknown",
                    "evidence_quote": "Установка Windows от 350 руб.",
                },
                {
                    "service_raw": "Установка Windows",
                    "price_raw": "от 350 руб.",
                    "unit_raw": "за услугу",
                    "condition_raw": "unknown",
                    "evidence_quote": "Установка Windows от 350 руб.",
                },
            ],
        }
        offers = normalize_extracted_payload(payload)
        self.assertEqual(len(offers), 3)

        by_raw = {o["raw_operation"]: o for o in offers}
        # "30 мин" не превращается в 30 руб.
        self.assertEqual(by_raw["Срочная диагностика ноутбука"]["price_type"], "missing")
        self.assertIsNone(by_raw["Срочная диагностика ноутбука"]["price_min"])
        # Моноблок не попадает в dust_cleaning ноутбука
        self.assertIsNone(by_raw["Чистка моноблока от пыли"]["operation_code"])
        self.assertEqual(by_raw["Чистка моноблока от пыли"]["incomparable_reason"], "non_laptop_device")
        # Дубли Установка Windows схлопнулись в одну запись с ценой
        self.assertEqual(by_raw["Установка Windows"]["price_type"], "from")
        self.assertEqual(by_raw["Установка Windows"]["price_min"], 350.0)

    def test_v2_rules_fix_bios_composites_desktop_and_condition_filters(self) -> None:
        from pathlib import Path

        v2_path = Path(__file__).resolve().parents[2] / "src" / "parser" / "rules" / "v2.json"
        payload = {
            "llm_model": "qwen3.5:4b-q4_K_M",
            "source_url": "https://example-spb.ru/prices",
            "page_currency": "RUB",
            "page_conditions": {
                "pricing_note": "Цены указаны без учета стоимости запчастей.",
                "parts_note": "unknown",
                "callout_note": "Бесплатно с городских и мобильных",
                "diagnostics_note": "Диагностика бесплатно при ремонте, при отказе 1000 руб.",
                "disassembly_note": "unknown",
                "min_order_note": "Ремонт от 150 руб.",
                "surcharges_note": "Скидка 10% при онлайн-заказе",
            },
            "items": [
                {"service_raw": "Замена батарейки BIOS", "price_raw": "от 890 ₽", "unit_raw": "за услугу"},
                {"service_raw": "Чистка системы охлаждения и замена термопасты", "price_raw": "1500 ₽"},
                {"service_raw": "Внутренняя чистка + замена термопасты", "price_raw": "от 2490 ₽"},
                {"service_raw": "Апгрейд SSD и оперативной памяти", "price_raw": "от 1200 ₽"},
                {"service_raw": "Чистка компьютера от пыли", "price_raw": "от 850 ₽"},
                {"service_raw": "Чистка ноутбука от пыли", "price_raw": "от 200 ₽"},
                {
                    "service_raw": "Установка/переустановка операционной системы семейства Windows",
                    "price_raw": "1000 руб.",
                },
            ],
        }
        offers = normalize_extracted_payload(payload, rules_path=v2_path)
        by_raw = {o["raw_operation"]: o for o in offers}

        self.assertIsNone(by_raw["Замена батарейки BIOS"]["operation_code"])
        self.assertIsNone(by_raw["Чистка системы охлаждения и замена термопасты"]["operation_code"])
        self.assertIsNone(by_raw["Внутренняя чистка + замена термопасты"]["operation_code"])
        self.assertIsNone(by_raw["Апгрейд SSD и оперативной памяти"]["operation_code"])
        # Раздел ПК отделён, потому что на этой же странице есть ноутбучная чистка
        self.assertIsNone(by_raw["Чистка компьютера от пыли"]["operation_code"])
        self.assertEqual(by_raw["Чистка ноутбука от пыли"]["operation_code"], "dust_cleaning")
        # Широкое окно для Windows
        self.assertEqual(
            by_raw["Установка/переустановка операционной системы семейства Windows"]["operation_code"],
            "windows_installation",
        )
        # Программная услуга не наследует аппаратные запчасти, а чистка наследует work_only
        self.assertEqual(by_raw["Чистка ноутбука от пыли"]["work_scope"], "work_only")
        self.assertEqual(
            by_raw["Установка/переустановка операционной системы семейства Windows"]["work_scope"],
            "unknown",
        )
        # Фильтры мусорных заметок отрезали скидку/телефон/баннер и пробросили zero_condition
        clean_conds = by_raw["Чистка ноутбука от пыли"]["conditions"]
        self.assertEqual(clean_conds["callout"], "unknown")
        self.assertEqual(clean_conds["min_order"], "unknown")
        self.assertEqual(clean_conds["surcharges"], "unknown")
        self.assertNotEqual(clean_conds["zero_condition"], "unknown")

    def test_pr3_review_bounds_conditional_zero_and_tariff_dedup(self) -> None:
        payload = {
            "llm_model": "qwen3.5:4b-q4_K_M",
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
                # Верхняя граница цены "до 1500 ₽" не должна становиться exact
                {
                    "service_raw": "Замена термопасты ноутбука",
                    "price_raw": "до 1 500 ₽",
                    "unit_raw": "за услугу",
                    "condition_raw": "unknown",
                },
                # Условный ноль прямо внутри price_raw
                {
                    "service_raw": "Диагностика ноутбука",
                    "price_raw": "0 ₽ при ремонте",
                    "unit_raw": "за услугу",
                    "condition_raw": "unknown",
                },
                # Два тарифа с одной суммой, но разным составом — не должны схлопываться в один
                {
                    "service_raw": "Замена ОЗУ ноутбука",
                    "price_raw": "1 000 ₽",
                    "unit_raw": "за услугу",
                    "condition_raw": "без стоимости детали",
                },
                {
                    "service_raw": "Замена ОЗУ ноутбука",
                    "price_raw": "1 000 ₽",
                    "unit_raw": "за штуку",
                    "condition_raw": "с деталью",
                },
            ],
        }
        offers = normalize_extracted_payload(payload)
        self.assertEqual(len(offers), 4)

        by_service = [o for o in offers if o["raw_operation"] == "Замена термопасты ноутбука"]
        self.assertEqual(by_service[0]["price_type"], "range")
        self.assertEqual(by_service[0]["price_min"], 0.0)
        self.assertEqual(by_service[0]["price_max"], 1500.0)

        diag = next(o for o in offers if o["raw_operation"] == "Диагностика ноутбука")
        self.assertEqual(diag["price_type"], "zero_conditional")
        self.assertEqual(diag["price_min"], 0.0)
        self.assertIn("при ремонте", diag["conditions"]["zero_condition"].lower())

        ram_offers = [o for o in offers if o["raw_operation"] == "Замена ОЗУ ноутбука"]
        self.assertEqual(len(ram_offers), 2)
        self.assertEqual({o["work_scope"] for o in ram_offers}, {"work_only", "with_parts"})


if __name__ == "__main__":
    unittest.main()
