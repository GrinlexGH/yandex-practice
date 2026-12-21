"""CLI-оркестратор пайплайна с хранением всех этапов в PostgreSQL"""

from __future__ import annotations

import argparse
from decimal import Decimal
import json
from pathlib import Path
from typing import Any

from database import DatabaseRepository, get_connection
from parser.extractor import DEFAULT_MODEL, DEFAULT_OLLAMA_URL
from parser.normalizer import DEFAULT_RULES_PATH
from pipeline.stages import (
    build_snapshot_analytics,
    compare_snapshots,
    extract_pending_pages,
    fetch_pending_raw_pages,
    import_sources_from_csv,
    import_sources_from_tavily,
    normalize_snapshot_offers,
    select_pending_raw_pages,
)


def _json_default(obj: Any) -> Any:
    if isinstance(obj, Decimal):
        return float(obj)
    if hasattr(obj, "isoformat"):
        return obj.isoformat()
    raise TypeError(f"Object of type {type(obj).__name__} is not JSON serializable")


def _resolve_snapshot_id(repo: DatabaseRepository, name_or_id: str) -> int:
    if name_or_id.isdigit():
        return int(name_or_id)
    snap = repo.get_snapshot_by_name(name_or_id)
    if snap is None:
        raise SystemExit(f"Снимок '{name_or_id}' не найден. Создайте его через `snapshot create {name_or_id}`.")
    return int(snap["id"])


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Оркестратор пайплайна прайсов (PostgreSQL)")
    sub = parser.add_subparsers(dest="command", required=True)

    # snapshot
    p_snap = sub.add_parser("snapshot", help="Управление снимками (create / finish / list)")
    snap_sub = p_snap.add_subparsers(dest="snap_cmd", required=True)
    p_sc = snap_sub.add_parser("create", help="Создать или перезапустить снимок")
    p_sc.add_argument("name", help="Уникальное имя снимка, например snap_1")
    p_sc.add_argument("--description", default=None)
    p_sf = snap_sub.add_parser("finish", help="Завершить снимок")
    p_sf.add_argument("snapshot", help="Имя или ID снимка")
    p_sf.add_argument("--status", choices=["completed", "failed"], default="completed")
    snap_sub.add_parser("list", help="Показать список снимков")

    # discover-tavily
    p_dt = sub.add_parser("discover-tavily", help="Поиск сайтов через Tavily → sources")
    p_dt.add_argument("query", help="Поисковый запрос")
    p_dt.add_argument("--city", required=True, help="Город")
    p_dt.add_argument("-p", "--pages", type=int, default=3)
    p_dt.add_argument("--keep-undated", action=argparse.BooleanOptionalAction, default=True)

    # discover-csv
    p_dc = sub.add_parser("discover-csv", help="Импорт сайтов из CSV → sources")
    p_dc.add_argument("csv_path", type=Path, help="Путь к CSV-файлу")
    p_dc.add_argument("--city", required=True, help="Город по умолчанию")
    p_dc.add_argument("--discovery-type", choices=["catalog", "search", "direct"], default="search")
    p_dc.add_argument("--platform", default="csv_import")
    p_dc.add_argument("--query", default=None)

    # fetch
    p_f = sub.add_parser("fetch", help="Загрузка HTML для pending-источников → raw_pages")
    p_f.add_argument("--snapshot", required=True, help="Имя или ID снимка")
    p_f.add_argument("--city", default=None)
    p_f.add_argument("--pause", type=float, default=1.0)
    p_f.add_argument("--timeout", type=float, default=20.0)
    p_f.add_argument("--limit", type=int, default=None)

    # select
    p_s = sub.add_parser("select", help="Очистка HTML через selector9 → raw_pages.selected_html")
    p_s.add_argument("--snapshot", required=True, help="Имя или ID снимка")
    p_s.add_argument("--selector-version", default="v9")
    p_s.add_argument("--model", default=None)
    p_s.add_argument("--batch-size", type=int, default=1)
    p_s.add_argument("--threshold", type=float, default=0.5)
    p_s.add_argument("--pause", type=float, default=0.0)
    p_s.add_argument("--limit", type=int, default=None)

    # extract
    p_e = sub.add_parser("extract", help="Извлечение строк через parser.extractor → extracted_pages")
    p_e.add_argument("--snapshot", required=True, help="Имя или ID снимка")
    p_e.add_argument("--model", default=DEFAULT_MODEL)
    p_e.add_argument("--ollama-url", default=DEFAULT_OLLAMA_URL)
    p_e.add_argument("--pause", type=float, default=0.0)
    p_e.add_argument("--limit", type=int, default=None)

    # normalize
    p_n = sub.add_parser("normalize", help="Нормализация из extracted_pages → offers (без LLM)")
    p_n.add_argument("--snapshot", required=True, help="Имя или ID снимка")
    p_n.add_argument("--rules", type=Path, default=DEFAULT_RULES_PATH)
    p_n.add_argument("--chunk-size", type=int, default=50)
    p_n.add_argument("--no-replace", action="store_true", help="Не удалять старые offers этого снимка/правил")

    # analyze
    p_a = sub.add_parser("analyze", help="Расчёт статистик по БД и экспорт")
    p_a.add_argument("--snapshot", required=True, help="Имя или ID снимка")
    p_a.add_argument("--rule-version", default="v1")
    p_a.add_argument("--out", type=Path, default=None, help="Папка для JSON-отчёта и CSV offers")

    # diff
    p_d = sub.add_parser("diff", help="Сравнение двух снимков в БД")
    p_d.add_argument("--old", required=True, help="Имя или ID старого снимка")
    p_d.add_argument("--new", required=True, help="Имя или ID нового снимка")
    p_d.add_argument("--rule-version", default="v1")
    p_d.add_argument("-o", "--output", type=Path, default=None)

    return parser


