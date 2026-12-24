import json
import math
from urllib.request import Request, urlopen

from .prompts import INSTRUCTION

OLLAMA_URL = "http://localhost:11434/api/generate"
CONTEXT_SIZE = 4096
RESPONSE_TOKENS = 1
TOP_LOGPROBS = 20
SAMPLING = {"temperature": 1.0, "top_k": 0, "top_p": 1.0,
            "min_p": 0.0, "repeat_penalty": 1.0, "seed": 42}
KEEP_ALIVE = "15m"
TIMEOUT = 180


def ask(prompt, model, *, context_size=CONTEXT_SIZE):
    body = {
        'model': model,
        'system': INSTRUCTION,
        'prompt': prompt,
        'stream': False,
        'think': False,
        'keep_alive': KEEP_ALIVE,
        'logprobs': True,
        'top_logprobs': TOP_LOGPROBS,
        'options': {
            **SAMPLING,
            'num_ctx': context_size,
            'num_predict': RESPONSE_TOKENS,
        },
    }
    request = Request(OLLAMA_URL, json.dumps(body).encode('utf-8'), {'Content-Type': 'application/json'})
    with urlopen(request, timeout=TIMEOUT) as response:
        return json.load(response)


def score(result):
    """Только точные однотокенные метки, как в experiment_logits.py."""
    entries = result.get('logprobs') or []
    if not entries:
        return None, {}, 'no_logprobs'
    first = entries[0]
    labels = {}
    for item in [first, *(first.get('top_logprobs') or [])]:
        token, logprob = item.get('token'), item.get('logprob')
        if token in ('0', '1') and type(logprob) in (float, int) and math.isfinite(logprob):
            labels[token] = logprob
    if set(labels) != {'0', '1'}:
        return None, labels, 'missing_label'
    max_logprob = max(labels.values())
    keep_weight = math.exp(labels['1'] - max_logprob)
    remove_weight = math.exp(labels['0'] - max_logprob)
    return keep_weight / (keep_weight + remove_weight), labels, 'ok'
