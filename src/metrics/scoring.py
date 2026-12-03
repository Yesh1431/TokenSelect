"""Overall scoring and recommendation logic."""

from typing import Any, Dict, List, Optional

from .aggregate import model_stats

DEFAULT_WEIGHTS = {'quality': 1.0, 'cost': 0.5, 'latency': 0.3, 'tokens': 0.2}


def calculate_overall_score(
    stats: Dict[str, Any],
    weights: Dict[str, float],
    all_model_stats: List[Dict[str, Any]],
) -> float:
    """
    overall = quality_w * quality - cost_w * cost/max_cost
              - latency_w * latency/max_latency - token_w * tokens/max_tokens

    Unscored quality (None) contributes 0, so compare models on the same basis
    (``recommend_best_model`` drops the quality term when nobody has quality).
    """
    def norm(key: str) -> float:
        top = max((m.get(key) or 0 for m in all_model_stats), default=0) or 1
        return (stats.get(key) or 0) / top

    score = (
        weights.get('quality', 0) * (stats.get('avg_quality') or 0)
        - weights.get('cost', 0) * norm('avg_cost')
        - weights.get('latency', 0) * norm('avg_latency_ms')
        - weights.get('tokens', 0) * norm('avg_total_tokens')
    )
    return round(score, 4)


def recommend_best_model(
    requests: List[Dict[str, Any]],
    task_type: str = 'general',
    weights: Optional[Dict[str, float]] = None,
) -> Dict[str, Any]:
    """Recommend models by quality, cost, speed and a weighted balance."""
    weights = {**DEFAULT_WEIGHTS, **(weights or {})}
    stats = model_stats(requests)
    if not stats:
        return {'error': 'No successful requests to analyze'}

    has_quality = any(s['avg_quality'] is not None for s in stats.values())
    if not has_quality:
        weights['quality'] = 0

    all_stats = list(stats.values())
    for s in all_stats:
        s['overall_score'] = calculate_overall_score(s, weights, all_stats)

    recs: Dict[str, Dict[str, Any]] = {}
    if has_quality:
        mid, s = max(((m, s) for m, s in stats.items() if s['avg_quality'] is not None),
                     key=lambda x: x[1]['avg_quality'])
        recs['best_quality'] = {'model_id': mid, 'score': s['avg_quality'],
                                'reason': f"Highest quality score ({s['avg_quality']:.4f})"}
    mid, s = min(stats.items(), key=lambda x: x[1]['avg_cost'])
    recs['best_cost'] = {'model_id': mid, 'score': s['avg_cost'],
                         'reason': f"Lowest average cost (${s['avg_cost']:.6f})"}
    mid, s = min(stats.items(), key=lambda x: x[1]['avg_latency_ms'])
    recs['best_speed'] = {'model_id': mid, 'score': s['avg_latency_ms'],
                          'reason': f"Fastest average latency ({s['avg_latency_ms']:.2f}ms)"}
    mid, s = max(stats.items(), key=lambda x: x[1]['overall_score'])
    recs['best_balanced'] = {'model_id': mid, 'score': s['overall_score'],
                             'reason': f"Best overall balance (score: {s['overall_score']:.4f})"}

    return {
        'task_type': task_type,
        'weights': weights,
        'quality_available': has_quality,
        'recommendations': recs,
        'all_models': stats,
    }
