JSON_TYPES = {"application/json", "application/ld+json"}
TECHNICAL_TAGS = {"style", "svg", "iframe"}


def clean_technical(document):
    """Удалить только заранее определённые технические элементы."""
    count = 0
    for node in list(document.iter()):
        if node is document or node.getparent() is None:
            continue

        tag = node.tag
        is_technical = (
            not isinstance(tag, str)
            or tag in TECHNICAL_TAGS
            or (tag == "script" and node.get("type", "").lower().strip() not in JSON_TYPES)
            or (tag == "link" and "stylesheet" in node.get("rel", "").lower().split())
        )
        if not is_technical:
            continue

        # Потомок уже удалённого контейнера больше не принадлежит документу.
        if not any(parent is document for parent in node.iterancestors()):
            continue

        drop_with_tail(node)
        count += 1
    return count


def drop_with_tail(node):
    """Удалить элемент, сохранив текст после его закрывающего тега."""
    parent = node.getparent()
    if parent is None:
        return
    if node.tail:
        previous = node.getprevious()
        if previous is None:
            parent.text = (parent.text or "") + node.tail
        else:
            previous.tail = (previous.tail or "") + node.tail
    parent.remove(node)
