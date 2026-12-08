"""Recommendations must not reward a model for the requests it failed."""

from src.metrics import recommend_best_model
from src.metrics.aggregate import model_stats


def row(model, prompt, ok=True, quality=1.0, latency=1000.0, cost=0.0, tokens=50):
    return {'model_id': model, 'prompt_id': prompt, 'status': 'success' if ok else 'error',
            'quality_score': quality if ok else None, 'latency_ms': latency if ok else 90.0,
            'cost': cost if ok else 0.0, 'total_tokens': tokens if ok else 0,
            'input_tokens': tokens, 'output_tokens': 0}


# The real case: "flaky" answered 1 of 4 scored prompts (fast, correct), "steady" answered all 4.
RUN = (
    [row('flaky', 'p1', latency=600)] + [row('flaky', p, ok=False) for p in ('p2', 'p3', 'p4')]
    + [row('steady', p, latency=2500) for p in ('p1', 'p2', 'p3', 'p4')]
)


def test_accuracy_counts_failed_attempts_as_wrong():
    stats = model_stats(RUN)
    assert stats['flaky']['avg_quality'] == 1.0      # among its successful answers
    assert stats['flaky']['accuracy'] == 0.25        # among everything it was asked
    assert stats['steady']['accuracy'] == 1.0


def test_prompt_nobody_could_score_is_not_held_against_anyone():
    rows = RUN + [row('flaky', 'p5', ok=False), row('steady', 'p5', ok=False)]
    assert model_stats(rows)['steady']['accuracy'] == 1.0


def test_unreliable_model_does_not_win_quality_or_balance():
    recs = recommend_best_model(RUN)['recommendations']
    assert recs['best_quality']['model_id'] == 'steady'
    assert recs['best_balanced']['model_id'] == 'steady'


def test_fastest_pick_ignores_models_that_mostly_failed():
    assert recommend_best_model(RUN)['recommendations']['best_speed']['model_id'] == 'steady'


def test_no_cheapest_pick_when_all_cost_the_same():
    result = recommend_best_model(RUN)
    assert 'best_cost' not in result['recommendations']
    assert 'All models cost the same' in result['notes']


def test_cheapest_pick_when_costs_differ():
    rows = [row('a', 'p1', cost=0.01), row('b', 'p1', cost=0.002)]
    assert recommend_best_model(rows)['recommendations']['best_cost']['model_id'] == 'b'


def test_no_fastest_pick_when_no_model_answered_half():
    rows = ([row('a', 'p1', latency=300)] + [row('a', p, ok=False) for p in ('p2', 'p3', 'p4')]
            + [row('b', 'p1', latency=900)] + [row('b', p, ok=False) for p in ('p2', 'p3', 'p4')])
    result = recommend_best_model(rows)
    assert 'best_speed' not in result['recommendations']
    assert 'No model answered at least half of its requests' in result['notes']
