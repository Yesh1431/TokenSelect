"""Latency metrics."""

import math
from typing import Any, Dict, List, Optional

from .aggregate import per_model


def _p95(xs: List[float]) -> Optional[float]:
    if not xs:
        return None
    ordered = sorted(xs)
    index = max(0, math.ceil(0.95 * len(ordered)) - 1)  # nearest-rank
    return ordered[index]


def average_latency_by_model(requests: List[Dict[str, Any]]) -> Dict[str, float]:
    """Average latency per model in milliseconds."""
    return {m: round(v, 2) for m, v in per_model(requests, 'latency_ms').items()}


def p95_latency_by_model(requests: List[Dict[str, Any]]) -> Dict[str, float]:
    """P95 latency per model (nearest-rank)."""
    return {m: round(v, 2) for m, v in per_model(requests, 'latency_ms', reducer=_p95).items()}


def latency_score(latency_ms: float, max_acceptable_ms: float = 5000) -> float:
    """Latency score in [0, 1]: 1.0 = instant, 0.0 = at or above max acceptable."""
    if latency_ms <= 0:
        return 0
    score = 1 - (latency_ms / max_acceptable_ms)
    return round(max(0, min(1, score)), 4)
