"""Реализация этапов пайплайна поверх DatabaseRepository (PostgreSQL).

Каждый этап независим и возобновляем:
1. discover  — сохраняет найденные сайты (Tavily или CSV) в таблицу sources.
2. fetch     — скачивает HTML для pending-источников снимка в raw_pages.
3. select    — прогоняет selector9 по raw_pages.raw_html → raw_pages.selected_html.
4. extract   — прогоняет parser.extractor по raw_pages.selected_html → extracted_pages.
5. normalize — прогоняет parser.normalizer порциями по extracted_pages → offers.
6. analyze   — считает статистики по БД (analytics.sql) и экспортирует результаты.
7. diff      — сравнивает два снимка в БД (new / changed / removed + недоступные).
"""

from __future__ import annotations

import csv
import json
import os
import time
import tracemalloc
from decimal import Decimal
from pathlib import Path
from typing import Any
from urllib.error import URLError
from urllib.parse import urlparse

import requests

from database.repository import DatabaseRepository
from parser.extractor import (
    DEFAULT_MODEL,
    DEFAULT_OLLAMA_URL,
    ContextLimitError,
    compute_content_hash,
    extract_from_html,
)
from parser.normalizer import (
    DEFAULT_RULES_PATH,
    load_rules,
    normalize_extracted_payload,
)
from parser.schemas import EXTRACTION_SCHEMA_VERSION, PARSER_VERSION
from sites_searcher.tavily_search_table import SearchError
from sites_searcher.tavily_search_table import search as tavily_search

DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


def _json_default(obj: Any) -> Any:
    if isinstance(obj, Decimal):
        return float(obj)
    if hasattr(obj, "isoformat"):
        return obj.isoformat()
    raise TypeError(f"Object of type {type(obj).__name__} is not JSON serializable")


def _company_name_from_url(url: str) -> str:
    host = (urlparse(url).hostname or url).lower()
    return host.removeprefix("www.")


def import_sources_from_tavily(
    repo: DatabaseRepository,
    *,
    query: str,
    city: str,
    pages: int = 3,
    keep_undated: bool = True,
    api_key: str | None = None,
    source_kind: str = "company_site",
    source_platform: str = "tavily",
) -> dict[str, Any]:
    """Ищет сайты через Tavily Search API и сохраняет их в таблицу sources."""
    key = api_key or os.environ.get("TAVILY_API_KEY")
    if not key:
        raise RuntimeError("Не задан TAVILY_API_KEY (в окружении или через аргумент api_key).")

    try:
        outcome = tavily_search(query, key, pages=pages, keep_undated=keep_undated)
    except SearchError as exc:
        repo.insert_scrape_error(
            url=f"tavily://search?q={query}",
            stage="fetch",
            error_message=str(exc),
        )
        raise

    rows = outcome.rows
    saved = 0
    for row in rows:
        url = (row.url or "").strip()
        if not url:
            continue
        title = (row.title or "").strip() or _company_name_from_url(url)
        repo.upsert_source(
            company_name=title,
            city=city,
            url=url,
            source_kind=source_kind,
            discovery_type="search",
            source_platform=source_platform,
            search_query=query,
        )
        saved += 1

    return {"query": query, "city": city, "found": len(rows), "saved": saved}


