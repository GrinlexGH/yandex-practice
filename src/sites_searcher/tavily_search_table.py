from __future__ import annotations

import argparse
import csv
import os
import sys
from datetime import datetime, timezone
from urllib.parse import urlparse

import requests

API_URL = "https://api.tavily.com/search"
RESULTS_PER_PAGE = 20  # максимум max_results в Tavily


class SearchError(Exception):
    pass


def now_utc() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")


def domain_of(url: str) -> str:
    """Домен для exclude_domains: без порта и без префикса www."""
    host = (urlparse(url).hostname or "").lower()
    return host[4:] if host.startswith("www.") else host


def request_page(query: str, api_key: str, exclude: list[str]) -> list[dict]:
    body = {
        "query": query,
        "search_depth": "basic",          # 1 кредит за запрос
        "max_results": RESULTS_PER_PAGE,
        "include_published_date": True,   # бета: может вернуть null
    }
    if exclude:
        body["exclude_domains"] = exclude

    try:
        resp = requests.post(
            API_URL,
            json=body,
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=60,
        )
    except requests.RequestException as e:
        raise SearchError(f"Сетевая ошибка: {e}")

    if resp.status_code != 200:
        try:
            detail = resp.json().get("detail", resp.text)
            msg = detail.get("error", detail) if isinstance(detail, dict) else detail
        except ValueError:
            msg = resp.text
        raise SearchError(f"Ошибка API ({resp.status_code}): {msg}")

    try:
        return resp.json().get("results", [])
    except ValueError:
        raise SearchError("Ответ не является JSON")


def search(query: str, pages: int, api_key: str, keep_undated: bool) -> list[dict]:
    rows: list[dict] = []
    seen_urls: set[str] = set()
    excluded: list[str] = []   # домены ВСЕХ найденных результатов, в том числе отброшенных
    requests_sent = 0

    for page in range(1, pages + 1):
        try:
            results = request_page(query, api_key, excluded)
        except SearchError as e:
            if page == 1:
                raise
            # Не теряем уже собранное, если сбой случился на одной из следующих страниц
            print(f"Предупреждение: страница {page} не получена ({e}). "
                  f"Сохраняю то, что уже собрано.", file=sys.stderr)
            break
        requests_sent += 1

        if not results:
            print(f"Страница {page}: результаты закончились.")
            break

        fetched_at = now_utc()
        new_domains = 0
        kept = dropped = 0
        for item in results:
            url = (item.get("url") or "").strip()
            if not url:
                continue

            # Домен исключаем всегда, иначе следующий запрос вернёт те же сайты
            dom = domain_of(url)
            if dom and dom not in excluded:
                excluded.append(dom)
                new_domains += 1

            if url in seen_urls:
                continue
            seen_urls.add(url)

            published = item.get("published_date")
            if not published and not keep_undated:
                dropped += 1
                continue
            rows.append({
                "URL": url,
                "Название сайта": (item.get("title") or "").strip(),
                "Дата и время": published or fetched_at,
            })
            kept += 1

        print(f"Страница {page}: получено {len(results)}, сохранено {kept}, "
              f"отброшено без даты {dropped}.")

        if new_domains == 0:
            print("Новых доменов нет, дальше искать бессмысленно.")
            break

    print(f"Запросов к Tavily: {requests_sent} (≈{requests_sent} кредитов при basic-поиске).")
    return rows


def save_csv(rows: list[dict], path: str) -> None:
    # utf-8-sig, чтобы Excel корректно открыл кириллицу
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=["URL", "Название сайта", "Дата и время"],
                                quoting=csv.QUOTE_ALL)
        writer.writeheader()
        writer.writerows(rows)


def main() -> None:
    parser = argparse.ArgumentParser(description="Tavily Search -> таблица (по 20 результатов на страницу)")
    parser.add_argument("query", help="поисковый запрос")
    parser.add_argument("-p", "--pages", type=int, default=3,
                        help="сколько страниц по 20 результатов запросить (по умолчанию 3)")
    parser.add_argument("-o", "--output", default="results.csv", help="файл для сохранения")
    parser.add_argument("--keep-undated", action=argparse.BooleanOptionalAction, default=True,
                        help="сохранять результаты без даты публикации "
                             "(--no-keep-undated: отбрасывать их)")
    args = parser.parse_args()
    if args.pages <= 0:
        sys.exit("--pages должно быть больше нуля")

    api_key = os.environ.get("TAVILY_API_KEY")
    if not api_key:
        sys.exit("Задайте переменную окружения TAVILY_API_KEY")

    print(f"Будет сделано до {args.pages} запросов (до {args.pages} кредитов).")
    try:
        rows = search(args.query, args.pages, api_key, args.keep_undated)
    except SearchError as e:
        sys.exit(str(e))

    save_csv(rows, args.output)
    print(f"Сохранено {len(rows)} строк в {args.output}")


if __name__ == "__main__":
    main()
