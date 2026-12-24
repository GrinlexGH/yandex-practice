"""Selecter 9.0 — независимая классификация групп через logprobs, Ollama/Qwen.
Самостоятельный скрипт. Требуется lxml (pip install lxml).
"""
import argparse
import hashlib
import json
from collections import Counter
from pathlib import Path

from lxml import html
from lxml.etree import LxmlError

from .classification import THRESHOLD, classify, model_decision
from .grouping import make_groups
from .html_cleanup import clean_technical
from .html_rows import prepare_rows
from .html_selection import apply_groups, ensure_utf8_charset
from .ollama_client import (
    CONTEXT_SIZE,
    KEEP_ALIVE,
    RESPONSE_TOKENS,
    SAMPLING,
    TOP_LOGPROBS,
)
from .prompts import (
    BATCH_CHARS,
    INSTRUCTION,
    build_prompt,
    local_id_map,
    make_batches,
    max_prompt_chars,
    render_tree,
    single_prompt,
)
from .protection import disable_price_protection
from .selection_report import cache_stats, save_report, validate_replay

MODEL = "qwen3.5:4b-q4_K_M"
BATCH_IDS = 1


def _select_document(document, rows, groups, report, threshold):
    probabilities = report['probabilities']
    model_decisions = {}
    final_decisions = {}
    for group in groups:
        result = probabilities[group.id]
        decision = model_decision(result['p_keep'], threshold)
        final_decision = bool(group.protection) or decision is not False
        result['model_decision'] = decision
        result['final_decision'] = final_decision
        model_decisions[group.id] = decision
        final_decisions[group.id] = final_decision

    requests = report['requests']
    for entry in requests:
        entry['decisions'] = {gid: model_decisions[gid] for gid in entry['ids']}

    rejected = apply_groups(document, rows, groups, model_decisions)
    ensure_utf8_charset(document)
    selected_html = html.tostring(document, encoding='utf-8', method='html', doctype='<!DOCTYPE html>')
    return selected_html, model_decisions, final_decisions, rejected


def finish(document, rows, groups, report, source, output, report_path, threshold):
    selected_html, model_decisions, final_decisions, rejected = _select_document(
        document, rows, groups, report, threshold
    )
    output.write_bytes(selected_html)

    report['settings']['threshold'] = threshold
    report.update(
        status='complete',
        groups=[vars(g) for g in groups],
        model_decisions=model_decisions,
        decisions=final_decisions,
        remove_groups=[group.id for group in rejected],
        remove=sorted(number for group in rejected for number in group.members),
    )

    probabilities = report['probabilities']
    requests = report['requests']
    stats = report['stats']
    stats.update(
        protected=sum(bool(group.protection) for group in groups),
        protection_reasons=dict(Counter(group.protection for group in groups if group.protection)),
        removed_groups=len(rejected),
        kept_groups=len(groups) - len(rejected),
        protection_overrides=sum(
            group.protection != '' and model_decisions[group.id] is False for group in groups
        ),
        selected_for_removal_candidate_rows=len(report['remove']),
        actual_requests=len(requests),
        invalid_requests=sum('error' in entry for entry in requests),
        fallback_kept=sum('fallback_keep' in entry for entry in requests),
        score_status=dict(Counter(result['score_status'] for result in probabilities.values())),
        prompt_tokens=sum(entry.get('prompt_tokens') or 0 for entry in requests),
        response_tokens=sum(entry.get('response_tokens') or 0 for entry in requests),
        total_duration_ns=sum(entry.get('total_duration_ns') or 0 for entry in requests),
        original_bytes=source.stat().st_size,
        selected_bytes=output.stat().st_size,
        **cache_stats(requests),
    )
    for field in ('load_duration_ns', 'prompt_eval_duration_ns', 'eval_duration_ns'):
        values = [entry.get(field) for entry in requests]
        stats[field] = sum(values) if all(value is not None for value in values) else None

    save_report(report_path, report)
    print(json.dumps(stats, ensure_ascii=False, indent=2), flush=True)
    if stats['fallback_kept']:
        print('Внимание: для части групп logprobs неполные или отсутствуют; эти группы сохранены.', flush=True)


def parse_arguments():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('input_file', type=Path)
    parser.add_argument('--model', default=None, help=f'Модель (по умолчанию {MODEL})')
    parser.add_argument('--batch-size', type=int, default=None,
                        help=f'Максимум групп в общем контексте (1–64, по умолчанию {BATCH_IDS})')
    parser.add_argument('--batch-chars', type=int, default=None, help='Лимит символов всего промпта при формировании пачек (по умолчанию 12000)')
    parser.add_argument('--num-ctx', type=int, default=None, help='Размер контекста Ollama в токенах (по умолчанию 4096)')
    parser.add_argument('--dry-run', action='store_true', help='Подготовить группы и запросы, без Ollama и удаления HTML')
    parser.add_argument('--no-protection', action='store_true', default=None,
                        help='Отключить автоматическую защиту прайсов, цен и условий оплаты; JSON и длинные группы остаются защищёнными')
    parser.add_argument('--threshold', type=float, default=THRESHOLD, help='Порог сохранения (0–1, по умолчанию 0.5)')
    parser.add_argument('--reapply', type=Path, help='Применить новый порог к завершённому отчёту 9.0 без Ollama; input_file — исходный HTML')
    parser.add_argument('--full', action='store_true', help='Добавить параметры запуска в имена выходных файлов')
    args = parser.parse_args()
    if not 0 <= args.threshold <= 1:
        parser.error('--threshold должен быть от 0 до 1')
    return parser, args


