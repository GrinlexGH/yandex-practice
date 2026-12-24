import time

from .ollama_client import CONTEXT_SIZE, ask, score
from .prompts import INSTRUCTION, build_prompt, local_id_map, single_prompt
from .selection_report import save_report

THRESHOLD = 0.5


def model_decision(probability, threshold):
    return None if probability is None else probability >= threshold


def classify(rows, batches, model, report, path=None, *, threshold=THRESHOLD, context_size=CONTEXT_SIZE):
    """Классифицирует группы батчами: общий префикс контекста пачки переиспользуется KV-кэшем Ollama,
    при этом каждая целевая группа оценивается отдельным 1-токенным запросом logprobs (0/1).
    Для сокращения числа вызовов защищённые группы отфильтровываются до формирования пачек."""
    report['system'] = INSTRUCTION
    probabilities = report['probabilities']
    for i, batch in enumerate(batches, 1):
        print(f'Пачка {i}/{len(batches)} ({len(batch)} групп)', flush=True)
        id_map = local_id_map(batch)
        base = build_prompt(rows, batch)
        local_ids = {local: original for original, local in id_map.items()}
        for group in batch:
            local = id_map[group.id]
            prompt = single_prompt(base, local)
            entry = {'batch': i, 'ids': [group.id], 'context_ids': [g.id for g in batch],
                     'local_ids': local_ids, 'target_local_id': local, 'prompt': prompt}
            report['requests'].append(entry)
            started = time.perf_counter()
            try:
                result = ask(prompt, model, context_size=context_size)
            except (OSError, ValueError) as error:
                entry['error'] = str(error)
                if path is not None:
                    save_report(path, report)
                raise
            entry['wall_seconds'] = time.perf_counter() - started
            total = result.get('prompt_eval_count')
            cached = result.get('prompt_eval_cached_count')
            known = (type(total) is int and type(cached) is int and 0 <= cached <= total)
            entry.update(raw_response=result.get('response', ''), done_reason=result.get('done_reason'),
                         prompt_tokens=total, response_tokens=result.get('eval_count'),
                         prompt_eval_cached_count=cached,
                         prompt_eval_uncached_count=total-cached if known else None,
                         cache_hit_rate=cached/total if known and total else None,
                         total_duration_ns=result.get('total_duration'),
                         load_duration_ns=result.get('load_duration'),
                         prompt_eval_duration_ns=result.get('prompt_eval_duration'),
                         eval_duration_ns=result.get('eval_duration'),
                         logprobs=result.get('logprobs'))
            # done_reason=length здесь нормален: запрошен ровно один токен.
            prob, labels, status = score(result)
            decision = model_decision(prob, threshold)
            probabilities[group.id] = {'logprob_0': labels.get('0'), 'logprob_1': labels.get('1'),
                                       'p_keep': prob, 'score_status': status,
                                       'model_decision': decision,
                                       'final_decision': bool(group.protection) or decision is not False}
            entry['decisions'] = {group.id: decision}
            entry['score_status'] = status
            if decision is None:
                entry['error'] = status
                entry['fallback_keep'] = group.id
                print(f'  {group.id}: {status}; сохраняем', flush=True)
            else:
                print(f'  {group.id}: p_keep={prob:.4f}; {"сохранить" if decision else "удалить"}', flush=True)
            if path is not None:
                save_report(path, report)
    return probabilities
