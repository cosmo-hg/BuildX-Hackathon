"""Scoring rules from FORMAT.md. Written and tested before any model was scored."""

import re
from collections import Counter

MIDNIGHT = re.compile(r"^(\d{4}-\d{2}-\d{2})[ T]00:00:00$")


def tidy(value):
    if isinstance(value, str):
        match = MIDNIGHT.match(value)
        return match.group(1) if match else value
    return value


def same(a, b) -> bool:
    """b is the reference."""
    a, b = tidy(a), tidy(b)
    if a is None or b is None or isinstance(a, bool) or isinstance(b, bool) or isinstance(a, str) or isinstance(b, str):
        return a == b and isinstance(a, bool) == isinstance(b, bool)
    return abs(a - b) <= max(0.051, 0.0005 * abs(b))


def _sort_key(row):
    return [(v is not None, isinstance(v, str), v if isinstance(v, str) else float(v or 0)) for v in map(tidy, row)]


def _rows_match(got, want, ordered: bool) -> bool:
    if ordered:
        return all(all(map(same, g, w)) for g, w in zip(got, want, strict=True))
    if all(all(map(same, g, w)) for g, w in zip(sorted(got, key=_sort_key), sorted(want, key=_sort_key), strict=True)):
        return True
    left = list(got)  # sorting can misalign rows whose numbers differ only by rounding, so fall back to matching
    for w in want:
        hit = next((i for i, g in enumerate(left) if all(map(same, g, w))), None)
        if hit is None:
            return False
        left.pop(hit)
    return True


def _column_could_match(got: list, want: list, ordered: bool) -> bool:
    if ordered:
        return all(map(same, got, want))
    text = [
        Counter(v for v in map(tidy, side) if not isinstance(v, (int, float)) or isinstance(v, bool))
        for side in (got, want)
    ]
    if text[0] != text[1]:
        return False
    numbers = [
        sorted(v for v in side if isinstance(v, (int, float)) and not isinstance(v, bool)) for side in (got, want)
    ]
    return all(map(same, *numbers))


def tables_match(got: dict, want: dict, ordered: bool) -> bool:
    """got and want are {"columns": [...], "rows": [...]}. Extra columns in got are allowed."""
    g, w = got["rows"], want["rows"]
    if len(g) != len(w):
        return False
    if not w:
        return True
    width = len(want["columns"])
    choices = [
        [c for c in range(len(got["columns"])) if _column_could_match([r[c] for r in g], [r[k] for r in w], ordered)]
        for k in range(width)
    ]

    def search(k: int, used: list[int]) -> bool:
        if k == width:
            return _rows_match([[r[c] for c in used] for r in g], w, ordered)
        return any(search(k + 1, [*used, c]) for c in choices[k] if c not in used)

    return search(0, [])