def resolve_run_settings(parser, args):
    previous = None
    if args.reapply:
        if args.dry_run:
            parser.error('--reapply несовместим с --dry-run')
        if any(v is not None for v in (args.model, args.batch_size, args.batch_chars, args.num_ctx, args.no_protection)):
            parser.error('При --reapply параметры классификации берутся из отчёта. Можно задать новый порог и --full')
        previous = json.loads(args.reapply.read_text(encoding='utf-8'))
        if previous.get('version') != '9.0' or previous.get('status') != 'complete':
            raise ValueError('Нужен завершённый отчёт Selecter 9.0')
        settings = previous['settings']
        args.model = previous['model']
        args.batch_size = settings['batch_size']
        args.batch_chars = settings['batch_chars']
        args.num_ctx = settings['num_ctx']
        args.no_protection = settings['no_protection']
    else:
        args.model = MODEL if args.model is None else args.model
        args.batch_size = BATCH_IDS if args.batch_size is None else args.batch_size
        args.batch_chars = BATCH_CHARS if args.batch_chars is None else args.batch_chars
        args.num_ctx = CONTEXT_SIZE if args.num_ctx is None else args.num_ctx
        args.no_protection = bool(args.no_protection)
    try:
        _validate_run_settings(args.batch_size, args.batch_chars, args.num_ctx)
    except ValueError as error:
        parser.error(str(error))
    return previous


def _validate_run_settings(batch_size, batch_chars, num_ctx):
    if not 1 <= batch_size <= 64:
        raise ValueError('--batch-size должен быть от 1 до 64')
    if batch_chars < 1:
        raise ValueError('--batch-chars должен быть положительным')
    if num_ctx <= RESPONSE_TOKENS:
        raise ValueError(f'--num-ctx должен быть больше {RESPONSE_TOKENS}')


def _prepare_html(source_html, no_protection):
    document = html.document_fromstring(source_html)
    technical = clean_technical(document)
    rows = prepare_rows(document)
    groups = make_groups(document, rows)
    disabled = disable_price_protection(groups) if no_protection else {}
    return document, rows, groups, technical, disabled


def select_html_with_meta(
    source_html: str,
    *,
    model=MODEL,
    batch_size=BATCH_IDS,
    batch_chars=BATCH_CHARS,
    num_ctx=CONTEXT_SIZE,
    threshold=THRESHOLD,
    no_protection=False,
    skip_protected=True,
) -> tuple[str, dict]:
    """Отобрать группы из текста HTML и вернуть (selected_html, meta_stats)."""
    if not 0 <= threshold <= 1:
        raise ValueError('--threshold должен быть от 0 до 1')
    _validate_run_settings(batch_size, batch_chars, num_ctx)

    active_model = model or MODEL
    document, rows, groups, technical, disabled = _prepare_html(source_html, no_protection)
    protected = {g.id: g.protection for g in groups if g.protection}
    target_groups = [g for g in groups if not g.protection] if skip_protected else groups
    batches = list(make_batches(rows, target_groups, batch_size, batch_chars))

    probabilities = {
        gid: {
            'logprob_0': None,
            'logprob_1': None,
            'p_keep': 1.0,
            'score_status': 'protected',
            'model_decision': True,
            'final_decision': True,
        }
        for gid in (protected if skip_protected else ())
    }
    report = {'requests': [], 'probabilities': probabilities}
    if batches:
        classify(rows, batches, active_model, report, threshold=threshold, context_size=num_ctx)
    selected_bytes, _, _, rejected = _select_document(document, rows, groups, report, threshold)
    selected_str = selected_bytes.decode('utf-8')

    meta = {
        'version': '9.1',
        'model': active_model,
        'threshold': threshold,
        'batch_size': batch_size,
        'stats': {
            'technical_removed': technical,
            'groups': len(groups),
            'protected': len(protected),
            'to_model': len(target_groups),
            'removed_groups': len(rejected),
            'kept_groups': len(groups) - len(rejected),
            'actual_requests': len(report['requests']),
            'disabled_price_protection': len(disabled),
            'original_bytes': len(source_html.encode('utf-8')),
            'selected_bytes': len(selected_bytes),
            **cache_stats(report['requests']),
        },
    }
    return selected_str, meta


def select_html(
    source_html: str,
    *,
    model=MODEL,
    batch_size=BATCH_IDS,
    batch_chars=BATCH_CHARS,
    num_ctx=CONTEXT_SIZE,
    threshold=THRESHOLD,
    no_protection=False,
) -> str:
    """Отобрать группы из текста HTML и вернуть новую страницу в виде строки."""
    selected_str, _ = select_html_with_meta(
        source_html,
        model=model,
        batch_size=batch_size,
        batch_chars=batch_chars,
        num_ctx=num_ctx,
        threshold=threshold,
        no_protection=no_protection,
        skip_protected=False,
    )
    return selected_str


