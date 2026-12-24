import re
from collections import defaultdict
from dataclasses import dataclass

from .html_cleanup import JSON_TYPES
from .html_rows import content_attributes, normalize, quote
from .protection import MAX_GROUP_CHARS, has_price, protection_reason

PRICE_HEADING = re.compile(r"\b(?:цен[аы]|стоимость|тариф\w*|прайс)\b", re.IGNORECASE)
NUMERIC_PRICE = re.compile(r"^(?:(?:от|до)\s+)?\d[\d\s.,–—-]*(?:\s*(?:₽|руб\.?|р\.))?$", re.IGNORECASE)
HEADINGS = {f"h{i}" for i in range(1, 7)}
INLINE = {"span", "b", "strong", "em", "i", "u", "small", "sup", "sub", "s", "strike", "mark", "abbr", "font", "a", "img", "br", "wbr", "label", "time", "code", "ins", "del", "cite", "q", "dfn"}
TEXT_BLOCKS = {"div", "p", "li", "tr", "td", "th", "section", "article", "br", "dt", "dd"} | HEADINGS
CARD_CLASSES = {"card", "card-item", "service-card", "service-item", "price-card", "price-item", "banner", "banner-item", "product-card", "product-item", "tariff-card"}

@dataclass
class Group:
    id: str
    root: int
    members: tuple[int, ...]
    atomic: bool
    kind: str
    text: str
    protection: str = ""


def price_tables(document):
    """Не путать табличную вёрстку с прайсом. Только строки ближайшей таблицы."""
    found = set()
    for table in document.xpath('//table[not(.//table)]'):
        rows = table.xpath('.//tr')
        cells = [[normalize(c.text_content()) for c in tr if c.tag in {'td', 'th'}] for tr in rows]
        if len(cells) < 2:
            continue
        has_price_heading = any(
            len(cs) >= 2 and any(PRICE_HEADING.search(c) for c in cs[1:])
            for cs in cells[:2]
        )
        rows_with_price_values = sum(
            len(cs) >= 2 and any(has_price(c) or NUMERIC_PRICE.fullmatch(c) for c in cs[1:])
            for cs in cells
        )
        rows_with_explicit_price = sum(
            len(cs) >= 2 and any(has_price(c) for c in cs[1:])
            for cs in cells
        )
        if (has_price_heading and rows_with_price_values >= 1) or (
            rows_with_price_values >= 2 and rows_with_explicit_price >= 1
        ):
            found.add(table)
    return found


def group_text(node):
    """Возвращаем текст группы и его представление для модели с атрибутами."""
    def visit(n):
        parts = [n.text or '']
        for child in n:
            if isinstance(child.tag, str):
                if child.tag in {'td', 'th'}:
                    separator = ' | '
                elif child.tag in TEXT_BLOCKS:
                    separator = ' '
                else:
                    separator = ''
                parts.extend((separator, visit(child), separator))
            parts.append(child.tail or '')
        return ''.join(parts)
    if node.tag == 'tr':
        cells = [normalize(visit(c)) for c in node if c.tag in {'td', 'th'}]
        body = ' | '.join(cells) if cells else normalize(visit(node))
        plain_text = ' | '.join(filter(None, cells)) if cells else body
    else:
        body = normalize(visit(node))
        plain_text = body
    attributes = []
    seen = set()
    for n in node.iter():
        if not isinstance(n.tag, str):
            continue
        for k, v in content_attributes(n).items():
            val = normalize(v)
            if (k, val) in seen:
                continue
            seen.add((k, val))
            # Не повторяем подпись в title, если она уже есть в тексте.
            if k in {'title', 'alt', 'aria-label'} and val in body:
                continue
            attributes.append(f'{k}={quote(val)}')
    return plain_text, ' '.join(([quote(body)] if body else []) + attributes)


def make_groups(document, rows):
    children = defaultdict(list)
    for r in rows:
        children[r.ancestors[-1] if r.ancestors else 0].append(r.number)
    by_number = {r.number: r for r in rows}
    tables = price_tables(document)
    groups = []
    covered = set()

    def descendants(number):
        yield number
        for n in children[number]:
            yield from descendants(n)

    def add(r, members, atomic, kind, value, *, plain_text=''):
        assert members and not covered.intersection(members)
        protection = protection_reason(kind, value, (by_number[n] for n in members), plain_text=plain_text)
        groups.append(Group(f'G{len(groups)+1:04d}', r.number, tuple(members), atomic, kind, value, protection))
        covered.update(members)

    def walk(number):
        r = by_number[number]
        n = r.node
        if r.kind == 'tail':
            if r.removable:
                add(r, [number], False, 'text', r.payload)
            return
        tag = n.tag
        kind = None
        if tag == 'script' and n.get('type', '').lower().strip() in JSON_TYPES:
            kind = 'json'
        elif tag == 'tr' and not n.xpath('.//table'):
            table = next((p for p in n.iterancestors() if p.tag == 'table'), None)
            if table in tables:
                kind = 'price-row'
            elif not n.xpath('.//ul | .//ol | .//nav') and len(normalize(n.text_content())) <= MAX_GROUP_CHARS:
                kind = 'row'
        elif tag == 'a':
            kind = 'link'
        elif tag in HEADINGS or tag in {'p', 'dt', 'dd'}:
            kind = 'paragraph'
        elif tag == 'li' and not n.xpath('.//ul | .//ol | .//table'):
            kind = 'list-item'
        elif tag in {'div', 'section', 'article'} and not n.xpath('.//table | .//nav'):
            classes = set(n.get('class', '').lower().split())
            itemtype = n.get('itemtype', '').rstrip('/').rsplit('/', 1)[-1].lower()
            if classes & CARD_CLASSES or itemtype in {'product', 'service', 'offer'}:
                kind = 'card'
            elif tag == 'div' and all(c.tag in INLINE for c in n.iterdescendants() if isinstance(c.tag, str)):
                kind = 'inline-block'
            elif tag == 'div' and len(normalize(n.text_content())) <= 650 and has_price(normalize(n.text_content())):
                # Компактная карточка без известного CSS-класса: заголовок и цена.
                headings = [c for c in n.iterdescendants() if c.tag in HEADINGS]
                if len(headings) == 1 and not n.xpath('.//ul | .//ol'):
                    kind = 'card'
        elif tag in INLINE and tag != 'a' and all(c.tag in INLINE for c in n.iterdescendants() if isinstance(c.tag, str)):
            kind = 'inline'
        if kind:
            subtree = [by_number[i] for i in descendants(number)]
            members = [x.number for x in subtree if x.removable]
            # Никогда не удаляем защищённые base/canonical через поддерево.
            if members and not any(x.payload and not x.removable for x in subtree):
                plain_text, value = group_text(n)
                add(r, members, True, kind, value, plain_text=plain_text)
                return
        if r.removable:
            add(r, [number], False, 'element', r.payload, plain_text=normalize(n.text))
        for child in children[number]:
            walk(child)

    for root in children[0]:
        walk(root)
    assert covered == {r.number for r in rows if r.removable}, 'Кандидаты потерялись при группировке'
    return groups
