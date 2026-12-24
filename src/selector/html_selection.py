import re

from lxml import html

from .html_cleanup import drop_with_tail
from .html_rows import content_attributes, normalize

STRUCTURAL_TAGS = {"html", "head", "body", "td", "th", "br", "hr", "base", "tr", "table", "thead", "tbody", "tfoot"}


def apply_selection(document, rows, remove):
    """Удаляем только выбранные собственные данные, а не целое поддерево."""
    selected_nodes = {}
    affected = set()
    for row in rows:
        if not row.removable or row.number not in remove:
            continue
        node = row.node
        if row.kind == "tail":
            node.tail = None
            affected.update(node.iterancestors())
        else:
            node.text = None
            selected_nodes[node] = row.attributes
            affected.add(node)
            affected.update(node.iterancestors())

    # Идём от листьев к корню. Пустые контейнеры, возникшие при отборе,
    # удаляются; полезные дети и их родительская разметка остаются.
    for node in reversed(list(document.iter())):
        if node not in affected or node is document:
            continue
        if node in selected_nodes:
            # Не удаляем атрибуты контейнера, если у него остались дочерние
            # данные: ссылка или цена могут относиться именно к ним.
            if not any(normalize(child.tail) or isinstance(child.tag, str) for child in node):
                for key in selected_nodes[node]:
                    node.attrib.pop(key, None)
        if node.tag in STRUCTURAL_TAGS:
            continue
        if len(node) == 0 and not normalize(node.text) and not content_attributes(node):
            drop_with_tail(node)
    return document


def apply_groups(document, rows, groups, decisions):
    rejected = [g for g in groups if not g.protection and decisions.get(g.id) is False]
    # Для атомарных групп удаляем поддерево целиком, кроме структурных тегов.
    # tr/td/th остаются на месте (rowspan/colspan и порядок ячеек не ломаем).
    whole = [g for g in rejected if g.atomic and rows[g.root-1].node.tag not in STRUCTURAL_TAGS]
    whole_ids = {g.id for g in whole}
    partial = {n for g in rejected if g.id not in whole_ids for n in g.members}
    # Сначала чистим отдельно выбранные хвосты, затем удаляем поддеревья;
    # drop_with_tail сохраняет незатронутый текст после закрывающего тега.
    apply_selection(document, rows, partial)
    for g in whole:
        node = rows[g.root-1].node
        if any(p is document for p in node.iterancestors()):
            drop_with_tail(node)
    return rejected


def ensure_utf8_charset(document):
    """После отбора оставить одно актуальное объявление кодировки HTML."""
    for node in document.xpath('//meta'):
        if ('charset' in node.attrib
                or (node.get('http-equiv', '').strip().lower() == 'content-type'
                    and re.search(r'\bcharset\s*=', node.get('content', ''), re.IGNORECASE))):
            drop_with_tail(node)
    head = document.find('head')
    if head is None:
        head = html.Element('head')
        document.insert(0, head)
    meta = html.Element('meta', charset='UTF-8')
    # Объявление кодировки должно быть как можно ближе к началу файла.
    meta.tail, head.text = head.text, None
    head.insert(0, meta)