def import_sources_from_csv(
    repo: DatabaseRepository,
    csv_path: Path,
    *,
    city: str,
    discovery_type: str = "search",
    source_platform: str = "csv_import",
    source_kind: str = "company_site",
    search_query: str | None = None,
) -> dict[str, Any]:
    """Импортирует источники из CSV (формат tavily_search_table.py или колонки url/company_name)."""
    saved = 0
    skipped = 0
    with csv_path.open("r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            url = (row.get("URL") or row.get("url") or "").strip()
            if not url:
                skipped += 1
                continue
            company_name = (
                row.get("Название сайта")
                or row.get("company_name")
                or _company_name_from_url(url)
            ).strip()
            repo.upsert_source(
                company_name=company_name,
                company_group=(row.get("company_group") or "").strip() or None,
                city=(row.get("city") or city).strip(),
                url=url,
                source_kind=(row.get("source_kind") or source_kind).strip(),
                discovery_type=(row.get("discovery_type") or discovery_type).strip(),
                source_platform=(row.get("source_platform") or source_platform).strip(),
                search_query=(row.get("search_query") or search_query or "").strip() or None,
            )
            saved += 1

    return {"csv_path": str(csv_path), "saved": saved, "skipped": skipped}


def fetch_pending_raw_pages(
    repo: DatabaseRepository,
    *,
    snapshot_id: int,
    city: str | None = None,
    pause_sec: float = 1.0,
    timeout_sec: float = 20.0,
    limit: int | None = None,
    verbose: bool = True,
) -> dict[str, Any]:
    """Скачивает HTML для всех pending-источников снимка с паузами и логированием ошибок."""
    sources = repo.get_sources_pending_fetch(snapshot_id, city=city, limit=limit)

    fetched = 0
    unavailable = 0
    started = time.perf_counter()
    headers = {"User-Agent": DEFAULT_USER_AGENT}

    for idx, src in enumerate(sources, start=1):
        url = src["url"]
        source_id = src["id"]
        if verbose:
            print(f"[fetch {idx}/{len(sources)}] {url}", flush=True)

        try:
            resp = requests.get(url, headers=headers, timeout=timeout_sec)
            http_status = resp.status_code
            # Защита от mojibake: requests ставит ISO-8859-1 если сервер не прислал charset
            if (
                not resp.encoding or resp.encoding.lower() in ("iso-8859-1", "latin-1", "latin1")
            ) and resp.apparent_encoding:
                resp.encoding = resp.apparent_encoding
            if resp.ok and resp.text.strip():
                raw_html = resp.text
                repo.upsert_raw_page(
                    snapshot_id=snapshot_id,
                    source_id=source_id,
                    url=resp.url or url,
                    http_status=http_status,
                    is_available=True,
                    content_hash=compute_content_hash(raw_html),
                    raw_html=raw_html,
                )
                fetched += 1
            else:
                repo.upsert_raw_page(
                    snapshot_id=snapshot_id,
                    source_id=source_id,
                    url=url,
                    http_status=http_status,
                    is_available=False,
                )
                repo.insert_scrape_error(
                    snapshot_id=snapshot_id,
                    source_id=source_id,
                    url=url,
                    stage="fetch",
                    http_status=http_status,
                    error_message=f"HTTP {http_status} or empty body",
                )
                unavailable += 1
        except requests.RequestException as exc:
            repo.upsert_raw_page(
                snapshot_id=snapshot_id,
                source_id=source_id,
                url=url,
                http_status=None,
                is_available=False,
            )
            repo.insert_scrape_error(
                snapshot_id=snapshot_id,
                source_id=source_id,
                url=url,
                stage="fetch",
                http_status=None,
                error_message=str(exc),
            )
            unavailable += 1

        repo.conn.commit()
        if pause_sec > 0 and idx < len(sources):
            time.sleep(pause_sec)

    return {
        "snapshot_id": snapshot_id,
        "pending": len(sources),
        "fetched": fetched,
        "unavailable": unavailable,
        "elapsed_sec": round(time.perf_counter() - started, 3),
    }


def _select_html_with_selector9(
    raw_html: str,
    *,
    model: str | None = None,
    batch_size: int = 1,
    batch_chars: int = 12000,
    num_ctx: int = 4096,
    threshold: float = 0.5,
) -> tuple[str, dict[str, Any]]:
    """Запускает selector_9_1 на строке HTML и возвращает (selected_html, selector_meta)."""
    from selector.selector_9_1 import select_html_with_meta

    return select_html_with_meta(
        raw_html,
        model=model,
        batch_size=batch_size,
        batch_chars=batch_chars,
        num_ctx=num_ctx,
        threshold=threshold,
        skip_protected=True,
    )


def select_pending_raw_pages(
    repo: DatabaseRepository,
    *,
    snapshot_id: int,
    selector_version: str = "v9",
    model: str | None = None,
    batch_size: int = 1,
    threshold: float = 0.5,
    pause_sec: float = 0.0,
    limit: int | None = None,
    verbose: bool = True,
) -> dict[str, Any]:
    """Прогоняет selector9 для всех pending-страниц снимка и сохраняет selected_html в raw_pages."""
    pages = repo.get_pages_pending_select(
        snapshot_id,
        selector_version=selector_version,
        limit=limit,
    )

    processed = 0
    failed = 0
    started = time.perf_counter()

    for idx, page in enumerate(pages, start=1):
        if verbose:
            print(f"[select {idx}/{len(pages)}] raw_page_id={page['id']} {page['url']}", flush=True)
        try:
            selected_html, meta = _select_html_with_selector9(
                page["raw_html"],
                model=model,
                batch_size=batch_size,
                threshold=threshold,
            )
            repo.save_selected_html(
                raw_page_id=page["id"],
                selected_html=selected_html,
                selector_version=selector_version,
                selector_meta=meta,
            )
            processed += 1
        except (OSError, ValueError, TypeError, KeyError, RuntimeError) as exc:
            repo.insert_scrape_error(
                snapshot_id=snapshot_id,
                source_id=page["source_id"],
                url=page["url"],
                stage="select",
                error_message=str(exc),
            )
            failed += 1

        repo.conn.commit()
        if pause_sec > 0 and idx < len(pages):
            time.sleep(pause_sec)

    return {
        "snapshot_id": snapshot_id,
        "pending": len(pages),
        "processed": processed,
        "failed": failed,
        "elapsed_sec": round(time.perf_counter() - started, 3),
    }


def extract_pending_pages(
    repo: DatabaseRepository,
    *,
    snapshot_id: int,
    model: str = DEFAULT_MODEL,
    ollama_url: str = DEFAULT_OLLAMA_URL,
    parser_version: str = PARSER_VERSION,
    pause_sec: float = 0.0,
    limit: int | None = None,
    verbose: bool = True,
) -> dict[str, Any]:
    """Извлекает сырые услуги и условия из selected_html в таблицу extracted_pages."""
    pages = repo.get_pages_pending_extract(
        snapshot_id,
        parser_version=parser_version,
        llm_model=model,
        limit=limit,
    )

    processed = 0
    reused_cached = 0
    failed = 0
    started = time.perf_counter()

    for idx, page in enumerate(pages, start=1):
        if verbose:
            print(f"[extract {idx}/{len(pages)}] raw_page_id={page['id']} {page['url']}", flush=True)
        try:
            # Частичный пересчёт: если HTML-хеш не изменился с прошлого снимка — переиспользуем JSON без LLM
            page_hash = page.get("content_hash")
            cached = (
                repo.get_cached_extracted_page(
                    source_id=page["source_id"],
                    content_hash=page_hash,
                    parser_version=parser_version,
                    llm_model=model,
                )
                if page_hash
                else None
            )
            if cached is not None:
                repo.upsert_extracted_page(
                    raw_page_id=page["id"],
                    source_id=page["source_id"],
                    snapshot_id=snapshot_id,
                    items=cached["items"],
                    page_conditions=cached.get("page_conditions") or {},
                    page_currency=cached.get("page_currency", "RUB"),
                    parser_version=cached.get("parser_version", parser_version),
                    schema_version=cached.get("schema_version", EXTRACTION_SCHEMA_VERSION),
                    llm_model=cached.get("llm_model", model),
                    content_hash=page_hash,
                )
                processed += 1
                reused_cached += 1
                repo.conn.commit()
                continue

            extracted = extract_from_html(
                page["selected_html"],
                source_file=f"raw_page_{page['id']}.html",
                source_url=page["url"],
                model=model,
                ollama_url=ollama_url,
                verbose=verbose,
            )
            repo.upsert_extracted_page(
                raw_page_id=page["id"],
                source_id=page["source_id"],
                snapshot_id=snapshot_id,
                items=extracted["items"],
                page_conditions=extracted.get("page_conditions") or {},
                page_currency=extracted.get("page_currency", "RUB"),
                parser_version=extracted.get("parser_version", parser_version),
                schema_version=extracted.get("extraction_schema_version", EXTRACTION_SCHEMA_VERSION),
                llm_model=extracted.get("llm_model", model),
                content_hash=page.get("content_hash") or extracted.get("content_hash"),
            )
            processed += 1
        except (ContextLimitError, URLError) as exc:
            repo.insert_scrape_error(
                snapshot_id=snapshot_id,
                source_id=page["source_id"],
                url=page["url"],
                stage="llm_parse",
                error_message=str(exc),
            )
            failed += 1
        except (OSError, ValueError, TypeError, KeyError) as exc:
            repo.insert_scrape_error(
                snapshot_id=snapshot_id,
                source_id=page["source_id"],
                url=page["url"],
                stage="extract",
                error_message=str(exc),
            )
            failed += 1

        repo.conn.commit()
        if pause_sec > 0 and idx < len(pages):
            time.sleep(pause_sec)

    return {
        "snapshot_id": snapshot_id,
        "pending": len(pages),
        "processed": processed,
        "reused_cached": reused_cached,
        "failed": failed,
        "elapsed_sec": round(time.perf_counter() - started, 3),
    }


def normalize_snapshot_offers(
    repo: DatabaseRepository,
    *,
    snapshot_id: int,
    rules_path: Path = DEFAULT_RULES_PATH,
    chunk_size: int = 50,
    replace_existing: bool = True,
) -> dict[str, Any]:
    """Пересчитывает offers из extracted_pages порциями в одной транзакции."""
    if chunk_size < 1:
        raise ValueError("chunk_size должен быть >= 1")

    rules = load_rules(rules_path)
    rule_version = rules["rule_version"]
    ops_map = repo.get_operations_map()

    tracemalloc.start()
    started = time.perf_counter()

    deleted = 0
    pages_processed = 0
    pages_skipped = 0
    offers_inserted = 0
    failed = 0

    try:
        if replace_existing:
            deleted = repo.delete_offers_by_snapshot_and_rule(snapshot_id, rule_version)
            existing_ep_ids: set[int] = set()
        else:
            existing_ep_ids = repo.get_normalized_extracted_page_ids(snapshot_id, rule_version)

        for batch in repo.iter_extracted_pages(snapshot_id, chunk_size=chunk_size):
            batch_offers: list[dict[str, Any]] = []
            for ep in batch:
                if ep["id"] in existing_ep_ids:
                    pages_skipped += 1
                    continue
                payload = {
                    "source_file": f"raw_page_{ep['raw_page_id']}.html",
                    "source_url": ep["url"],
                    "source_meta": {
                        "company_name": ep["company_name"],
                        "company_group": ep["company_group"],
                        "city": ep["city"],
                    },
                    "llm_model": ep["llm_model"],
                    "page_currency": ep["page_currency"],
                    "page_conditions": ep["page_conditions"],
                    "items": ep["items"],
                }
                try:
                    normalized = normalize_extracted_payload(payload, rules=rules)
                except (ValueError, TypeError) as exc:
                    repo.insert_scrape_error(
                        snapshot_id=snapshot_id,
                        source_id=ep["source_id"],
                        url=ep["url"],
                        stage="normalize",
                        error_message=str(exc),
                    )
                    failed += 1
                    continue

                for offer in normalized:
                    sec = offer.get("security_flags") or {}
                    if sec.get("injection_suspect") or sec.get("price_grounded") is False:
                        continue
                    op_code = offer.get("operation_code")
                    batch_offers.append(
                        {
                            **offer,
                            "snapshot_id": snapshot_id,
                            "source_id": ep["source_id"],
                            "raw_page_id": ep["raw_page_id"],
                            "extracted_page_id": ep["id"],
                            "operation_id": ops_map.get(op_code) if op_code else None,
                        }
                    )
                pages_processed += 1

            if batch_offers:
                offers_inserted += repo.insert_offers_batch(batch_offers)

        # Один атомарный commit: при сбое между порциями снимок откатывается целиком.
        repo.conn.commit()
    except Exception:
        repo.conn.rollback()
        raise
    finally:
        _, peak_bytes = tracemalloc.get_traced_memory()
        tracemalloc.stop()

    elapsed_sec = round(time.perf_counter() - started, 4)

    return {
        "snapshot_id": snapshot_id,
        "rule_version": rule_version,
        "chunk_size": chunk_size,
        "deleted_previous": deleted,
        "pages_processed": pages_processed,
        "pages_skipped": pages_skipped,
        "offers_inserted": offers_inserted,
        "failed": failed,
        "elapsed_sec": elapsed_sec,
        "peak_memory_kb": round(peak_bytes / 1024, 2),
    }


def build_snapshot_analytics(
    repo: DatabaseRepository,
    *,
    snapshot_id: int,
    rule_version: str = "v1",
    output_dir: Path | None = None,
) -> dict[str, Any]:
    """Собирает все метрики из analytics.sql и опционально сохраняет отчёт и CSV-экспорт."""
    report = {
        "snapshot_id": snapshot_id,
        "rule_version": rule_version,
        "stats_exact_by_operation": repo.stats_exact_by_operation(snapshot_id, rule_version),
        "stats_from_by_operation": repo.stats_from_by_operation(snapshot_id, rule_version),
        "stats_by_company_median": repo.stats_by_company_median(snapshot_id, rule_version),
        "stats_raw_vs_cleaned": repo.stats_raw_vs_cleaned(snapshot_id, rule_version),
        "price_type_breakdown": repo.price_type_breakdown(snapshot_id, rule_version),
        "price_type_breakdown_target_ops": repo.price_type_breakdown_target_ops(
            snapshot_id, rule_version
        ),
        "conditions_completeness": repo.conditions_completeness(snapshot_id, rule_version),
        "error_summary": repo.get_error_summary(snapshot_id),
        "unavailable_pages": repo.get_unavailable_pages(snapshot_id),
    }

    if output_dir is not None:
        output_dir.mkdir(parents=True, exist_ok=True)
        report_path = output_dir / f"analytics_snap{snapshot_id}_{rule_version}.json"
        report_path.write_text(
            json.dumps(report, ensure_ascii=False, indent=2, default=_json_default),
            encoding="utf-8",
        )

        offers = repo.export_offers(snapshot_id, rule_version)
        if offers:
            csv_path = output_dir / f"offers_snap{snapshot_id}_{rule_version}.csv"
            fieldnames = list(offers[0].keys())
            with csv_path.open("w", encoding="utf-8-sig", newline="") as f:
                writer = csv.DictWriter(f, fieldnames=fieldnames)
                writer.writeheader()
                for row in offers:
                    serializable = {
                        k: (
                            json.dumps(v, ensure_ascii=False)
                            if isinstance(v, (dict, list))
                            else _json_default(v)
                            if isinstance(v, Decimal) or hasattr(v, "isoformat")
                            else v
                        )
                        for k, v in row.items()
                    }
                    writer.writerow(serializable)

    return report


def compare_snapshots(
    repo: DatabaseRepository,
    *,
    old_snapshot_id: int,
    new_snapshot_id: int,
    rule_version: str = "v1",
    output_path: Path | None = None,
) -> dict[str, Any]:
    """Сравнивает два снимка в БД и выделяет new / changed / removed + недоступные страницы."""
    changes = repo.diff_snapshots(old_snapshot_id, new_snapshot_id, rule_version)
    unavailable = repo.get_unavailable_pages(new_snapshot_id)

    summary = {
        "new": sum(1 for c in changes if c["change_type"] == "new"),
        "changed": sum(1 for c in changes if c["change_type"] == "changed"),
        "removed": sum(1 for c in changes if c["change_type"] == "removed"),
        "unavailable": sum(1 for c in changes if c["change_type"] == "unavailable"),
        "unavailable_pages": len(unavailable),
    }
    result = {
        "old_snapshot_id": old_snapshot_id,
        "new_snapshot_id": new_snapshot_id,
        "rule_version": rule_version,
        "summary": summary,
        "changes": changes,
        "unavailable_pages": unavailable,
    }

    if output_path is not None:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(
            json.dumps(result, ensure_ascii=False, indent=2, default=_json_default),
            encoding="utf-8",
        )

    return result


def run_full_pipeline(
    repo: DatabaseRepository,
    *,
    snapshot_name: str,
    description: str | None = None,
    city: str | None = None,
    queries: list[str] | None = None,
    csv_path: Path | None = None,
    tavily_pages: int = 3,
    keep_undated: bool = True,
    fetch_pause_sec: float = 1.0,
    fetch_timeout_sec: float = 20.0,
    selector_version: str = "v9",
    selector_model: str | None = None,
    selector_batch_size: int = 1,
    selector_threshold: float = 0.5,
    selector_pause_sec: float = 0.0,
    extract_model: str = DEFAULT_MODEL,
    ollama_url: str = DEFAULT_OLLAMA_URL,
    extract_pause_sec: float = 0.0,
    rules_path: Path = DEFAULT_RULES_PATH,
    chunk_size: int = 50,
    replace_existing: bool = True,
    limit: int | None = None,
    output_dir: Path | None = None,
    diff_with_snapshot_id: int | None = None,
    diff_output_path: Path | None = None,
    verbose: bool = True,
) -> dict[str, Any]:
    """Запускает полный сквозной цикл пайплайна для одного снимка за один вызов."""
    started = time.perf_counter()
    snapshot = repo.create_snapshot(snapshot_name, description)
    repo.conn.commit()
    snapshot_id = int(snapshot["id"])

    summary: dict[str, Any] = {
        "snapshot": snapshot,
        "discover": [],
    }

    try:
        if csv_path is not None:
            if not city:
                raise ValueError("Для --csv нужно указать --city.")
            summary["discover"].append(
                import_sources_from_csv(repo, csv_path, city=city)
            )
            repo.conn.commit()

        for query in queries or []:
            if not city:
                raise ValueError("Для --query нужно указать --city.")
            summary["discover"].append(
                import_sources_from_tavily(
                    repo,
                    query=query,
                    city=city,
                    pages=tavily_pages,
                    keep_undated=keep_undated,
                )
            )
            repo.conn.commit()

        summary["fetch"] = fetch_pending_raw_pages(
            repo,
            snapshot_id=snapshot_id,
            city=city,
            pause_sec=fetch_pause_sec,
            timeout_sec=fetch_timeout_sec,
            limit=limit,
            verbose=verbose,
        )
        summary["select"] = select_pending_raw_pages(
            repo,
            snapshot_id=snapshot_id,
            selector_version=selector_version,
            model=selector_model,
            batch_size=selector_batch_size,
            threshold=selector_threshold,
            pause_sec=selector_pause_sec,
            limit=limit,
            verbose=verbose,
        )
        summary["extract"] = extract_pending_pages(
            repo,
            snapshot_id=snapshot_id,
            model=extract_model,
            ollama_url=ollama_url,
            pause_sec=extract_pause_sec,
            limit=limit,
            verbose=verbose,
        )
        normalize_result = normalize_snapshot_offers(
            repo,
            snapshot_id=snapshot_id,
            rules_path=rules_path,
            chunk_size=chunk_size,
            replace_existing=replace_existing,
        )
        summary["normalize"] = normalize_result

        finished = repo.finish_snapshot(snapshot_id, status="completed")
        repo.conn.commit()
        if finished is not None:
            summary["snapshot"] = finished

        rule_version = normalize_result["rule_version"]
        summary["analyze"] = build_snapshot_analytics(
            repo,
            snapshot_id=snapshot_id,
            rule_version=rule_version,
            output_dir=output_dir,
        )

        if diff_with_snapshot_id is not None:
            summary["diff"] = compare_snapshots(
                repo,
                old_snapshot_id=diff_with_snapshot_id,
                new_snapshot_id=snapshot_id,
                rule_version=rule_version,
                output_path=diff_output_path,
            )
    except Exception:
        repo.finish_snapshot(snapshot_id, status="failed")
        repo.conn.commit()
        raise

    summary["total_elapsed_sec"] = round(time.perf_counter() - started, 3)
    return summary
