"""Overall scoring and recommendation logic."""

from typing import Any, Dict, List, Optional

from .aggregate import model_stats

DEFAULT_WEIGHTS = {'quality': 1.0, 'reliability': 0.5, 'cost': 0.5, 'latency': 0.3, 'tokens': 0.2}
MIN_SUCCESS_FOR_SPEED = 0.5  # the fastest pick must have answered at least half of its requests


def calculate_overall_score(
    stats: Dict[str, Any],
    weights: Dict[str, float],
    all_model_stats: List[Dict[str, Any]],
) -> float:
    """
    overall = quality_w * accuracy + reliability_w * success_rate - cost_w * cost/max_cost
              - latency_w * latency/max_latency - token_w * tokens/max_tokens

    ``accuracy`` counts failed requests as wrong, so a model can't score well by answering only
    the prompts it didn't fail on. Unscored quality (None) contributes 0
    (``recommend_best_model`` drops the quality term when nobody has quality).
    """
    def norm(key: str) -> float:
        top = max((m.get(key) or 0 for m in all_model_stats), default=0) or 1
        return (stats.get(key) or 0) / top

    score = (
        weights.get('quality', 0) * (stats.get('accuracy') or 0)
        + weights.get('reliability', 0) * (stats.get('success_rate') or 0)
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
    notes: List[str] = []
    if has_quality:
        mid, s = max(((m, s) for m, s in stats.items() if s['accuracy'] is not None),
                     key=lambda x: (x[1]['accuracy'], x[1]['success_rate']))
        recs['best_quality'] = {'model_id': mid, 'score': s['accuracy'],
                                'reason': f"Highest accuracy ({s['accuracy']:.0%} of scored prompts, "
                                          f"{s['success_rate']:.0%} of requests answered)"}
    costs = {s['avg_cost'] for s in stats.values()}
    if len(costs) > 1:
        mid, s = min(stats.items(), key=lambda x: (x[1]['avg_cost'], -x[1]['success_rate']))
        recs['best_cost'] = {'model_id': mid, 'score': s['avg_cost'],
                             'reason': f"Lowest average cost (${s['avg_cost']:.6f})"}
    else:
        notes.append('All models cost the same')
    reliable = {m: s for m, s in stats.items() if s['success_rate'] >= MIN_SUCCESS_FOR_SPEED}
    if reliable:
        mid, s = min(reliable.items(), key=lambda x: x[1]['avg_latency_ms'])
        recs['best_speed'] = {'model_id': mid, 'score': s['avg_latency_ms'],
                              'reason': f"Fastest average latency ({s['avg_latency_ms']:.0f} ms, "
                                        f"{s['success_rate']:.0%} of requests answered)"}
    else:
        notes.append('No model answered at least half of its requests')
    mid, s = max(stats.items(), key=lambda x: x[1]['overall_score'])
    recs['best_balanced'] = {'model_id': mid, 'score': s['overall_score'],
                             'reason': f"Best overall balance (score: {s['overall_score']:.4f})"}

    return {
        'task_type': task_type,
        'weights': weights,
        'quality_available': has_quality,
        'recommendations': recs,
        'notes': notes,
        'all_models': stats,
    }
