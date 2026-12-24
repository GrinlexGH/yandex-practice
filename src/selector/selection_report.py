import json
import math

from .protection import SERVICE_TITLE_PROTECTION


def save_report(path, report):
    temp = path.with_suffix(path.suffix + '.tmp')
    temp.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    temp.replace(path)


def cache_stats(requests):
    # Не подменяем отсутствующую статистику нулём.
    known = [e for e in requests if e.get('prompt_eval_uncached_count') is not None]
    total = sum(e['prompt_tokens'] for e in known)
    cached = sum(e['prompt_eval_cached_count'] for e in known)
    return {'cached_count_reported': len(known), 'cached_count_missing': len(requests)-len(known),
            'prompt_tokens_with_cache_stats': total,
            'prompt_eval_cached_count': cached if known else None,
            'prompt_eval_uncached_count': total-cached if known else None,
            'cache_hit_rate': cached/total if total else None,
            'requests_with_cache_hit': sum(e['prompt_eval_cached_count'] > 0 for e in known),
            'requests_without_cache_hit': sum(e['prompt_eval_cached_count'] == 0 for e in known),
            'wall_seconds': sum(e.get('wall_seconds', 0) for e in requests)}


def validate_replay(report, source_hash, groups):
    if report.get('version') != '9.0' or report.get('status') != 'complete':
        raise ValueError('Нужен завершённый отчёт Selecter 9.0')
    if report.get('source_sha256') != source_hash:
        raise ValueError('Исходный HTML отличается от файла, использованного при классификации')
    previous_groups = report.get('groups')
    current_groups = json.loads(json.dumps([vars(g) for g in groups], ensure_ascii=False))
    if not isinstance(previous_groups, list) or len(previous_groups) != len(current_groups):
        raise ValueError('Группы исходного HTML не совпадают с отчётом')
    for previous, current in zip(previous_groups, current_groups):
        # Старые оценки применимы, если изменилась только новая защита услуги.
        if current['protection'] == SERVICE_TITLE_PROTECTION and previous == {**current, 'protection': ''}:
            continue
        if previous != current:
            raise ValueError('Группы исходного HTML не совпадают с отчётом')
    probabilities = report.get('probabilities', {})
    if set(probabilities) != {g.id for g in groups}:
        raise ValueError('Отчёт не содержит вероятности всех групп')
    for g in groups:
        item = probabilities[g.id]
        p = item['p_keep']
        if p is not None and (type(p) not in (int, float) or not math.isfinite(p) or not 0 <= p <= 1):
            raise ValueError(f'Некорректная вероятность {g.id}')
