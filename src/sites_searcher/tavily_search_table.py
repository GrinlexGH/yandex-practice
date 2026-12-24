from __future__ import annotations

import argparse
import csv
import os
import re
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Callable, Iterable, Optional
from urllib.parse import urlparse

import requests

API_URL = "https://api.tavily.com/search"
RESULTS_PER_PAGE = 20  # максимум в Tavily
MAX_QUERY_LENGTH = 400
DEFAULT_PAGES = 3
MAX_PAGES = 15       # потолок запросов за один глобальный этап (защита кредитов)
MAX_RESULTS = 150    # потолок для -n: у exclude_domains предел ~150 доменов
EXCLUDE_LIMIT = 150
MODES = ("global", "catalog", "both")
DEPTHS = ("basic", "advanced", "fast", "ultra-fast")
CATALOGS = {"zoon": "zoon.ru", "2gis": "2gis.ru"}
_DOMAIN_RE = re.compile(r"^(?:[a-z0-9-]+\.)+[a-z]{2,}$")


class SearchError(Exception):
    pass


@dataclass
class Row:
    url: str
    title: str
    published_at: Optional[datetime]  # None, если Tavily не определил дату
    fetched_at: datetime
    source: str  # "global" или домен каталога

    @property
    def shown_at(self) -> datetime:
        return self.published_at or self.fetched_at


@dataclass
class Stage:
    label: str
    requests: int = 0
    received: int = 0
    added: int = 0
    error: Optional[str] = None


