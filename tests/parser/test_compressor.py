"""Тесты универсального HTML-компрессора на реальных примерах из cites/."""

import unittest
from pathlib import Path

from parser.html_compressor import compress_html

CITES_DIR = Path(__file__).resolve().parents[2] / "cites"


class TestHTMLCompressor(unittest.TestCase):
    def test_pozitiv_preserves_table_and_conditions(self) -> None:
        html = (CITES_DIR / "pozitiv_selected.html").read_text(encoding="utf-8")
        res = compress_html(html)
        self.assertGreater(res.compression_ratio, 4.0)
        self.assertIn("Замена модуля оперативной памяти (без стоимости ОЗУ)", res.text)
        self.assertIn("от 330", res.text)
        self.assertIn("1500 - 3000", res.text)
        self.assertIn("Диагностика при последующей замене не тарифицируется отдельно", res.text)

    def test_run_preserves_starting_price_disclaimer(self) -> None:
        html = (CITES_DIR / "run_selected.html").read_text(encoding="utf-8")
        res = compress_html(html)
        self.assertGreater(res.compression_ratio, 2.5)
        self.assertIn("Замена аккумулятора ноутбука", res.text)
        self.assertIn("470", res.text)
        self.assertIn("Указываются стартовые расценки", res.text)

    def test_terabit_high_compression(self) -> None:
        html = (CITES_DIR / "test_selected.html").read_text(encoding="utf-8")
        res = compress_html(html)
        self.assertGreater(res.compression_ratio, 10.0)
        self.assertIn("Установка Windows", res.text)
        self.assertIn("\n---\n", res.text)

    def test_card_boundaries_preserve_object_separation(self) -> None:
        run_html = (CITES_DIR / "run_selected.html").read_text(encoding="utf-8")
        run_res = compress_html(run_html)
        self.assertGreaterEqual(run_res.text.count("\n---\n"), 9)

        article_html = (
            "<html><body>"
            "<article><h3>Замена ОЗУ</h3><p>от 500 руб.</p></article>"
            "<article><h3>Замена АКБ</h3><p>1200 руб.</p></article>"
            "</body></html>"
        )
        art_res = compress_html(article_html)
        self.assertIn("# Замена ОЗУ", art_res.text)
        self.assertIn("\n---\n", art_res.text)
        self.assertIn("# Замена АКБ", art_res.text)


if __name__ == "__main__":
    unittest.main()
