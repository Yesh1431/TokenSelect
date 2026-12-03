"""Token usage metrics."""

from typing import Any, Dict, List

from .aggregate import group_by_model, per_model, values

_TOKEN_KEYS = {'input': 'input_tokens', 'output': 'output_tokens', 'total': 'total_tokens'}


def average_tokens_by_model(requests: List[Dict[str, Any]], token_type: str = 'total') -> Dict[str, float]:
    """Average tokens per model (token_type: 'input', 'output' or 'total')."""
    key = _TOKEN_KEYS.get(token_type, 'total_tokens')
    return {m: round(v, 2) for m, v in per_model(requests, key).items()}


def token_efficiency_score(output_tokens: int, response_quality: float, max_tokens: int = 4096) -> float:
    """Quality-weighted share of the output budget used."""
    if output_tokens == 0:
        return 0
    return round(response_quality * output_tokens / max_tokens, 4)


def tokens_per_dollar(requests: List[Dict[str, Any]]) -> Dict[str, float]:
    """Tokens received per dollar spent, by model."""
    result = {}
    for model_id, rows in group_by_model(requests).items():
        cost = sum(values(rows, 'cost'))
        result[model_id] = round(sum(values(rows, 'total_tokens')) / cost, 2) if cost > 0 else 0
    return result
