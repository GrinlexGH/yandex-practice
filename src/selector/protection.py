import re

from html_rows import PRICE_PROPERTIES

MAX_GROUP_CHARS = 1800
PRICE_PROTECTIONS = {
    "строка распознанного прайса",
    "явная цена / условие оплаты",
    "атрибут цены",
}

MONEY = re.compile(r"\d[\d\s.,–—-]*\s*(?:₽|руб(?:\.|л\w*)?(?!\w)|р\.(?!\w))|₽\s*\d", re.I)
FREE = re.compile(r"\bбесплат\w*\b|\bв\s+подарок\b", re.I)
DISCOUNT = re.compile(r"\b(?:скидк\w*|акци\w*)\b.{0,80}\d+\s*%|\d+\s*%.{0,80}\bскидк\w*\b", re.I)
PAYMENT = re.compile(r"\b(?:оплачива\w*|доплат\w*|предоплат\w*)\b|\b(?:входит|включен[аоы]?|включён[аоы]?)\s+в\s+(?:цену|стоимость)\b|\bбез\s+стоимости\b|\bне\s+включа\w*\s+(?:стоимость|цену)\b", re.I)


def has_price(text):
    return bool(MONEY.search(text) or FREE.search(text) or DISCOUNT.search(text) or PAYMENT.search(text))


def protection_reason(kind, text, rows):
    """Вернуть первую подходящую причину защиты группы."""
    if kind == 'json':
        return 'структурированные JSON-данные'
    if kind == 'price-row':
        return 'строка распознанного прайса'
    if has_price(text):
        return 'явная цена / условие оплаты'
    if any(
        PRICE_PROPERTIES.intersection(row.node.get('itemprop', '').lower().split())
        or any(key.startswith('data-price') or key == 'data-cost' for key in row.attributes)
        for row in rows
        if row.kind == 'element'
    ):
        return 'атрибут цены'
    if len(text) > MAX_GROUP_CHARS:
        return 'длинная группа: сохраняем целиком'
    return ''


def disable_price_protection(groups):
    """Отключить защиту цен, сохранив группировку и остальные предохранители."""
    disabled = {}
    for group in groups:
        if group.protection in PRICE_PROTECTIONS:
            disabled[group.id] = group.protection
            group.protection = ''
    return disabled
