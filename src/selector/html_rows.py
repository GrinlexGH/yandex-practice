import json
from dataclasses import dataclass

CONTENT_ATTRIBUTES = {"href", "alt", "title", "aria-label", "data-price", "data-cost", "data-currency"}
PRICE_PROPERTIES = {"price", "lowprice", "highprice", "pricecurrency"}

@dataclass
class Row:
    number: int
    node: object
    kind: str
    ancestors: tuple[int, ...]
    label: str
    payload: str
    removable: bool
    attributes: tuple[str, ...] = ()


def normalize(text):
    return " ".join((text or "").split())


_TEXT_ENCODER = json.JSONEncoder(ensure_ascii=False)


def quote(text):
    return _TEXT_ENCODER.encode(normalize(text))


def content_attributes(node):
    """Показать модели атрибуты, которые могут содержать полезные данные."""
    result = {}
    for key, value in node.attrib.items():
        is_content_attribute = (
            key in CONTENT_ATTRIBUTES
            or key.startswith("data-price-")
            or (key == "content" and node.tag == "meta")
        )
        if is_content_attribute and normalize(value):
            result[key] = value
    properties = node.get("itemprop", "").lower().split()
    if PRICE_PROPERTIES.intersection(properties):
        for key in ("content", "value"):
            value = node.get(key)
            if normalize(value):
                result[key] = value
    return result


def prepare_rows(document):
    """Нумеруем элементы и отдельно — текст после дочерних элементов."""
    rows = []

    def add(node, kind, ancestors, label, payload, removable, attributes=()):
        row = Row(len(rows) + 1, node, kind, ancestors, label, payload, removable, attributes)
        rows.append(row)
        return row.number

    def visit(node, ancestors):
        attrs = content_attributes(node)
        # base и canonical нужны для разрешения относительных ссылок.
        is_canonical_link = (
            node.tag == "link" and "canonical" in node.get("rel", "").lower().split()
        )
        protected = node.tag == "base" or is_canonical_link
        text = normalize(node.text)
        parts = [_TEXT_ENCODER.encode(text)] if text else []
        parts.extend(f"{key}={quote(value)}" for key, value in attrs.items())
        # Имена метаданных и itemprop помогают понять смысл content/value.
        label = node.tag
        for key in ("itemprop", "name", "property", "rel", "type"):
            if key in node.attrib and (node.tag in {"meta", "link", "script"} or key == "itemprop"):
                label += f" {key}={quote(node.get(key))}"
        payload = " ".join(parts)
        removable = bool(parts) and not protected
        number = add(node, "element", ancestors, label, payload, removable, tuple(attrs))
        path = ancestors + (number,)
        for child in node:
            if isinstance(child.tag, str):
                visit(child, path)
            tail = normalize(child.tail)
            if tail:
                add(child, "tail", path, "#text", _TEXT_ENCODER.encode(tail), True)

    visit(document, ())
    return rows
