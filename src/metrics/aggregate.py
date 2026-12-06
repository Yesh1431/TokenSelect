"""Shared per-model aggregation used by metrics, scoring, analytics and the export."""

from collections import defaultdict
from typing import Any, Callable, Dict, Iterable, List, Optional


def group_by_model(requests: Iterable[Dict[str, Any]], successful_only: bool = False) -> Dict[str, List[Dict[str, Any]]]:
    groups: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for req in requests:
        if successful_only and req.get('status', 'success') != 'success':
            continue
        groups[req.get('model_id', 'unknown')].append(req)
    return dict(groups)


def values(rows: Iterable[Dict[str, Any]], key: str, default: Any = 0) -> List[Any]:
    """Values of ``key``; missing/None become ``default`` (or are skipped when default is None)."""
    out = []
    for r in rows:
        v = r.get(key)
        if v is None:
            if default is None:
                continue
            v = default
        out.append(v)
    return out


def mean(xs: List[float]) -> Optional[float]:
    return sum(xs) / len(xs) if xs else None


def per_model(
    requests: Iterable[Dict[str, Any]],
    key: str,
    reducer: Callable[[List[float]], Optional[float]] = mean,
    default: Any = 0,
    successful_only: bool = False,
) -> Dict[str, float]:
    """Apply ``reducer`` to ``key`` values for each model, dropping models with no result."""
    result = {}
    for model_id, rows in group_by_model(requests, successful_only).items():
        reduced = reducer(values(rows, key, default))
        if reduced is not None:
            result[model_id] = reduced
    return result


def model_stats(requests: Iterable[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    """Summary stats per model over successful requests (plus success rate over all).

    ``avg_quality`` averages successful answers only. ``accuracy`` divides by every attempt at a
    scored prompt, so failed requests count as wrong; a prompt is scored when any model's answer
    to it got a quality score.
    """
    requests = list(requests)
    scored_prompts = {r.get('prompt_id') for r in requests if r.get('quality_score') is not None}
    all_groups = group_by_model(requests)
    stats = {}
    for model_id, rows in all_groups.items():
        ok = [r for r in rows if r.get('status') == 'success']
        if not ok:
            continue
        attempts = [r for r in rows if r.get('prompt_id') in scored_prompts]
        quality = values(ok, 'quality_score', default=None)
        utilization = values(ok, 'context_utilization', default=None)
        stats[model_id] = {
            'avg_quality': mean(quality),
            'accuracy': mean([r.get('quality_score') or 0 for r in attempts]),
            'avg_cost': mean(values(ok, 'cost')),
            'avg_latency_ms': mean(values(ok, 'latency_ms')),
            'avg_input_tokens': mean(values(ok, 'input_tokens')),
            'avg_output_tokens': mean(values(ok, 'output_tokens')),
            'avg_total_tokens': mean(values(ok, 'total_tokens')),
            'avg_context_utilization': mean(utilization),
            'max_context_utilization': max(utilization) if utilization else None,
            'request_count': len(ok),
            'success_rate': len(ok) / len(rows),
        }
    return stats
