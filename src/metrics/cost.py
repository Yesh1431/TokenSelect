"""Cost calculation metrics."""

from typing import Any, Dict, List

from .aggregate import per_model


def calculate_cost(
    input_tokens: int,
    output_tokens: int,
    pricing_input_per_1k: float,
    pricing_output_per_1k: float,
) -> float:
    """Calculate total cost for a request."""
    input_cost = (input_tokens / 1000) * pricing_input_per_1k
    output_cost = (output_tokens / 1000) * pricing_output_per_1k
    return round(input_cost + output_cost, 6)


def average_cost_by_model(requests: List[Dict[str, Any]]) -> Dict[str, float]:
    """Average cost per model."""
    return {m: round(v, 6) for m, v in per_model(requests, 'cost').items()}


def total_cost_by_model(requests: List[Dict[str, Any]]) -> Dict[str, float]:
    """Total cost per model."""
    return {m: round(v, 6) for m, v in per_model(requests, 'cost', reducer=sum).items()}
