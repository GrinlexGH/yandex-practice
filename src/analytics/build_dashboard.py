"""Собирает итоговый dashboard.html с двумя снимками (snap_1, snap_2), диффом и ручным эталоном.

Запуск:
    python build_dashboard.py --data_folder . -o dashboard.html
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from collections import Counter, defaultdict
from html import escape
from pathlib import Path
from typing import Any

_SRC_DIR = str(Path(__file__).resolve().parent.parent)
if _SRC_DIR not in sys.path:
    sys.path.insert(0, _SRC_DIR)

from parser.schemas import OPERATION_NAMES as OPS

UNIT = {
    "unknown": "не указана",
    "per_service": "за услугу",
    "per_item": "за штуку",
    "per_hour": "за час",
}
SCOPE = {
    "unknown": "неизвестен",
    "work_only": "только работа",
    "with_parts": "с деталью",
    "diagnostics_only": "диагностика",
    "callout_only": "выезд",
}
PTYPE = {
    "from": "«от»",
    "exact": "точная",
    "missing": "unknown",
    "negotiable": "по договорённости",
    "range": "диапазон",
    "zero_conditional": "0 при условии",
}
COND = {
    "parts": "детали",
    "callout": "выезд",
    "diagnostics": "диагностика",
    "disassembly": "разборка",
    "min_order": "мин. заказ",
    "surcharges": "доплаты",
    "zero_condition": "условие нуля",
}
ETALON_FIELD = {
    "operation_code": "Код операции (operation_code)",
    "price_type": "Тип цены (price_type)",
    "price_min": "Нижняя граница цены (price_min)",
    "price_max": "Верхняя граница цены (price_max)",
    "unit": "Единица измерения (unit)",
    "work_scope": "Состав работ (work_scope)",
    "parts": "Условие: детали (parts)",
    "callout": "Условие: выезд (callout)",
    "diagnostics": "Условие: диагностика (diagnostics)",
    "disassembly": "Условие: разборка (disassembly)",
    "min_order": "Условие: мин. заказ (min_order)",
    "surcharges": "Условие: доплаты (surcharges)",
    "zero_condition": "Условие нуля (zero_condition)",
}
CHANNEL_NAME = {
    "catalog": "Каталоги (Zoon, 2ГИС)",
    "tavily": "Поиск (Tavily)",
    "manual": "Ручной реестр",
    "unknown": "Не определён",
}
DIFF_TYPE = {
    "new": "Новые позиции",
    "changed": "Изменённые позиции",
    "removed": "Удалённые позиции",
    "unavailable_pages": "Недоступные страницы",
}
SUSPECT = re.compile(r"смартфон|iphone|айфон|планшет|ipad|телефон|моноблок|внешн\w* аккум", re.IGNORECASE)


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Сборка итогового HTML-дашборда по двум снимкам и эталону.")
    p.add_argument("--data_folder", type=Path, default=Path("../../data"))
    p.add_argument("-o", "--out", type=Path, default=Path("dashboard.html"))
    return p.parse_args()


def find_file(root: Path, *patterns: str) -> Path | None:
    for pat in patterns:
        matches = sorted(root.rglob(pat))
        if matches:
            return matches[0]
    return None


def load_data(root: Path, *patterns: str) -> Any:
    path = find_file(root, *patterns)
    if not path:
        return None
    with path.open(encoding="utf-8-sig", newline="") as fh:
        if path.suffix.lower() == ".csv":
            return list(csv.DictReader(fh))
        return json.load(fh)


def num(v: Any) -> str:
    if v in (None, "", "unknown", "None", "null"):
        return "—"
    try:
        val = float(v)
        return f"{val:,.0f}".replace(",", " ")
    except (TypeError, ValueError):
        return escape(str(v))


def pct_str(v: Any) -> str:
    if v in (None, "", "unknown"):
        return "—"
    return f"{float(v):.1f}%"


def share(n: int, d: int) -> str:
    return f"{n} из {d} ({100 * n / d:.1f}%)" if d else "нет данных"


def norm_company(row: dict[str, Any]) -> str:
    raw = (row.get("company_group") or row.get("company_name") or "").strip()
    key = re.sub(r"[\s\-_«»\"']+", "", raw).casefold()
    if key == "компздоров":
        return "Комп здоров"
    return raw or "Без названия"


def badge(ok: bool, yes_text: str = "Выполнено", no_text: str = "Не выполнено") -> str:
    cls = "ok-badge" if ok else "warn-badge"
    return f"<span class='{cls}'>{yes_text if ok else no_text}</span>"


def table(head: list[str], rows: list[list[Any]]) -> str:
    if not rows:
        return "<p class=muted>Нет записей для отображения.</p>"
    h = "".join(f"<th>{x}</th>" for x in head)
    b = "".join("<tr>" + "".join(f"<td>{c}</td>" for c in r) + "</tr>" for r in rows)
    return f"<div class=scroll><table><thead><tr>{h}</tr></thead><tbody>{b}</tbody></table></div>"


def bar(value: int, total: int, label: str, cls: str = "") -> str:
    width = 100 * value / max(total, 1)
    return (
        f"<div class=bar><span>{label}</span>"
        f"<i><b class='{cls}' style='width:{width:.1f}%'></b></i>"
        f"<em>{share(value, total)}</em></div>"
    )


def price_table(rows: list[dict[str, Any]], cls: str) -> str:
    top = max((float(r["p75"]) for r in rows if r.get("p75") is not None), default=1.0) or 1.0
    out: list[list[Any]] = []
    for r in sorted(rows, key=lambda x: (x["operation_code"], -int(x["independent_companies"]))):
        n = int(r["independent_companies"])
        p25 = float(r["p25"])
        p75 = float(r["p75"])
        med = float(r["median"])
        strip = (
            f"<div class='strip {cls}'>"
            f"<b style='left:{100 * p25 / top:.1f}%;width:{max(100 * (p75 - p25) / top, 1.0):.1f}%'></b>"
            f"<s style='left:{100 * med / top:.1f}%'></s></div>"
        )
        out.append([
            OPS.get(r["operation_code"], r["operation_code"]),
            UNIT.get(r["unit"], r["unit"]),
            SCOPE.get(r["work_scope"], r["work_scope"]),
            r["offer_count"],
            f"{n}" + (" <span class=warn>меньше 10</span>" if n < 10 else ""),
            num(med),
            f"{num(p25)}–{num(p75)}",
            strip,
        ])
    return table(
        ["Операция", "Единица", "Состав", "Строк", "Компаний", "Медиана, ₽", "p25–p75, ₽", f"Шкала 0–{num(top)} ₽"],
        out,
    )


def build_snapshot_block(
    snap_label: str,
    offers: list[dict[str, Any]],
    stats: dict[str, Any],
    scen: list[dict[str, Any]] | None = None,
) -> str:
    mapped = [o for o in offers if o.get("operation_code") in OPS]
    priced = [o for o in mapped if o.get("price_min") not in ("", None)]
    exact = [o for o in priced if o.get("price_type") == "exact"]
    known_scope = [o for o in exact if o.get("work_scope") in ("work_only", "with_parts")]
    comparable = [o for o in known_scope if o.get("unit") not in ("unknown", "", None)]
    companies_total = len({norm_company(o) for o in offers})
    companies_mapped = len({norm_company(o) for o in mapped})

    blocks: list[str] = []

    def sec(title: str, body: str, note: str = "") -> None:
        blocks.append(f"<section><h3>{title}</h3>" + (f"<p class=note>{note}</p>" if note else "") + body + "</section>")

    kpi = (
        f"<div class=kpi-grid>"
        f"<div class=kpi><small>Всего строк прайса</small><strong>{num(len(offers))}</strong><span>{companies_total} компаний</span></div>"
        f"<div class=kpi><small>Целевые 5 операций</small><strong>{num(len(mapped))}</strong><span>{companies_mapped} компаний</span></div>"
        f"<div class=kpi><small>Точные цены (exact)</small><strong>{num(len(exact))}</strong><span>{100 * len(exact) / max(len(mapped), 1):.1f}% от 5 операций</span></div>"
        f"<div class=kpi><small>Exact + состав + единица</small><strong>{num(len(comparable))}</strong><span>состав известен: {num(len(known_scope))}</span></div>"
        f"</div>"
    )
    blocks.append(kpi)

    sec(
        f"Воронка сопоставимости цен ({snap_label})",
        "".join([
            bar(len(offers), len(offers), "Все строки прайсов"),
            bar(len(mapped), len(offers), "Относятся к 5 операциям"),
            bar(len(priced), len(offers), "В них есть число"),
            bar(len(exact), len(offers), "Цена точная (exact)", "exact"),
            bar(len(known_scope), len(offers), "Известно: с деталью или без (work_scope)", "exact"),
            bar(len(comparable), len(offers), "Известны и состав, и единица цены (unit)", "exact"),
        ]),
    )

    sec(
        f"Точные опубликованные цены ({snap_label})",
        price_table(stats.get("stats_exact_by_operation", []), "exact"),
        "Полоса показывает межквартильный размах p25–p75, вертикальная черта — медиану. Разные единицы и составы не смешиваются.",
    )

    sec(
        f"Нижние границы «от» ({snap_label})",
        price_table(stats.get("stats_from_by_operation", []), "from"),
        "Цены «от» не являются итоговой стоимостью и анализируются отдельно от exact.",
    )

    if stats.get("stats_by_company_median"):
        has_scope_cols = any("work_scope" in r for r in stats["stats_by_company_median"])
        sec(
            f"Агрегация по независимым компаниям ({snap_label})",
            table(
                (
                    ["Операция", "Тип цены", "Единица", "Состав", "Компаний", "Мин., ₽", "p25, ₽", "Медиана, ₽", "p75, ₽", "Макс., ₽"]
                    if has_scope_cols
                    else ["Операция", "Тип цены", "Компаний", "Мин., ₽", "p25, ₽", "Медиана, ₽", "p75, ₽", "Макс., ₽"]
                ),
                [
                    (
                        [
                            OPS.get(r["operation_code"], r["operation_code"]),
                            PTYPE.get(r["price_type"], r["price_type"]),
                            UNIT.get(r.get("unit", "unknown"), r.get("unit", "unknown")),
                            SCOPE.get(r.get("work_scope", "unknown"), r.get("work_scope", "unknown")),
                            f"{r['independent_companies']}" + (" <span class=warn>меньше 10</span>" if int(r["independent_companies"]) < 10 else ""),
                            num(r["price_min"]),
                            num(r["p25"]),
                            num(r["median"]),
                            num(r["p75"]),
                            num(r["price_max"]),
                        ]
                        if has_scope_cols
                        else [
                            OPS.get(r["operation_code"], r["operation_code"]),
                            PTYPE.get(r["price_type"], r["price_type"]),
                            f"{r['independent_companies']}" + (" <span class=warn>меньше 10</span>" if int(r["independent_companies"]) < 10 else ""),
                            num(r["price_min"]),
                            num(r["p25"]),
                            num(r["median"]),
                            num(r["p75"]),
                            num(r["price_max"]),
                        ]
                    )
                    for r in stats["stats_by_company_median"]
                ],
            ),
            "Сначала вычисляется медиана по каждой компании (1 компания = 1 голос) внутри одинакового состава работ и единицы цены, затем квантили по рынку.",
        )

    sec(
        f"Сырые числа против очищенных точных цен ({snap_label})",
        table(
            ["Операция", "Всех чисел", "Медиана всех, ₽", "Точных (exact)", "Медиана точных, ₽"],
            [
                [
                    OPS.get(r["operation_code"], r["operation_code"]),
                    r["raw_numeric_count"],
                    num(r["raw_median"]),
                    r["exact_count"],
                    num(r["exact_median"]),
                ]
                for r in stats.get("stats_raw_vs_cleaned", [])
            ],
        ),
    )

    sec(
        f"Структура типов цен ({snap_label})",
        "".join(
            bar(int(r["numerator"]), int(r["denominator"]), PTYPE.get(r["price_type"], r["price_type"]))
            for r in stats.get("price_type_breakdown", [])
        ),
    )

    sec(
        f"Полнота извлечения условий ({snap_label})",
        "".join(
            bar(int(r["known_count"]), int(r["denominator"]), COND.get(r["cond_key"], r["cond_key"]))
            for r in stats.get("conditions_completeness", [])
        ),
        "Учитываются как построчные условия, так и общие условия страницы (дисклеймеры прайс-листа).",
    )

    if scen:
        ok_cnt = sum(r.get("confirmed_min_rub") not in ("unknown", "", None) for r in scen)
        op_title = OPS.get(scen[0].get("operation_code", ""), scen[0].get("operation_code", ""))
        sec(
            f"Проверка сценария на 15 компаниях: {op_title}",
            table(
                ["Место", "Канал", "Компания", "Цена на сайте", "Тип", "Состав", "Отд. диагностика, ₽", "Подтв. минимум, ₽", "Статус"],
                [
                    [
                        r.get("rank") or "—",
                        CHANNEL_NAME.get(r.get("channel", ""), r.get("channel", "—")),
                        f"<a href='{escape(r['url'], True)}' target=_blank rel=noopener>{escape(norm_company(r))}</a>",
                        escape(r.get("raw_price") or "—"),
                        PTYPE.get(r.get("price_type", ""), r.get("price_type", "")),
                        SCOPE.get(r.get("work_scope", ""), r.get("work_scope", "")),
                        num(r.get("separate_diagnostics_fee_rub")),
                        f"<strong>{num(r.get('confirmed_min_rub'))}</strong>",
                        escape(r.get("status_note", "")),
                    ]
                    for r in scen
                ],
            ),
            f"Подтвердить минимум строго по правилам кейса удалось у {share(ok_cnt, len(scen))} компаний; у остальных неизвестен состав работ (`work_scope = unknown`).",
        )

    sample = next((o for o in comparable if o.get("evidence_quote")), None) or next(
        (o for o in known_scope if o.get("evidence_quote")), None
    )
    caption = ""
    if sample:
        caption = (
            f"<blockquote><strong>{num(sample['price_min'])} ₽</strong> · точная цена · {SCOPE[sample['work_scope']]} "
            f"· {UNIT.get(sample.get('unit', 'unknown'), sample.get('unit', 'unknown'))} "
            f"· диагностика и выезд: проверьте у исполнителя<br>"
            f"{escape(sample['raw_operation'])}. На странице: «{escape(sample['evidence_quote'][:140])}». "
            f"<a href='{escape(sample['url'], True)}' target=_blank rel=noopener>Источник</a></blockquote>"
        )
    types = Counter(o.get("price_type", "missing") for o in mapped)
    sec(
        f"Витринная карточка и причины несопоставимости ({snap_label})",
        "<p>Обязательные поля карточки: тип цены, состав (с деталью или без), единица измерения, "
        "отдельные платежи (диагностика, выезд) и ссылка на источник с датой.</p>"
        + caption
        + table(
            ["Причина исключения из прямого сравнения (5 операций)", "Доля"],
            [
                ["Цены нет (missing)", share(types["missing"], len(mapped))],
                ["Цена договорная (negotiable)", share(types["negotiable"], len(mapped))],
                ["Неизвестно, входит ли деталь (work_scope = unknown)", share(sum(o.get("work_scope") == "unknown" for o in mapped), len(mapped))],
                ["Неизвестна единица измерения (unit = unknown)", share(sum(o.get("unit") in ("unknown", "", None) for o in mapped), len(mapped))],
            ],
        ),
    )

    suspect = [o for o in mapped if SUSPECT.search(o.get("raw_operation", ""))]
    err_rows = [
        [e.get("stage", "—"), e.get("http_status") or "timeout / network", e.get("error_count", 0)]
        for e in stats.get("error_summary", [])
    ]
    sec(
        f"Аудит шума и ошибок загрузки ({snap_label})",
        f"<p>Потенциально нецелевые устройства (смартфон/планшет/моноблок): <strong>{share(len(suspect), len(mapped))}</strong>.</p>"
        + table(
            ["Услуга", "Операция", "Цена"],
            [[escape(o["raw_operation"][:90]), OPS[o["operation_code"]], escape(o.get("raw_price") or "—")] for o in suspect[:6]],
        )
        + "<h4>Ошибки загрузки страниц</h4>"
        + table(["Этап", "HTTP-статус", "Количество"], err_rows)
        + f"<p class=muted>Недоступных страниц в снимке: {len(stats.get('unavailable_pages', []))}.</p>",
    )

    return "".join(blocks)


def _format_unavailable_reasons(stats: dict[str, Any]) -> str:
    """Формирует сводку причин недоступности страниц динамически из error_summary."""
    fetch_errs = [e for e in stats.get("error_summary", []) if e.get("stage") == "fetch"]
    if not fetch_errs:
        unavail = stats.get("unavailable_pages", [])
        if not unavail:
            return "Недоступных страниц не зафиксировано"
        counts = Counter(
            f"HTTP {p['http_status']}" if p.get("http_status") else "таймаут/сеть"
            for p in unavail
        )
        return ", ".join(f"{k} ({v})" for k, v in counts.most_common())
    parts = [
        f"{'HTTP ' + str(e['http_status']) if e.get('http_status') else 'таймаут/сеть'} ({e.get('error_count', 0)})"
        for e in fetch_errs
    ]
    return ", ".join(parts)


def _snapshot_metrics_rows(
    offers_a: list[dict[str, Any]],
    stats_a: dict[str, Any],
    offers_b: list[dict[str, Any]],
    stats_b: dict[str, Any],
) -> list[list[Any]]:
    m_a = [o for o in offers_a if o.get("operation_code") in OPS]
    m_b = [o for o in offers_b if o.get("operation_code") in OPS]
    ex_a = [o for o in m_a if o.get("price_type") == "exact"]
    ex_b = [o for o in m_b if o.get("price_type") == "exact"]
    urls_a = len({o.get("url") for o in offers_a if o.get("url")})
    urls_b = len({o.get("url") for o in offers_b if o.get("url")})
    unavail_a = len(stats_a.get("unavailable_pages", []))
    unavail_b = len(stats_b.get("unavailable_pages", []))
    comp_a = len({norm_company(o) for o in offers_a})
    comp_b = len({norm_company(o) for o in offers_b})
    return [
        ["Всего строк прайса", num(len(offers_a)), num(len(offers_b)), f"{len(offers_b) - len(offers_a):+d}"],
        ["Уникальных компаний (после дедупликации)", num(comp_a), num(comp_b), f"{comp_b - comp_a:+d}"],
        ["Строк по 5 целевым операциям", num(len(m_a)), num(len(m_b)), f"{len(m_b) - len(m_a):+d}"],
        ["Точных цен (exact) по 5 операциям", num(len(ex_a)), num(len(ex_b)), f"{len(ex_b) - len(ex_a):+d}"],
        ["Страниц с извлечёнными прайсами", num(urls_a), num(urls_b), f"{urls_b - urls_a:+d}"],
        ["Недоступных страниц", num(unavail_a), num(unavail_b), f"{unavail_b - unavail_a:+d}"],
    ]


def build_comparison_and_diff_section(
    offers1_v2: list[dict[str, Any]] | None,
    stats1_v2: dict[str, Any] | None,
    offers2_v2: list[dict[str, Any]] | None,
    stats2_v2: dict[str, Any] | None,
    diff: dict[str, Any] | None,
    recalc: dict[str, Any] | None,
    *,
    offers1_v1: list[dict[str, Any]] | None = None,
    stats1_v1: dict[str, Any] | None = None,
) -> str:
    if not offers2_v2 or not stats2_v2:
        return (
            "<section><h2>Сравнение снимков и дифф</h2>"
            "<p class=missing>Второй снимок (snap_2) не найден в --data_folder. Добавьте offers_snap2_v2.csv и analytics_snap2_v2.json.</p></section>"
        )

    base_offers = offers1_v2 or offers1_v1
    base_stats = stats1_v2 or stats1_v1
    same_rule_version = bool(offers1_v2 and stats1_v2)
    base_label = "snap_1 (v2)" if same_rule_version else "snap_1 (v1)"

    html = [
        f"<section><h2>Сравнение снимков {base_label} → snap_2 (v2)</h2>",
        (
            "<p class=note>Оба снимка нормализованы одинаковой версией правил <code>v2</code>: "
            "изменения отражают динамику сайтов и доступности страниц без смешивания с правками правил.</p>"
            if same_rule_version
            else "<p class=note>Внимание: файл <code>offers_snap1_v2.csv</code> не найден, показана база <code>v1</code>.</p>"
        ),
        table(
            ["Метрика", base_label, "snap_2 (v2)", "Изменение"],
            _snapshot_metrics_rows(base_offers or [], base_stats or {}, offers2_v2, stats2_v2),
        ),
    ]

    # Отдельный блок: влияние обновления правил (v1 -> v2) на одном и том же снимке snap_1
    if offers1_v1 and stats1_v1 and offers1_v2 and stats1_v2:
        cc1 = {x["cond_key"]: x["completeness_pct"] for x in stats1_v1.get("conditions_completeness", [])}
        cc2 = {x["cond_key"]: x["completeness_pct"] for x in stats1_v2.get("conditions_completeness", [])}
        cond_rows = []
        for k, label in COND.items():
            v1, v2 = cc1.get(k), cc2.get(k)
            delta = f"{v2 - v1:+.2f} п.п." if (v1 is not None and v2 is not None) else "—"
            cond_rows.append([label, pct_str(v1), pct_str(v2), delta])

        html.append("<h3>Эффект обновления правил нормализации на одном снимке: snap_1 (v1 → v2)</h3>")
        html.append(
            "<p class=note>Сравнение версий правил <code>v1</code> и <code>v2</code> на одних и тех же "
            "сохранённых страницах <code>snap_1</code> (без изменений на сайтах).</p>"
        )
        html.append(
            table(
                ["Метрика", "snap_1 (v1)", "snap_1 (v2)", "Изменение правил"],
                _snapshot_metrics_rows(offers1_v1, stats1_v1, offers1_v2, stats1_v2),
            )
        )
        html.append("<h4>Динамика полноты условий на snap_1 (v1 → v2)</h4>")
        html.append(table(["Условие", "snap_1 (v1)", "snap_1 (v2)", "Дельта"], cond_rows))

    if recalc:
        cache = recalc.get("cache_and_partial_extract", {})
        reused = int(cache.get("reused_exact_raw_hash", 0)) + int(cache.get("reused_compressed_text_hash", 0))
        avail = int(cache.get("total_available", 0))
        fetch_info = recalc.get("fetch", {})
        recalc_rows = [
            [
                "Доступность при сборе snap_2",
                (
                    f"{share(int(fetch_info.get('fetched', avail)), int(fetch_info.get('pending', avail)))} "
                    f"(недоступно: {fetch_info.get('unavailable', len(stats2_v2.get('unavailable_pages', [])))})"
                ),
            ],
            [
                "Переиспользовано из кэша (exact + compressed hash)",
                f"{share(reused, avail)} ({cache.get('reused_exact_raw_hash', 0)} exact + {cache.get('reused_compressed_text_hash', 0)} compressed)",
            ],
            [
                "Повторно извлечено через LLM",
                f"{cache.get('re_extracted_llm', 0)} из {avail} стр. (ошибок: {cache.get('extract_failed', 0)})",
            ],
            [
                "Время инкрементального прогона snap_2",
                f"{float(recalc.get('total_elapsed_sec', 0)) / 60:.2f} мин ({recalc.get('total_elapsed_sec', 0)} с)",
            ],
            [
                "Время нормализации v2 / пик памяти",
                f"{recalc.get('normalize_v2', {}).get('elapsed_sec', '—')} с / {num(recalc.get('normalize_v2', {}).get('peak_memory_kb'))} КБ",
            ],
        ]
        baseline_note = recalc.get("snap1_full_extract_baseline_sec_note")
        if baseline_note:
            recalc_rows.append(["Справочно (snap_1 baseline)", escape(str(baseline_note))])
        html.append("<h3>Эффект частичного пересчёта и кэширования (SHA-256)</h3>")
        html.append(table(["Параметр пересчёта", "Значение"], recalc_rows))

    if diff:
        summary = diff.get("summary", {})
        changes = diff.get("changes", [])
        changed_items = [c for c in changes if c.get("change_type") == "changed"]
        price_changed = sum(
            (c.get("old_price_type") != c.get("new_price_type"))
            or (c.get("old_price_min") != c.get("new_price_min"))
            or (c.get("old_price_max") != c.get("new_price_max"))
            for c in changed_items
        )
        unavail_reasons = _format_unavailable_reasons(stats2_v2)
        diff_rows = [
            ["Новые позиции (new)", summary.get("new", 0), "Появились на сайтах в snap_2"],
            [
                "Изменённые позиции (changed)",
                summary.get("changed", 0),
                f"С изменением цены/типа: {price_changed}; остальные — изменение текста/условий на странице",
            ],
            ["Удалённые позиции (removed)", summary.get("removed", 0), "Исчезли с доступных страниц в snap_2"],
        ]
        if "unavailable" in summary:
            diff_rows.append(
                [
                    "Позиции на недоступных страницах (unavailable)",
                    summary.get("unavailable", 0),
                    "Отделены от удалённых услуг: страница не открылась при сборе snap_2",
                ]
            )
        diff_rows.append(
            ["Недоступные страницы", summary.get("unavailable_pages", 0), escape(unavail_reasons)]
        )
        html.append("<h3>Сводка изменений (diff_snap1_snap2_v2)</h3>")
        html.append(table(["Категория диффа", "Количество", "Комментарий"], diff_rows))

        by_comp: dict[str, Counter[str]] = defaultdict(Counter)
        for c in changes:
            cname = norm_company(c)
            by_comp[cname][c.get("change_type", "other")] += 1
            by_comp[cname]["total"] += 1
        top_comps = sorted(by_comp.items(), key=lambda kv: -kv[1]["total"])[:10]
        html.append("<h4>Топ-10 компаний по числу изменений между снимками</h4>")
        html.append(
            table(
                ["Компания", "Всего", "Новые", "Изменённые", "Удалённые", "Недоступные"],
                [
                    [cname, cnt["total"], cnt["new"], cnt["changed"], cnt["removed"], cnt["unavailable"]]
                    for cname, cnt in top_comps
                ],
            )
        )

    html.append("</section>")
    return "".join(html)


def build_etalon_section(
    etalon: dict[str, Any] | None,
    manifest: dict[str, Any] | None,
    llm: dict[str, Any] | None,
) -> str:
    html = ["<section><h2>Ручная эталонная разметка и валидация точности</h2>"]

    if etalon:
        checked = int(etalon.get("checked_rows", 0))
        row_ex = etalon.get("row_exists", {})
        full_row = etalon.get("full_row", {})
        cond_acc = etalon.get("conditional_price_type_accuracy", {})
        meets_30 = bool(etalon.get("meets_min_30_rows", checked >= 30))
        meets_20 = bool(etalon.get("meets_min_20pct_conditional", False))

        html.append(
            "<p class=note>Независимая ручная проверка стратифицированной выборки с расчётом числителя, "
            "знаменателя, 95% доверительного интервала Уилсона и весов страт.</p>"
        )
        html.append(
            f"<div class=kpi-grid>"
            f"<div class=kpi><small>Проверено строк (≥ 30)</small><strong>{checked}</strong><span>{badge(meets_30)}</span></div>"
            f"<div class=kpi><small>Условных цен (≥ 20%)</small><strong>{etalon.get('conditional_checked', 0)} / {etalon.get('conditional_required', 0)}</strong><span>{badge(meets_20)}</span></div>"
            f"<div class=kpi><small>Строка подтверждена в источнике</small><strong>{pct_str(row_ex.get('pct'))}</strong><span>{row_ex.get('numerator', 0)} из {row_ex.get('denominator', 0)}</span></div>"
            f"<div class=kpi><small>Полное совпадение всех полей</small><strong>{pct_str(full_row.get('pct'))}</strong><span>взвешенная: {pct_str(etalon.get('full_row_weighted_pct'))}</span></div>"
            f"</div>"
        )

        # Метрики по каждому полю
        metrics = etalon.get("metrics", {})
        metric_rows = []
        for field_key, m in metrics.items():
            ci = m.get("ci95_pct")
            ci_text = f"[{ci[0]:.1f}%; {ci[1]:.1f}%]" if isinstance(ci, list) and len(ci) == 2 else "—"
            metric_rows.append([
                ETALON_FIELD.get(field_key, field_key),
                f"{m.get('numerator', 0)} / {m.get('denominator', 0)}",
                f"<strong>{pct_str(m.get('pct'))}</strong>",
                ci_text,
            ])
        if cond_acc:
            ci = cond_acc.get("ci95_pct")
            ci_text = f"[{ci[0]:.1f}%; {ci[1]:.1f}%]" if isinstance(ci, list) and len(ci) == 2 else "—"
            metric_rows.append([
                "Точность типа условных цен (from / range / zero_conditional / negotiable)",
                f"{cond_acc.get('numerator', 0)} / {cond_acc.get('denominator', 0)}",
                f"<strong>{pct_str(cond_acc.get('pct'))}</strong>",
                ci_text,
            ])
        html.append("<h3>Точность извлечения по полям схемы</h3>")
        html.append(table(["Поле", "Верно / Всего", "Точность", "95% ДИ (Уилсон)"], metric_rows))

        # Разбивка по каналам поиска
        by_ch = etalon.get("full_row_by_channel", {})
        if by_ch:
            ch_rows = []
            for ch_key, m in by_ch.items():
                ci = m.get("ci95_pct")
                ci_text = f"[{ci[0]:.1f}%; {ci[1]:.1f}%]" if isinstance(ci, list) and len(ci) == 2 else "—"
                ch_rows.append([
                    CHANNEL_NAME.get(ch_key, ch_key),
                    f"{m.get('numerator', 0)} / {m.get('denominator', 0)}",
                    pct_str(m.get("pct")),
                    ci_text,
                ])
            html.append("<h3>Точность полной строки по каналам источников</h3>")
            html.append(table(["Канал сбора", "Верно / Всего", "Точность", "95% ДИ"], ch_rows))

        # Полнота (Recall), если передана в etalon.json
        recall = etalon.get("recall")
        if recall:
            ci = recall.get("ci95_pct")
            ci_text = f"[{ci[0]:.1f}%; {ci[1]:.1f}%]" if isinstance(ci, list) and len(ci) == 2 else "—"
            html.append(
                f"<h3>Полнота извлечения (Recall по контрольным страницам)</h3>"
                f"<p>Найдено парсером из размеченных вручную позиций: "
                f"<strong>{share(recall.get('numerator', 0), recall.get('denominator', 0))}</strong>, 95% ДИ {ci_text}.</p>"
            )

        # Реестр расхождений
        errors = etalon.get("errors", [])
        html.append(f"<h3>Журнал расхождений эталона ({len(errors)} из {checked} строк)</h3>")
        if errors:
            html.append(
                table(
                    ["ID", "Услуга в прайсе", "Расхождения (парсер → эталон)", "Комментарий", "Источник"],
                    [
                        [
                            f"#{escape(str(e.get('sample_id', '')))}",
                            escape(str(e.get("raw_operation", ""))[:80]),
                            escape(str(e.get("mismatches", ""))),
                            escape(str(e.get("comment", "")) or "—"),
                            f"<a href='{escape(str(e.get('url', '')), True)}' target=_blank rel=noopener>ссылка</a>"
                            if e.get("url") else "—",
                        ]
                        for e in errors
                    ],
                )
            )
        else:
            html.append("<p>Расхождений между парсером и эталонной разметкой не обнаружено.</p>")
    else:
        html.append(
            "<div class=missing>"
            "<p><strong>Файл результатов ручной проверки <code>etalon.json</code> ещё не сформирован.</strong></p>"
            "<p>Чтобы включить метрики точности в дашборд, выполните три шага:</p>"
            "</div>"
        )
        if manifest:
            html.append(
                f"<p class=note>Подготовленный манифест выборки: {manifest.get('sample_rows', 0)} строк "
                f"по {manifest.get('sample_companies', 0)} компаниям, доля условных цен {pct_str(manifest.get('conditional_coverage_pct'))}.</p>"
            )

    if llm:
        s = llm.get("summary", {})
        html.append(
            f"<h3>Стабильность LLM-экстракции ({escape(str(s.get('model', 'LLM')))})</h3>"
            f"<p>Повторные прогоны ({s.get('files_tested', 0)} стр. × {s.get('runs_per_file', 0)} запуска): "
            f"валидность схемы <strong>{float(s.get('avg_schema_success_rate', 0)):.0%}</strong>, "
            f"совпадение состава услуг (Jaccard) <strong>{float(s.get('avg_service_jaccard', 0)):.0%}</strong>, "
            f"совпадение цен и атрибутов <strong>{float(s.get('avg_full_agreement', 0)):.0%}</strong>, "
            f"подтверждение цитатой (grounding) <strong>{float(s.get('avg_grounding_ok', 0)):.0%}</strong>.</p>"
        )

    html.append("</section>")
    return "".join(html)


def _format_bench_group_label(key: str) -> str:
    parts = key.split("|")
    if len(parts) >= 5:
        _, op, unit, scope, ptype = parts[:5]
        return f"{OPS.get(op, op)}, {PTYPE.get(ptype, ptype)}, {UNIT.get(unit, unit)}, {SCOPE.get(scope, scope)}"
    if len(parts) >= 4:
        _, op, unit, ptype = parts[:4]
        return f"{OPS.get(op, op)}, {PTYPE.get(ptype, ptype)}, {UNIT.get(unit, unit)}"
    return escape(key)


def build_benchmark_section(full: dict[str, Any] | None, chunk: dict[str, Any] | None) -> str:
    if not full or not chunk:
        return ""
    a, b = full.get("group_stats", {}), chunk.get("group_stats", {})
    all_keys = set(a) | set(b)
    same = sum(
        k in a
        and k in b
        and a[k].get("p25") == b[k].get("p25")
        and a[k].get("median") == b[k].get("median")
        and a[k].get("p75") == b[k].get("p75")
        for k in all_keys
    )
    worst = sorted(
        (k for k in b if len(k.split("|")) >= 4 and k.split("|")[1] in OPS),
        key=lambda k: -abs(b[k]["naive_mean_of_chunk_medians"] - b[k]["median"]),
    )[:6]

    body = table(
        ["Режим обработки", "Страниц", "Строк", "Время, с", "Пик памяти, КБ"],
        [
            [name, r["files_processed"], r["total_offers"], r["elapsed_sec"], num(r["peak_memory_kb"])]
            for name, r in (("Целиком (full)", full), (f"Порциями по {chunk['chunk_size']} стр.", chunk))
        ],
    )
    body += (
        f"<p>Точные квантили (<code>p25</code>, <code>median</code>, <code>p75</code>) совпали в "
        f"<strong>{share(same, len(all_keys))}</strong> групп "
        f"(используется точный расчёт по частотному профилю без усреднения медиан батчей).</p>"
    )
    if worst:
        body += "<h3>Демонстрация смещения при наивном усреднении медиан батчей</h3>"
        body += table(
            ["Операция, тип, единица, состав", "Точная медиана, ₽", "Среднее медиан порций, ₽"],
            [
                [
                    _format_bench_group_label(k),
                    num(b[k]["median"]),
                    num(b[k]["naive_mean_of_chunk_medians"]),
                ]
                for k in worst
            ],
        )
    return f"<section><h2>Масштабирование и обработка порциями</h2>{body}</section>"


def main() -> None:
    args = parse_args()
    root = args.data_folder

    offers1_v2 = load_data(root, "offers_snap1_v2.csv")
    stats1_v2 = load_data(root, "analytics_snap1_v2.json")
    offers1_v1 = load_data(root, "offers_snap1_v1.csv", "offers_snap*_v1.csv")
    stats1_v1 = load_data(root, "analytics_snap1_v1.json", "analytics_snap*_v1.json")

    offers1 = offers1_v2 or offers1_v1
    stats1 = stats1_v2 or stats1_v1
    snap1_version = "v2" if (offers1_v2 and stats1_v2) else "v1"
    if not offers1 or not stats1:
        raise SystemExit("Не найдены offers_snap1_*.csv и analytics_snap1_*.json в папке --data_folder")

    offers2 = load_data(root, "offers_snap2_v2.csv", "offers_snap2*.csv")
    stats2 = load_data(root, "analytics_snap2_v2.json", "analytics_snap2*.json")
    diff = load_data(root, "diff_snap1_snap2_v2.json", "diff*.json")
    recalc = load_data(root, "recalc_snap2_summary.json")
    scen = load_data(root, "scenario_10_15_v2.csv", "scenario_10_15.csv")
    llm = load_data(root, "llm_stability.json")
    full = load_data(root, "bench_snap1_full_v2.json", "bench_snap1_full_v1.json", "bench_snap*_full*.json")
    chunk = load_data(root, "bench_snap1_chunked_v2.json", "bench_snap1_chunked_v1.json", "bench_snap*_chunked*.json")
    etalon = load_data(root, "etalon_metrics_v2.json", "etalon.json")
    manifest = load_data(root, "etalon_manifest.json")

    snap1_html = build_snapshot_block(f"snap_1 · {snap1_version}", offers1, stats1, scen if not offers2 else None)
    snap2_html = (
        build_snapshot_block("snap_2 · v2", offers2, stats2, scen)
        if (offers2 and stats2)
        else "<p class=missing>Данные второго снимка (snap_2) отсутствуют.</p>"
    )
    comp_diff_html = build_comparison_and_diff_section(
        offers1_v2,
        stats1_v2,
        offers2,
        stats2,
        diff,
        recalc,
        offers1_v1=offers1_v1,
        stats1_v1=stats1_v1,
    )
    etalon_html = build_etalon_section(etalon, manifest, llm)
    bench_html = build_benchmark_section(full, chunk)

    active_stats = stats2 or stats1
    unavail_cnt = len(active_stats.get("unavailable_pages", []))
    total_sources = (
        int(recalc["fetch"]["pending"])
        if recalc and isinstance(recalc.get("fetch"), dict) and recalc["fetch"].get("pending")
        else None
    )
    unavail_text = (
        share(unavail_cnt, total_sources)
        if total_sources
        else f"{unavail_cnt} стр."
    )
    limitations_html = (
        "<section><h2>Методологические ограничения</h2><ul>"
        "<li>Анализ ограничен одним городом (Санкт-Петербург) и публичными витринными прайс-листами; итоговая смета после диагностики может отличаться.</li>"
        "<li>Позиции с типом цены «от» (<code>from</code>), договорной ценой (<code>negotiable</code>), неизвестным составом (<code>work_scope = unknown</code>) и неизвестной единицей (<code>unit = unknown</code>) не смешиваются с сопоставимыми ценами <code>exact</code>.</li>"
        f"<li>Доля недоступных при сборе страниц ({unavail_text}) фиксируется явно и не маскируется.</li>"
        "</ul></section>"
    )

    CSS = """
    :root{color-scheme:light dark;--bg:#f7f9fb;--card:#ffffff;--ink:#17263a;--muted:#5a6b80;--line:#d5dde7;--exact:#0f766e;--from:#b45309;--ok-bg:#dcfce7;--ok-ink:#166534;--warn-bg:#fef3c7;--warn-ink:#92400e}
    @media(prefers-color-scheme:dark){:root{--bg:#101a27;--card:#162334;--ink:#e6edf5;--muted:#9fb0c4;--line:#2c3b4f;--exact:#3cc4b4;--from:#f0a44b;--ok-bg:#14532d;--ok-ink:#bbf7d0;--warn-bg:#78350f;--warn-ink:#fde68a}}
    *{box-sizing:border-box}
    body{margin:0 auto;max-width:1160px;padding:24px 16px 48px;background:var(--bg);color:var(--ink);font:15px/1.5 'PT Sans','Segoe UI',Ubuntu,sans-serif}
    h1{font-size:1.95rem;line-height:1.2;margin:0 0 6px}
    h2{margin:40px 0 10px;padding-top:16px;border-top:2px solid var(--ink);font-size:1.35rem}
    h3{margin:24px 0 8px;font-size:1.1rem}
    h4{margin:18px 0 6px;font-size:1rem}
    a{color:var(--exact)}
    .sub{color:var(--muted);margin:0 0 18px}
    .note,.muted{color:var(--muted);font-size:.93rem}
    .tabs{display:flex;gap:8px;flex-wrap:wrap;margin:18px 0 22px;padding-bottom:10px;border-bottom:1px solid var(--line)}
    .tab-btn{padding:8px 14px;border:1px solid var(--line);background:var(--card);color:var(--ink);border-radius:6px;cursor:pointer;font:600 14px/1.2 inherit}
    .tab-btn.active{background:var(--exact);color:#fff;border-color:var(--exact)}
    .tab-panel{display:none}.tab-panel.active{display:block}
    .kpi-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(210px,1fr));gap:12px;margin:14px 0 20px}
    .kpi{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:12px 14px}
    .kpi small{display:block;color:var(--muted);font-size:.84rem}
    .kpi strong{display:block;font-size:1.45rem;margin:2px 0;font-variant-numeric:tabular-nums}
    .kpi span{font-size:.86rem;color:var(--muted)}
    .scroll{overflow-x:auto;margin:8px 0 14px}
    table{border-collapse:collapse;width:100%;font-variant-numeric:tabular-nums;background:var(--card)}
    td,th{text-align:left;padding:7px 10px;border-bottom:1px solid var(--line);vertical-align:top}
    th{font-weight:700;background:rgba(127,127,127,.06)}
    .bar{display:grid;grid-template-columns:minmax(130px,260px) 1fr minmax(130px,180px);gap:10px;align-items:center;margin:6px 0}
    .bar em{font-style:normal;font-variant-numeric:tabular-nums}
    .bar i{height:14px;background:var(--line);border-radius:2px;overflow:hidden}
    .bar b{display:block;height:100%;background:var(--ink)}.bar b.exact{background:var(--exact)}
    .strip{position:relative;width:170px;height:14px;border-bottom:1px solid var(--line)}
    .strip b{position:absolute;top:3px;height:9px;background:var(--exact);opacity:.55}
    .strip.from b{background:var(--from)}
    .strip s{position:absolute;top:0;width:2px;height:14px;background:var(--ink)}
    .warn{color:var(--from);font-size:.85em;white-space:nowrap}
    .ok-badge,.warn-badge{display:inline-block;padding:1px 7px;border-radius:4px;font-size:.82rem;font-weight:600}
    .ok-badge{background:var(--ok-bg);color:var(--ok-ink)}
    .warn-badge{background:var(--warn-bg);color:var(--warn-ink)}
    .missing{border-left:4px solid var(--from);padding:10px 14px;background:var(--card)}
    blockquote{margin:12px 0;border-left:4px solid var(--exact);padding:8px 14px;background:var(--card)}
    code{font-family:ui-monospace,SFMono-Regular,Consolas,monospace;font-size:.9em}
    """

    JS = """
    function showTab(id, btn){
      document.querySelectorAll('.tab-panel').forEach(p => p.classList.remove('active'));
      document.querySelectorAll('.tab-btn').forEach(b => b.classList.remove('active'));
      document.getElementById(id).classList.add('active');
      btn.classList.add('active');
    }
    """

    city = escape((offers2 or offers1)[0].get("city", "Санкт-Петербург"))
    default_snap = "snap_2 (v2)" if (offers2 and stats2) else f"snap_1 ({snap1_version})"

    html_doc = (
        f"<!doctype html><html lang=ru><head><meta charset=utf-8>"
        f"<meta name=viewport content='width=device-width,initial-scale=1'>"
        f"<title>Аналитика цен на ремонт ноутбуков — {city}</title>"
        f"<style>{CSS}</style></head><body>"
        f"<h1>Какие цены на ремонт ноутбуков можно сравнивать</h1>"
        f"<p class=sub>{city} · активный снимок: <strong>{default_snap}</strong> · "
        f"включены сравнение <code>snap_1 → snap_2</code> и ручная эталонная разметка.</p>"
        f"<div class=tabs>"
        f"<button class='tab-btn active' onclick=\"showTab('tab-snap2', this)\">Снимок 2 (v2, актуальный)</button>"
        f"<button class='tab-btn' onclick=\"showTab('tab-snap1', this)\">Снимок 1 ({snap1_version}, базовый)</button>"
        f"<button class='tab-btn' onclick=\"showTab('tab-diff', this)\">Сравнение snap_1 → snap_2</button>"
        f"<button class='tab-btn' onclick=\"showTab('tab-etalon', this)\">Эталон и качество</button>"
        f"</div>"
        f"<div id='tab-snap2' class='tab-panel active'>{snap2_html}</div>"
        f"<div id='tab-snap1' class='tab-panel'>{snap1_html}</div>"
        f"<div id='tab-diff' class='tab-panel'>{comp_diff_html}</div>"
        f"<div id='tab-etalon' class='tab-panel'>{etalon_html}{bench_html}{limitations_html}</div>"
        f"<script>{JS}</script></body></html>"
    )

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(html_doc, encoding="utf-8")
    print(f"Готово: {args.out}")


if __name__ == "__main__":
    main()