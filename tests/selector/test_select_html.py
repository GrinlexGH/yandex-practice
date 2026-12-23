"""Проверки отбора HTML с подставными ответами Ollama."""

import io
import json
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from lxml import html


# Как и pipeline, добавляем каталог для локальных импортов selector.
SELECTOR_DIR = Path(__file__).resolve().parents[2] / "src" / "selector"
with patch.object(sys, "path", [str(SELECTOR_DIR), *sys.path]):
    import selector_9_1 as selector
    from prompts import INSTRUCTION


def model_response(keep: bool) -> dict:
    winner, other = ("1", "0") if keep else ("0", "1")
    return {
        "logprobs": [{
            "token": winner,
            "logprob": -0.02,
            "top_logprobs": [{"token": other, "logprob": -4.0}],
        }],
    }


class TestSelectHtml(unittest.TestCase):
    def select(self, source: str, *responses: dict, **settings):
        with patch("classification.ask", side_effect=responses) as ask:
            with redirect_stdout(io.StringIO()):
                selected = selector.select_html(source, **settings)
        prompts = [call.args[0] for call in ask.call_args_list]
        return html.document_fromstring(selected), prompts

    def test_sends_system_instruction_separately_from_page_text(self):
        service = "Замена аккумулятора ноутбука"
        response = json.dumps(model_response(keep=True))
        with patch("ollama_client.urlopen", return_value=io.StringIO(response)) as urlopen:
            with redirect_stdout(io.StringIO()):
                selector.select_html(f"<p>{service}</p>")

        urlopen.assert_called_once()
        body = json.loads(urlopen.call_args.args[0].data)
        self.assertEqual(body["system"], INSTRUCTION)
        self.assertNotIn(service, body["system"])
        self.assertIn(service, body["prompt"])
        self.assertIn("Оцени группу [A]", body["prompt"])
        self.assertNotIn(INSTRUCTION, body["prompt"])

    def test_removes_technical_content_before_building_prompts(self):
        source = """<html><body>
            <!-- COMMENT_MARKER -->
            <script>JS_MARKER</script>
            <style>STYLE_MARKER</style>
            <p>Замена аккумулятора ноутбука</p>
        </body></html>"""

        selected, prompts = self.select(source, model_response(keep=True))

        self.assertEqual(len(prompts), 1)
        self.assertIn("Замена аккумулятора ноутбука", prompts[0])
        for marker in ("COMMENT_MARKER", "JS_MARKER", "STYLE_MARKER"):
            with self.subTest(marker=marker):
                self.assertNotIn(marker, prompts[0])
        self.assertFalse(selected.xpath("//comment() | //script | //style"))
        self.assertEqual(selected.xpath("//p/text()"), ["Замена аккумулятора ноутбука"])

    def test_applies_model_decisions_to_unprotected_groups(self):
        source = """<p>Замена аккумулятора ноутбука</p>
                    <p>Наш адрес: улица Лесная, дом 2</p>"""

        selected, prompts = self.select(source, model_response(True), model_response(False))

        self.assertIn("Замена аккумулятора ноутбука", prompts[0])
        self.assertIn("Наш адрес", prompts[1])
        self.assertEqual(selected.xpath("//p/text()"), ["Замена аккумулятора ноутбука"])

    def test_preserves_price_by_default_when_model_votes_to_remove(self):
        price = "Замена аккумулятора ноутбука — 1500 руб."
        source = f"<p>{price}</p>"

        selected, _ = self.select(source, model_response(keep=False))
        unprotected, _ = self.select(source, model_response(keep=False), no_protection=True)

        self.assertEqual(selected.xpath("//p/text()"), [price])
        self.assertEqual(unprotected.xpath("//p/text()"), [])

    def test_preserves_service_title_but_not_mentions_when_model_votes_to_remove(self):
        service = "Замена аккумулятора ноутбука"
        source = f"""<h2><a href="/battery">{service}</a></h2>
                     <p>Читайте нашу статью про замену аккумулятора ноутбука.</p>
                     <p>{service} описана в нашей статье.</p>
                     <p>Наш адрес: улица Лесная, дом 2</p>"""

        response = model_response(keep=False)
        selected, prompts = self.select(source, *([response] * 4))

        self.assertEqual(len(prompts), 4)
        self.assertEqual(selected.xpath("//h2/a/text()"), [service])
        self.assertEqual(selected.xpath("//p"), [])

    def test_protects_standalone_titles_for_all_target_operations(self):
        services = (
            "Замена АКБ",
            "Замена термопасты на ноутбуке",
            "Переустановка Windows 11",
            "Чистка ноутбука от пыли",
            "Увеличение оперативной памяти ноутбука",
        )
        source = "<table>" + "".join(f"<tr><td>{service}</td><td></td></tr>" for service in services) + "</table>"

        response = model_response(keep=False)
        selected, _ = self.select(source, *([response] * len(services)))

        self.assertEqual(selected.xpath("//tr/td[1]/text()"), list(services))

    def test_reapply_accepts_older_report_for_newly_protected_service(self):
        service = "Замена аккумулятора ноутбука"
        document, rows, groups, _, _ = selector._prepare_html(f"<h2>{service}</h2>", False)
        previous_groups = json.loads(json.dumps([vars(group) for group in groups]))
        previous_groups[0]["protection"] = ""
        report = {
            "version": "9.0",
            "status": "complete",
            "source_sha256": "fixture-hash",
            "groups": previous_groups,
            "probabilities": {groups[0].id: {"p_keep": 0.1}},
            "requests": [],
        }

        selector.validate_replay(report, "fixture-hash", groups)
        selected, _, decisions, _ = selector._select_document(document, rows, groups, report, 0.5)

        self.assertTrue(decisions[groups[0].id])
        self.assertEqual(html.document_fromstring(selected).xpath("//h2/text()"), [service])
        previous_groups[0]["text"] = "Наш адрес"
        with self.assertRaisesRegex(ValueError, "Группы исходного HTML"):
            selector.validate_replay(report, "fixture-hash", groups)

    def test_preserves_group_when_either_logprob_is_missing(self):
        text = "Замена аккумулятора ноутбука"
        responses = {
            "missing_all": {},
            "missing_keep": {"logprobs": [{"token": "0", "logprob": -0.02}]},
            "missing_remove": {"logprobs": [{"token": "1", "logprob": -0.02}]},
        }

        for case, response in responses.items():
            with self.subTest(case=case):
                selected, _ = self.select(f"<p>{text}</p>", response)
                self.assertEqual(selected.xpath("//p/text()"), [text])

    def test_removal_preserves_table_structure(self):
        source = '<table><tr><td colspan="2">Наш адрес</td></tr></table>'

        selected, _ = self.select(source, model_response(keep=False))

        cells = selected.xpath("//table/tr/td")
        self.assertEqual(len(cells), 1)
        self.assertEqual(cells[0].get("colspan"), "2")
        self.assertEqual(cells[0].text_content(), "")


if __name__ == "__main__":
    unittest.main()
