"""Scoring rules from FORMAT.md. Written and tested before the locked set was run."""

import re
from collections import Counter

MIDNIGHT = re.compile(r"^(\d{4}-\d{2}-\d{2})[ T]00:00:00$")


def tidy(value):
    if isinstance(value, str):
        match = MIDNIGHT.match(value)
        return match.group(1) if match else value
    return value


def is_number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def same(a, b) -> bool:
    """b is the reference."""
    a, b = tidy(a), tidy(b)
    if not (is_number(a) and is_number(b)):
        return type(a) is type(b) and a == b
    if isinstance(b, int):  # a count or a sum of counts. Only float noise is forgiven
        return abs(a - b) < 1e-6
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
    text = [Counter(v for v in map(tidy, side) if not is_number(v)) for side in (got, want)]
    if text[0] != text[1]:
        return False
    return all(map(same, *(sorted(v for v in side if is_number(v)) for side in (got, want))))


def tables_match(got: dict, want: dict, ordered: bool) -> bool:
    """got and want are {"columns": [...], "rows": [...]}. Extra columns in got are allowed."""
    g, w = got["rows"], want["rows"]
    if len(g) != len(w) or any(isinstance(v, (list, dict)) for row in g for v in row):
        return False
    if not w:
        return True
    width = len(want["columns"])
    # One row of figures ("X first, then Y") only means something in the stated order.
    in_order = len(w) == 1
    choices = [
        [c for c in range(len(got["columns"])) if _column_could_match([r[c] for r in g], [r[k] for r in w], ordered)]
        for k in range(width)
    ]

    def search(k: int, used: list[int]) -> bool:
        if k == width:
            return _rows_match([[r[c] for c in used] for r in g], w, ordered)
        allowed = (c for c in choices[k] if c not in used and not (in_order and used and c < used[-1]))
        return any(search(k + 1, [*used, c]) for c in allowed)

    return search(0, [])
