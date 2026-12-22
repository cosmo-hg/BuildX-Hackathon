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


def _pair_up(got: list, want: list, equal) -> bool:
    """True if every item in want can be matched to its own item in got (bipartite matching, without recursion)."""
    options = [[i for i, g in enumerate(got) if equal(g, w)] for w in want]
    owner: dict[int, int] = {}
    for start in range(len(want)):
        queue, reached_from, free = [start], {}, None
        for k in queue:
            for i in options[k]:
                if i in reached_from:
                    continue
                reached_from[i] = k
                if i not in owner:
                    free = i
                    break
                queue.append(owner[i])
            if free is not None:
                break
        if free is None:
            return False
        held = {k: i for i, k in owner.items()}
        while free is not None:  # hand each item along the chain, back to the start
            k = reached_from[free]
            owner[free] = k
            free = held.get(k)
    return True


def _same_row(got, want) -> bool:
    return all(map(same, got, want))


def _rows_match(got, want, ordered: bool) -> bool:
    if ordered:
        return all(map(_same_row, got, want))
    if Counter(tuple(map(tidy, r)) for r in got) == Counter(tuple(map(tidy, r)) for r in want):
        return True
    return _pair_up(got, want, _same_row)


def _column_could_match(got: list, want: list, ordered: bool) -> bool:
    if ordered:
        return all(map(same, got, want))
    text = [Counter(v for v in map(tidy, side) if not is_number(v)) for side in (got, want)]
    if text[0] != text[1]:
        return False
    return all(map(same, *(sorted(v for v in side if is_number(v)) for side in (got, want))))


def answers_match(got: list[dict], want: list[dict], ordered: bool) -> bool:
    """True if one fixed choice of columns is right in every shop.

    got and want hold one {"columns", "rows"} table per shop. Extra columns are allowed, but a column that happens to
    be right in one shop can't be swapped for another column in the next.
    """
    shops = [(g["rows"], w["rows"]) for g, w in zip(got, want, strict=True)]
    if len({tuple(g["columns"]) for g in got}) != 1:
        return False
    for g, w in shops:
        if len(g) != len(w) or any(isinstance(v, (list, dict)) for row in g for v in row):
            return False
    shops = [(g, w) for g, w in shops if w]
    # One row of figures ("X first, then Y") only means something in the stated order.
    in_order = any(len(w) == 1 for _, w in shops)
    choices = [
        [
            c
            for c in range(len(got[0]["columns"]))
            if all(_column_could_match([r[c] for r in g], [r[k] for r in w], ordered) for g, w in shops)
        ]
        for k in range(len(want[0]["columns"]))
    ]

    def search(k: int, used: list[int]) -> bool:
        if k == len(choices):
            return all(_rows_match([[r[c] for c in used] for r in g], w, ordered) for g, w in shops)
        allowed = (c for c in choices[k] if c not in used and not (in_order and used and c < used[-1]))
        return any(search(k + 1, [*used, c]) for c in allowed)

    return search(0, [])


def tables_match(got: dict, want: dict, ordered: bool) -> bool:
    return answers_match([got], [want], ordered)
