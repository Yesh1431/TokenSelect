"""Model comparison analytics."""

from typing import Any, Dict, List

import pandas as pd

from ..metrics import model_stats

COMPARISON_COLUMNS = [
    'avg_quality', 'accuracy', 'avg_cost', 'avg_latency_ms', 'avg_input_tokens',
    'avg_output_tokens', 'avg_total_tokens', 'avg_context_utilization', 'max_context_utilization',
    'success_rate', 'request_count',
]


def create_comparison_table(requests: List[Dict[str, Any]]) -> pd.DataFrame:
    """Per-model comparison table (index: model_id)."""
    stats = model_stats(requests)
    if not stats:
        return pd.DataFrame(columns=COMPARISON_COLUMNS)
    df = pd.DataFrame.from_dict(stats, orient='index')[COMPARISON_COLUMNS]
    df.index.name = 'model_id'
    return df.astype(float)  # unrounded: per-request costs are often fractions of a cent


def generate_comparison_report(requests: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Comparison table plus the best model per metric."""
    if not requests:
        return {'error': 'No requests to analyze'}
    df = create_comparison_table(requests)
    if df.empty:
        return {'error': 'No successful requests'}

    quality = df['avg_quality'].dropna()
    return {
        'summary': {
            'total_requests': len(requests),
            'successful_requests': int(df['request_count'].sum()),
            'models_tested': len(df),
        },
        'best_by_category': {
            'quality': quality.idxmax() if not quality.empty else None,
            'cost': df['avg_cost'].idxmin(),
            'latency': df['avg_latency_ms'].idxmin(),
            'token_efficiency': df['avg_total_tokens'].idxmin(),
        },
        'comparison_table': df.to_dict('index'),
    }