@dataclass
class SearchOutcome:
    rows: list[Row]
    stages: list[Stage]
    warnings: list[str]
    credits_estimate: int


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def format_dt(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")


def parse_published(value) -> Optional[datetime]:
    """'Tue, 11 Mar 2025 17:00:00 GMT' или ISO-8601 -> datetime (UTC).
    Дата, которую не удалось разобрать, считается отсутствующей."""
    if not value:
        return None
    text = str(value)
    try:
        dt = parsedate_to_datetime(text)
    except (TypeError, ValueError):
        try:
            dt = datetime.fromisoformat(text)
        except ValueError:
            return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def domain_of(url: str) -> str:
    """Домен для exclude_domains: без порта и без префикса www."""
    host = (urlparse(url).hostname or "").lower()
    return host[4:] if host.startswith("www.") else host


def resolve_catalogs(items: Iterable[str]) -> list[str]:
    out: list[str] = []
    for raw in items:
        name = raw.strip().lower()
        dom = CATALOGS.get(name, name)
        if not _DOMAIN_RE.match(dom):
            raise ValueError(f"Некорректный каталог или домен: {raw!r}")
        if dom not in out:
            out.append(dom)
    return out


def _error_text(resp) -> str:
    """Короткий текст ошибки: JSON-ошибка Tavily или сжатый HTML (CloudFront и т.п.)."""
    try:
        data = resp.json()
    except ValueError:
        data = None
    if isinstance(data, dict):
        detail = data.get("detail", data)
        if isinstance(detail, dict):
            detail = detail.get("error", detail)
        return str(detail)
    text = resp.text or ""
    if "cloudfront" in text.lower():
        return ("запрос заблокирован CloudFront до того, как дошёл до Tavily "
                "(обычно ограничение по региону или IP, а не проблема ключа или параметров)")
    title = re.search(r"<title>(.*?)</title>", text, re.I | re.S)
    short = title.group(1) if title else re.sub(r"<[^>]+>", " ", text)
    return " ".join(short.split())[:200] or "пустой ответ"


def request_page(query: str, api_key: str, depth: str,
                 include: Optional[list[str]] = None,
                 exclude: Optional[list[str]] = None,
                 max_results: int = RESULTS_PER_PAGE) -> list[dict]:
    body: dict = {
        "query": query,
        "search_depth": depth,            # basic: 1 кредит за запрос
        "max_results": max_results,
        "include_answer": False,
        "include_published_date": True,   # бета: может вернуть null
    }
    if include:
        body["include_domains"] = list(include)
    if exclude:
        body["exclude_domains"] = list(exclude)

    try:
        resp = requests.post(
            API_URL,
            json=body,
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=60,
        )
    except requests.RequestException as e:
        raise SearchError(f"Сетевая ошибка: {e}") from e

    if resp.status_code != 200:
        raise SearchError(f"Ошибка API ({resp.status_code}): {_error_text(resp)}")

    try:
        data = resp.json()
    except ValueError as e:
        raise SearchError("Ответ не является JSON") from e
    results = data.get("results") if isinstance(data, dict) else None
    if not isinstance(results, list):
        raise SearchError("В ответе нет массива results")
    return [r for r in results if isinstance(r, dict)]


class Collector:
    def __init__(self, keep_undated: bool) -> None:
        self.rows: list[Row] = []
        self.seen: set[str] = set()
        self.keep_undated = keep_undated

    def add(self, item: dict, url: str, label: str, fetched_at: datetime) -> str:
        """Возвращает 'added' | 'duplicate' | 'undated'."""
        if url in self.seen:
            return "duplicate"
        self.seen.add(url)
        published = parse_published(item.get("published_date"))
        if published is None and not self.keep_undated:
            return "undated"
        self.rows.append(Row(
            url=url,
            title=str(item.get("title") or "").strip(),
            published_at=published,
            fetched_at=fetched_at,
            source=label,
        ))
        return "added"


def run_global(query, api_key, depth, pages, limit, col, excluded, stage, warnings, log) -> None:
    for page in range(1, pages + 1):
        if len(excluded) >= EXCLUDE_LIMIT:
            log(f"[global] достигнут лимит exclude_domains ({EXCLUDE_LIMIT}), дальше искать нельзя.")
            break
        try:
            results = request_page(query, api_key, depth, exclude=excluded or None)
        except SearchError as e:
            if page == 1:
                raise
            # Не теряем уже собранное, если сбой случился на одной из следующих страниц
            warnings.append(f"global: страница {page} не получена ({e}); "
                            f"сохранено то, что уже собрано")
            break
        stage.requests += 1

        if not results:
            log(f"[global] страница {page}: результаты закончились.")
            break

        fetched_at = now_utc()
        new_domains = 0
        added_before = stage.added
        undated = 0
        for item in results:
            if limit and stage.added >= limit:
                break  # нужное количество набрано, лишнее отбрасываем
            url = str(item.get("url") or "").strip()
            if not url:
                continue
            stage.received += 1
            # Домен исключаем всегда, иначе следующий запрос вернёт те же сайты
            dom = domain_of(url)
            if dom and dom not in excluded:
                excluded.append(dom)
                new_domains += 1
            status = col.add(item, url, "global", fetched_at)
            if status == "added":
                stage.added += 1
            elif status == "undated":
                undated += 1
        progress = f" (всего {stage.added} из {limit})" if limit else ""
        log(f"[global] страница {page}: получено {len(results)}, "
            f"сохранено {stage.added - added_before}, отброшено без даты {undated}{progress}.")

        if limit and stage.added >= limit:
            break
        if new_domains == 0:
            log("[global] новых доменов нет, дальше искать бессмысленно.")
            break

    if limit and stage.added < limit:
        warnings.append(f"global: найдено {stage.added} из {limit} "
                        f"(результаты закончились или достигнут лимит запросов/доменов)")


def run_catalog(query, api_key, depth, domain, limit, col, stage, log) -> None:
    max_results = min(limit, RESULTS_PER_PAGE) if limit else RESULTS_PER_PAGE
    results = request_page(query, api_key, depth, include=[domain], max_results=max_results)
    stage.requests += 1
    fetched_at = now_utc()
    counts = {"added": 0, "duplicate": 0, "undated": 0}
    for item in results:
        url = str(item.get("url") or "").strip()
        if not url:
            continue
        stage.received += 1
        counts[col.add(item, url, domain, fetched_at)] += 1
    stage.added += counts["added"]
    log(f"[{domain}] получено {len(results)}, сохранено {counts['added']}, "
        f"дубликатов {counts['duplicate']}, отброшено без даты {counts['undated']}.")


def search(query: str, api_key: str, *, mode: str = "global",
           catalogs: Optional[list[str]] = None, pages: int = DEFAULT_PAGES,
           limit: Optional[int] = None, depth: str = "basic", keep_undated: bool = True,
           log: Optional[Callable[[str], None]] = None) -> SearchOutcome:
    """limit - сколько результатов нужно (глобальный этап делает столько запросов по 20,
    сколько потребуется, не более MAX_PAGES); без limit делается ровно `pages` запросов.
    Бросает ValueError при неверных параметрах и SearchError, если не удался ни один этап."""
    log = log or (lambda _msg: None)

    query = (query or "").strip()
    if not query:
        raise ValueError("Запрос не может быть пустым")
    if len(query) > MAX_QUERY_LENGTH:
        raise ValueError(f"Запрос длиннее {MAX_QUERY_LENGTH} символов")
    if mode not in MODES:
        raise ValueError(f"mode должен быть одним из: {', '.join(MODES)}")
    if depth not in DEPTHS:
        raise ValueError(f"depth должен быть одним из: {', '.join(DEPTHS)}")
    if not 1 <= pages <= MAX_PAGES:
        raise ValueError(f"--pages должно быть от 1 до {MAX_PAGES}")
    if limit is not None and not 1 <= limit <= MAX_RESULTS:
        raise ValueError(f"--num должно быть от 1 до {MAX_RESULTS}")

    domains: list[str] = []
    if mode != "global":
        domains = resolve_catalogs(catalogs if catalogs else list(CATALOGS))
        if limit and limit > RESULTS_PER_PAGE:
            log(f"Каталог отдаёт максимум {RESULTS_PER_PAGE} результатов за запрос "
                f"(у Tavily нет пагинации), поэтому с каждого каталога будет не больше "
                f"{RESULTS_PER_PAGE}.")

    plan: list[Optional[str]] = []  # None - глобальный этап
    if mode in ("global", "both"):
        plan.append(None)
    if mode in ("catalog", "both"):
        plan += domains

    global_pages = MAX_PAGES if limit else pages
    col = Collector(keep_undated)
    stages: list[Stage] = []
    warnings: list[str] = []
    succeeded = 0

    for domain in plan:
        stage = Stage(label=domain or "global")
        stages.append(stage)
        try:
            if domain is None:
                # в режиме both глобальный этап не должен возвращать сами каталоги
                excluded = list(domains) if mode == "both" else []
                run_global(query, api_key, depth, global_pages, limit, col, excluded,
                           stage, warnings, log)
            else:
                run_catalog(query, api_key, depth, domain, limit, col, stage, log)
            succeeded += 1
        except SearchError as e:
            stage.error = str(e)
            warnings.append(f"{stage.label}: {e}")

    if succeeded == 0:
        raise SearchError("\n".join(warnings))

    per_request = 2 if depth == "advanced" else 1
    credits = sum(s.requests for s in stages) * per_request
    return SearchOutcome(rows=col.rows, stages=stages, warnings=warnings,
                         credits_estimate=credits)


def _safe_cell(text: str) -> str:
    # Заголовки страниц приходят из интернета: не даём Excel выполнить их как формулу
    return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text


def save_csv(rows: list[Row], path: str, with_source: bool) -> None:
    # utf-8-sig, чтобы Excel корректно открыл кириллицу
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.writer(f, quoting=csv.QUOTE_ALL)
        header = ["URL", "Название сайта", "Дата и время"]
        if with_source:
            header.append("Источник")
        writer.writerow(header)
        for r in rows:
            line = [r.url, _safe_cell(r.title), format_dt(r.shown_at)]
            if with_source:
                line.append(r.source)
            writer.writerow(line)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Tavily Search -> таблица (запросы по 20 результатов)")
    parser.add_argument("query", help="поисковый запрос")
    parser.add_argument("-n", "--num", type=int, metavar="N",
                        help=f"сколько результатов нужно (1-{MAX_RESULTS}): глобальный поиск "
                             f"сам сделает нужное число запросов по 20; у каждого каталога "
                             f"максимум 20")
    parser.add_argument("-p", "--pages", type=int, metavar="P",
                        help=f"вместо -n: сделать ровно P запросов по 20 результатов "
                             f"(по умолчанию {DEFAULT_PAGES}, максимум {MAX_PAGES}); "
                             f"только для глобального поиска")
    parser.add_argument("-o", "--output", default="results.csv", help="файл для сохранения")
    parser.add_argument("-m", "--mode", choices=MODES, default="global",
                        help="global - весь веб, catalog - только каталоги, "
                             "both - глобальный (без каталогов), затем каталоги")
    parser.add_argument("-c", "--catalog", action="append", metavar="NAME",
                        help="каталог: zoon, 2gis или домен; можно повторять "
                             "(по умолчанию zoon и 2gis)")
    parser.add_argument("--depth", choices=DEPTHS, default="basic",
                        help="глубина поиска Tavily (advanced стоит 2 кредита за запрос)")
    parser.add_argument("--keep-undated", action=argparse.BooleanOptionalAction, default=True,
                        help="сохранять результаты без даты публикации "
                             "(--no-keep-undated: отбрасывать их)")
    args = parser.parse_args()
    if args.num is not None and args.pages is not None:
        parser.error("-n и -p нельзя использовать вместе")
    pages = args.pages if args.pages is not None else DEFAULT_PAGES

    api_key = os.environ.get("TAVILY_API_KEY")
    if not api_key:
        sys.exit("Задайте переменную окружения TAVILY_API_KEY")

    if args.mode in ("global", "both"):
        if args.num:
            need = -(-args.num // RESULTS_PER_PAGE)
            print(f"Нужно {args.num} результатов: ожидается ≈{need} запросов "
                  f"(максимум {MAX_PAGES}), 1 кредит за запрос.")
        else:
            print(f"Будет сделано до {pages} запросов (до {pages} кредитов).")
    try:
        outcome = search(args.query, api_key, mode=args.mode, catalogs=args.catalog,
                         pages=pages, limit=args.num, depth=args.depth,
                         keep_undated=args.keep_undated, log=print)
    except (ValueError, SearchError) as e:
        sys.exit(str(e))

    save_csv(outcome.rows, args.output, with_source=args.mode != "global")
    requests_sent = sum(s.requests for s in outcome.stages)
    print(f"Запросов к Tavily: {requests_sent} (≈{outcome.credits_estimate} кредитов).")
    print(f"Сохранено {len(outcome.rows)} строк в {args.output}")
    for w in outcome.warnings:
        print(f"Предупреждение: {w}", file=sys.stderr)


if __name__ == "__main__":
    main()