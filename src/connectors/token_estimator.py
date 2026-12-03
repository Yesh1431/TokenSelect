"""Token count fallback for endpoints that don't report usage."""

from functools import lru_cache


@lru_cache(maxsize=1)
def _encoder():
    try:
        import tiktoken  # optional dependency
        return tiktoken.get_encoding('cl100k_base')
    except Exception:
        return None


def estimate_tokens(text: str) -> int:
    """Estimate tokens with tiktoken when installed, else ~4 chars per token."""
    if not text:
        return 0
    enc = _encoder()
    if enc is not None:
        return len(enc.encode(text))
    return max(1, round(len(text) / 4))
