"""Тесты универсального HTML-компрессора на реальных примерах из cites/."""

from pathlib import Path
import unittest

from parser.html_compressor import compress_html

CITES_DIR = Path(__file__).resolve().parent.parent / "cites"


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


if __name__ == "__main__":
    unittest.main()
