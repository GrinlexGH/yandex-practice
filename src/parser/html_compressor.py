"""Универсальный HTML-компрессор перед отправкой в локальную LLM.

Не привязан к классам или структуре конкретного сайта: удаляет техническую
разметку, атрибуты, формы, навигацию и дублирующиеся строки, сохраняя
заголовки, таблицы (в Markdown-подобном виде), списки и текстовые примечания.
"""

from __future__ import annotations

import argparse
import re
import sys
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

SKIP_TAGS = frozenset(
    {
        "script",
        "style",
        "noscript",
        "svg",
        "canvas",
        "form",
        "input",
        "select",
        "textarea",
        "button",
        "iframe",
        "footer",
        "template",
        "picture",
        "source",
        "audio",
        "video",
        "del",
        "s",
    }
)

PRICE_NAV_HINT_RE = re.compile(
    r"(?:price|prajs|service|uslug|tariff|dropdown|accordion|catalog|offer)",
    re.IGNORECASE,
)

HEADING_PREFIX = {
    "h1": "# ",
    "h2": "## ",
    "h3": "### ",
    "h4": "#### ",
    "h5": "##### ",
    "h6": "###### ",
}

BLOCK_TAGS = frozenset(
    {
        "p",
        "div",
        "section",
        "article",
        "main",
        "header",
        "aside",
        "ul",
        "ol",
        "li",
        "dl",
        "dt",
        "dd",
        "blockquote",
        "br",
        "hr",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
    }
)

VOID_TAGS = frozenset(
    {
        "area",
        "base",
        "br",
        "col",
        "embed",
        "hr",
        "img",
        "input",
        "link",
        "meta",
        "param",
        "source",
        "track",
        "wbr",
    }
)

WHITESPACE_RE = re.compile(r"[ \t\r\f\v]+")
MULTI_NEWLINE_RE = re.compile(r"\n{3,}")
# Невидимые Unicode-символы (zero-width, soft hyphen, bidi-переопределения)
INVISIBLE_UNICODE_RE = re.compile(r"[\u00ad\u200b-\u200f\u202a-\u202e\u2060-\u2069\ufeff]")
# Скрытые CSS-стили, часто используемые для скрытых prompt-инъекций
HIDDEN_STYLE_RE = re.compile(
    r"(?:display\s*:\s*none|visibility\s*:\s*hidden|opacity\s*:\s*0(?:\.0+)?(?:\s*;|\s*$)|font-size\s*:\s*0(?:px|em|rem|%)?(?:\s*;|\s*$)|color\s*:\s*transparent)",
    re.IGNORECASE,
)


# Универсальные маркеры границ карточек/секций (только для вставки разделителя '---')
CARD_CONTAINER_TAGS = frozenset({"article", "section"})
CARD_HINT_RE = re.compile(
    r"(?:^|[\s_-])(?:card-?item|service[s]?[-_]?item|price[-_]?item|offer[-_]?item|product[-_]?item|tariff[-_]?item|quest)(?:$|[\s_-])",
    re.IGNORECASE,
)
SCHEMA_CARD_RE = re.compile(r"(?:Offer|Service|Product|Question)$", re.IGNORECASE)


@dataclass(frozen=True)
class CompressedHTML:
    """Результат сжатия HTML-страницы."""

    text: str
    raw_chars: int
    compressed_chars: int
    title: str
    meta_description: str
    sanitized_hidden_blocks: int = 0

    @property
    def compression_ratio(self) -> float:
        if self.compressed_chars == 0:
            return 0.0
        return round(self.raw_chars / self.compressed_chars, 2)


def _clean_inline(text: str) -> str:
    text = INVISIBLE_UNICODE_RE.sub("", text)
    text = text.replace("\u00a0", " ")
    text = WHITESPACE_RE.sub(" ", text)
    return text.strip()


def _has_hidden_style(style_attr: str) -> bool:
    if not style_attr:
        return False
    return bool(HIDDEN_STYLE_RE.search(style_attr))


