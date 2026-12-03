"""Extract values from JSON responses using configurable paths.

Supported syntax: ``choices.0.message.content``, ``choices[0].message.content``
and ``content[0].text``.
"""

import re
from typing import Any, List, Optional

_MISSING = object()
_TOKEN = re.compile(r'[^.\[\]]+')


def parse_path(path: str) -> List[str]:
    return _TOKEN.findall(path or '')


def get_path(data: Any, path: Optional[str], default: Any = None) -> Any:
    """Return the value at ``path`` in nested dicts/lists, or ``default``."""
    if not path:
        return default
    current = data
    for part in parse_path(path):
        if isinstance(current, dict):
            current = current.get(part, _MISSING)
        elif isinstance(current, list):
            try:
                current = current[int(part)]
            except (ValueError, IndexError):
                current = _MISSING
        else:
            current = _MISSING
        if current is _MISSING:
            return default
    return current


def get_int(data: Any, path: Optional[str]) -> Optional[int]:
    value = get_path(data, path)
    if value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None
