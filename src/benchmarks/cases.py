"""Benchmark suites: load a suite definition and build its prompts.

Needle-in-a-haystack cases hide one fact in filler text of a target size and ask for it back,
to test whether a model still uses its context as prompts grow.
"""

import json
import random
from pathlib import Path
from typing import Any, Dict, List

SUITES_DIR = Path(__file__).resolve().parents[2] / 'configs' / 'suites'
CHARS_PER_TOKEN = 4  # same heuristic as connectors.token_estimator

_FILLER = [
    'The archive records routine maintenance of the northern pumping station.',
    'Inspectors noted that the valves were cleaned and the gauges recalibrated.',
    'A shipment of copper wire arrived late because of weather on the coast road.',
    'The committee postponed its review of the parking policy until next quarter.',
    'Staff reported that the cafeteria menu rotated between six seasonal dishes.',
    'Two new interns joined the survey team and were assigned to field mapping.',
    'The library extended its weekend hours during the examination period.',
    'Rainfall for the month was slightly above the ten-year average.',
]
_CODEWORDS = ['amber-falcon', 'cobalt-orchid', 'silver-lantern', 'quartz-meadow', 'ember-harbor']


def load_suite(name: str) -> Dict[str, Any]:
    path = SUITES_DIR / f'{name}.json'
    if not path.is_file():
        raise ValueError(f'Unknown suite: {name}')
    return json.loads(path.read_text(encoding='utf-8'))


def list_suites() -> List[str]:
    return sorted(p.stem for p in SUITES_DIR.glob('*.json'))


def needle_case(size_tokens: int, seed: int = 0) -> Dict[str, Any]:
    """A prompt of roughly ``size_tokens`` tokens with one code word hidden in the middle."""
    rng = random.Random(seed * 7919 + size_tokens)
    code = _CODEWORDS[rng.randrange(len(_CODEWORDS))]
    question = '\n\nQuestion: What is the secret code word mentioned in the text above? Answer with the code word only.'
    budget = max(0, size_tokens * CHARS_PER_TOKEN - len(question))
    sentences = []
    while sum(len(s) + 1 for s in sentences) < budget:
        sentences.append(rng.choice(_FILLER))
    sentences.insert(len(sentences) // 2, f'Note for the record: the secret code word is {code}.')
    return {
        'case_id': f'needle-{size_tokens // 1000}k',
        'prompt_text': ' '.join(sentences) + question,
        'expected_output': code,
        'context_size': size_tokens,
        'task_type': 'long_context',
    }


def build_prompts(suite: Dict[str, Any]) -> List[Dict[str, Any]]:
    prompts = [{
        'case_id': q['case_id'],
        'prompt_text': q['prompt'],
        'expected_output': q.get('expected'),
        'task_type': suite.get('task_type', 'general'),
    } for q in suite.get('qa', [])]
    prompts += [needle_case(size) for size in suite.get('needle_sizes', [])]
    return prompts