class _UniversalHTMLCompressor(HTMLParser):
    """Потоковый парсер HTML без внешних зависимостей."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.skip_stack: list[str] = []
        self.sanitized_hidden_blocks = 0
        self.in_title = False
        self.title_parts: list[str] = []
        self.meta_description = ""

        self.lines: list[str] = []
        self.current_buf: list[str] = []

        self.in_table = False
        self.in_row = False
        self.in_cell = False
        self.current_row_cells: list[str] = []
        self.current_cell_buf: list[str] = []

        self.active_heading: str | None = None
        self.in_li = False

        # Отслеживание границ карточек/секций: (tag, nesting_depth, start_line_count, has_block_child)
        self.dom_depth = 0
        self.card_stack: list[list[Any]] = []

    def _flush_buffer(self, prefix: str = "") -> None:
        text = _clean_inline(" ".join(self.current_buf))
        self.current_buf.clear()
        if text:
            self.lines.append(f"{prefix}{text}")

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.lower()
        attr_map = {k.lower(): (v or "") for k, v in attrs}

        if tag == "meta":
            name = attr_map.get("name", "").lower()
            if name == "description" and not self.meta_description:
                self.meta_description = _clean_inline(attr_map.get("content", ""))
            return

        if tag == "title":
            self.in_title = True
            return

        if self.skip_stack:
            if tag not in VOID_TAGS:
                self.skip_stack.append(tag)
            return

        # Игнорируем скрытые и служебные элементы (защита от мусора и скрытых prompt-инъекций)
        is_hidden = (
            attr_map.get("aria-hidden", "").lower() == "true"
            or "hidden" in attr_map
            or _has_hidden_style(attr_map.get("style", ""))
        )
        is_nav_skip = (
            (tag == "nav" or attr_map.get("role", "").lower() == "navigation")
            and not PRICE_NAV_HINT_RE.search(attr_map.get("class", ""))
            and not PRICE_NAV_HINT_RE.search(attr_map.get("id", ""))
        )
        if tag in SKIP_TAGS or is_nav_skip or is_hidden:
            if is_hidden:
                self.sanitized_hidden_blocks += 1
            if tag not in VOID_TAGS:
                self.skip_stack.append(tag)
            return

        if tag not in VOID_TAGS:
            self.dom_depth += 1

        if tag == "table":
            self._flush_buffer()
            self.in_table = True
            self.lines.append("")
            return

        if not self.in_table:
            if tag in BLOCK_TAGS and self.card_stack:
                self.card_stack[-1][3] = True

            is_semantic_card = (
                tag in CARD_CONTAINER_TAGS
                or bool(SCHEMA_CARD_RE.search(attr_map.get("itemtype", "")))
                or (
                    tag in ("div", "li")
                    and (
                        bool(CARD_HINT_RE.search(attr_map.get("class", "")))
                        or bool(CARD_HINT_RE.search(attr_map.get("data-name", "")))
                    )
                )
            )
            if is_semantic_card or tag == "a":
                if tag != "a":
                    self._flush_buffer()
                self.card_stack.append([tag, self.dom_depth, len(self.lines), is_semantic_card])

        if self.in_table:
            if tag == "tr":
                self.in_row = True
                self.current_row_cells = []
                return
            if tag in ("th", "td"):
                self.in_cell = True
                self.current_cell_buf = []
                return
            if tag == "br" and self.in_cell:
                self.current_cell_buf.append(" ")
                return

        if tag in HEADING_PREFIX:
            self._flush_buffer()
            self.active_heading = HEADING_PREFIX[tag]
            return

        if tag == "li":
            self._flush_buffer()
            self.in_li = True
            return

        if tag in BLOCK_TAGS:
            self._flush_buffer()

    def _close_card_if_matching(self, tag: str) -> None:
        if tag in VOID_TAGS:
            return
        if self.card_stack and self.card_stack[-1][0] == tag and self.card_stack[-1][1] == self.dom_depth:
            _, _, start_lines, is_block_card = self.card_stack.pop()
            if is_block_card:
                self._flush_buffer()
                emitted = len(self.lines) - start_lines
                # Вставляем разделитель только если внутри карточки было >= 2 строк контента
                if emitted >= 2:
                    if start_lines > 0 and self.lines[start_lines - 1] != "---":
                        self.lines.insert(start_lines, "---")
                    self.lines.append("---")
        if self.dom_depth > 0:
            self.dom_depth -= 1

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()

        if tag == "title":
            self.in_title = False
            return

        if self.skip_stack:
            if tag in self.skip_stack:
                while self.skip_stack:
                    popped = self.skip_stack.pop()
                    if popped == tag:
                        break
            return

        if tag == "table" and self.in_table:
            self.in_table = False
            self.in_row = False
            self.in_cell = False
            self.lines.append("")
        elif self.in_table:
            if tag in ("th", "td") and self.in_cell:
                cell_text = _clean_inline(" ".join(self.current_cell_buf))
                self.current_cell_buf.clear()
                self.current_row_cells.append(cell_text)
                self.in_cell = False
            elif tag == "tr" and self.in_row:
                self.in_row = False
                non_empty = [c for c in self.current_row_cells if c]
                if non_empty:
                    self.lines.append("| " + " | ".join(self.current_row_cells) + " |")
                self.current_row_cells = []
        elif tag in HEADING_PREFIX and self.active_heading is not None:
            self._flush_buffer(prefix=self.active_heading)
            self.active_heading = None
        elif tag == "li" and self.in_li:
            self._flush_buffer(prefix="- ")
            self.in_li = False
        elif tag in BLOCK_TAGS:
            self._flush_buffer()

        self._close_card_if_matching(tag)

    def handle_data(self, data: str) -> None:
        if self.in_title:
            self.title_parts.append(data)
            return

        if self.skip_stack:
            return

        if not data or not data.strip():
            return

        if self.in_cell:
            self.current_cell_buf.append(data)
        else:
            self.current_buf.append(data)


def _deduplicate_lines(lines: list[str]) -> list[str]:
    """Удаляет подряд идущие дубли, лишние разделители и повторы слайдеров."""
    result: list[str] = []
    seen_short_counts: dict[str, int] = {}

    for line in lines:
        stripped = line.strip()
        if not stripped:
            if result and result[-1] not in ("", "---"):
                result.append("")
            continue

        if stripped == "---":
            while result and result[-1] == "":
                result.pop()
            if result and result[-1] != "---":
                result.append("---")
            continue

        # Подряд идущие одинаковые строки (кроме таблиц с одинаковыми ценами)
        if result and result[-1] == stripped and not stripped.startswith("|"):
            continue

        # Повторы одинаковых слайдов/баннеров вроде "- Бесплатная диагностика"
        if stripped.startswith("- ") and len(stripped) <= 60:
            seen_short_counts[stripped] = seen_short_counts.get(stripped, 0) + 1
            if seen_short_counts[stripped] > 2:
                continue

        result.append(stripped)

    while result and result[0] in ("", "---"):
        result.pop(0)
    while result and result[-1] in ("", "---"):
        result.pop()

    return result


def compress_html(html: str) -> CompressedHTML:
    """Сжимает произвольный HTML в компактное структурированное представление."""
    parser = _UniversalHTMLCompressor()
    parser.feed(html)
    parser.close()
    parser._flush_buffer()

    title = _clean_inline(" ".join(parser.title_parts))
    meta_desc = parser.meta_description

    header_lines: list[str] = []
    if title:
        header_lines.append(f"TITLE: {title}")
    if meta_desc:
        header_lines.append(f"META_DESCRIPTION: {meta_desc}")
    if header_lines:
        header_lines.append("")

    body_lines = _deduplicate_lines(parser.lines)
    text = "\n".join(header_lines + body_lines).strip()
    text = MULTI_NEWLINE_RE.sub("\n\n", text)

    return CompressedHTML(
        text=text,
        raw_chars=len(html),
        compressed_chars=len(text),
        title=title,
        meta_description=meta_desc,
        sanitized_hidden_blocks=parser.sanitized_hidden_blocks,
    )


def main() -> None:
    cli = argparse.ArgumentParser(
        description="Сжимает HTML в читаемый текст/таблицы для проверки перед отправкой в Qwen."
    )
    cli.add_argument("html_file", type=Path, help="Входной HTML-файл в UTF-8")
    cli.add_argument(
        "-o",
        "--output",
        type=Path,
        default=None,
        help="Путь для сохранения (по умолчанию <html_file>.compressed.txt)",
    )
    args = cli.parse_args()

    html = args.html_file.read_text(encoding="utf-8")
    result = compress_html(html)
    out_path = args.output or args.html_file.with_suffix(".compressed.txt")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(result.text, encoding="utf-8")

    print(
        f"Сохранено: {out_path} "
        f"({result.raw_chars:,} -> {result.compressed_chars:,} символов, "
        f"{result.compression_ratio}x, скрытых блоков удалено: {result.sanitized_hidden_blocks})"
    )


if __name__ == "__main__":
    main()