def main():
    parser, args = parse_arguments()
    source = args.input_file
    report_path = None
    try:
        previous = resolve_run_settings(parser, args)
        stem = source.stem
        if args.full:
            stem += f'_v9_b{args.batch_size}_c{args.batch_chars}_ctx{args.num_ctx}_logprobs_t{args.threshold}'
            if args.no_protection:
                stem += '_no_protection'
        if args.reapply:
            stem += '_reapply'
        output = source.with_name(stem + '_selected.html')
        tree = source.with_name(stem + '_tree.txt')
        report_path = source.with_name(stem + ('_dry_run.json' if args.dry_run else '_selection.json'))
        # Хеш позволяет безопасно применять оценки только к тому же исходнику.
        source_hash = hashlib.sha256(source.read_bytes()).hexdigest()
        document, rows, groups, technical, disabled = _prepare_html(
            source.read_text(encoding='utf-8-sig'), args.no_protection
        )
        if previous is not None:
            validate_replay(previous, source_hash, groups)
            report = previous
            report['reapplied_from'] = str(args.reapply)
            report['previous_threshold'] = report['settings']['threshold']
            report['reapply_model_requests'] = 0
            # Не перезаписываем отчёт, из которого были прочитаны вероятности.
            if report_path.resolve() == args.reapply.resolve():
                raise ValueError('Выходной отчёт совпадает с исходным. Укажи исходный отчёт запуска или выбери другое имя через --full и новый порог')
        else:
            batches = list(make_batches(rows, groups, args.batch_size, args.batch_chars))
            protected = {g.id: g.protection for g in groups if g.protection}
            stats = {'technical_removed': technical, 'original_candidates': sum(r.removable for r in rows),
                     'groups': len(groups), 'protected': len(protected), 'to_model': len(groups),
                     'planned_batches': len(batches), 'planned_requests': len(groups),
                     'planned_batch_sizes': dict(sorted(Counter(map(len, batches)).items())),
                     'max_planned_prompt_chars': max((max_prompt_chars(rows, b) for b in batches), default=0),
                     'group_kinds': dict(Counter(g.kind for g in groups)),
                     'protection_reasons': dict(Counter(protected.values())),
                     'disabled_price_protection': len(disabled),
                     'disabled_protection_reasons': dict(Counter(disabled.values()))}
            report = {'version': '9.0', 'source': str(source), 'source_sha256': source_hash, 'model': args.model,
                      'settings': {**SAMPLING, 'think': False, 'num_ctx': args.num_ctx, 'num_predict': RESPONSE_TOKENS,
                                   'batch_size': args.batch_size, 'batch_chars': args.batch_chars,
                                   'no_protection': args.no_protection, 'threshold': args.threshold,
                                   'response_format': 'logprobs', 'logprobs': True, 'top_logprobs': TOP_LOGPROBS,
                                   'keep_alive': KEEP_ALIVE},
                      'inference_threshold': args.threshold,
                      'status': 'dry_run' if args.dry_run else 'running', 'stats': stats,
                      'groups': [vars(g) for g in groups], 'disabled_protection': disabled,
                      'requests': [], 'probabilities': {}}
            print(json.dumps(stats, ensure_ascii=False, indent=2), flush=True)
            if args.dry_run:
                report['system'] = INSTRUCTION
                for i, batch in enumerate(batches, 1):
                    base = build_prompt(rows, batch)
                    id_map = local_id_map(batch)
                    for g in batch:
                        report['requests'].append({'batch': i, 'ids': [g.id], 'context_ids': [x.id for x in batch],
                                                   'local_ids': {local: original for original, local in id_map.items()},
                                                   'target_local_id': id_map[g.id], 'prompt': single_prompt(base, id_map[g.id])})
                tree.write_text(render_tree(rows, groups, report=True)+'\n', encoding='utf-8')
                save_report(report_path, report)
                print(f'Дерево: {tree}\nПлан: {report_path}', flush=True)
                return
            tree.write_text(render_tree(rows, groups, report=True)+'\n', encoding='utf-8')
            save_report(report_path, report)
            classify(rows, batches, args.model, report, report_path, threshold=args.threshold, context_size=args.num_ctx)
        if previous is not None:
            tree.write_text(render_tree(rows, groups, report=True)+'\n', encoding='utf-8')
            print('Повторное применение порога: запросов к Ollama нет. Статистика инференса из исходного отчёта.', flush=True)
        finish(document, rows, groups, report, source, output, report_path, args.threshold)
        print(f'HTML: {output}\nДерево: {tree}\nОтчёт: {report_path}', flush=True)
    except (OSError, ValueError, LxmlError, KeyError, TypeError) as error:
        parser.exit(1, f'Ошибка: {error}\nНезавершённый отчёт (если создан): {report_path}\n')

if __name__ == '__main__':
    main()