def main(argv: list[str] | None = None) -> None:
    args = build_parser().parse_args(argv)

    with get_connection() as conn:
        repo = DatabaseRepository(conn)

        if args.command == "snapshot":
            if args.snap_cmd == "create":
                result: Any = repo.create_snapshot(args.name, args.description)
            elif args.snap_cmd == "finish":
                sid = _resolve_snapshot_id(repo, args.snapshot)
                result = repo.finish_snapshot(sid, status=args.status)
            else:
                result = repo.list_snapshots()
        elif args.command == "discover-tavily":
            result = import_sources_from_tavily(
                repo,
                query=args.query,
                city=args.city,
                pages=args.pages,
                keep_undated=args.keep_undated,
            )
        elif args.command == "discover-csv":
            result = import_sources_from_csv(
                repo,
                args.csv_path,
                city=args.city,
                discovery_type=args.discovery_type,
                source_platform=args.platform,
                search_query=args.query,
            )
        elif args.command == "fetch":
            sid = _resolve_snapshot_id(repo, args.snapshot)
            result = fetch_pending_raw_pages(
                repo,
                snapshot_id=sid,
                city=args.city,
                pause_sec=args.pause,
                timeout_sec=args.timeout,
                limit=args.limit,
            )
        elif args.command == "select":
            sid = _resolve_snapshot_id(repo, args.snapshot)
            result = select_pending_raw_pages(
                repo,
                snapshot_id=sid,
                selector_version=args.selector_version,
                model=args.model,
                batch_size=args.batch_size,
                threshold=args.threshold,
                pause_sec=args.pause,
                limit=args.limit,
            )
        elif args.command == "extract":
            sid = _resolve_snapshot_id(repo, args.snapshot)
            result = extract_pending_pages(
                repo,
                snapshot_id=sid,
                model=args.model,
                ollama_url=args.ollama_url,
                pause_sec=args.pause,
                limit=args.limit,
            )
        elif args.command == "normalize":
            sid = _resolve_snapshot_id(repo, args.snapshot)
            result = normalize_snapshot_offers(
                repo,
                snapshot_id=sid,
                rules_path=args.rules,
                chunk_size=args.chunk_size,
                replace_existing=not args.no_replace,
            )
        elif args.command == "analyze":
            sid = _resolve_snapshot_id(repo, args.snapshot)
            result = build_snapshot_analytics(
                repo,
                snapshot_id=sid,
                rule_version=args.rule_version,
                output_dir=args.out,
            )
        elif args.command == "diff":
            old_id = _resolve_snapshot_id(repo, args.old)
            new_id = _resolve_snapshot_id(repo, args.new)
            result = compare_snapshots(
                repo,
                old_snapshot_id=old_id,
                new_snapshot_id=new_id,
                rule_version=args.rule_version,
                output_path=args.output,
            )
        else:
            raise SystemExit(f"Неизвестная команда: {args.command}")

    print(json.dumps(result, ensure_ascii=False, indent=2, default=_json_default))


if __name__ == "__main__":
    main()
