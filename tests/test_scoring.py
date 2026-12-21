import pytest

from evals.scoring import tables_match


def t(*rows):
    return {"columns": [f"c{i}" for i in range(len(rows[0]))] if rows else ["c0"], "rows": [list(r) for r in rows]}


@pytest.mark.parametrize(
    "got, want, ordered, expected",
    [
        (t(("a", 1), ("b", 2)), t(("a", 1), ("b", 2)), True, True),
        (t(("b", 2), ("a", 1)), t(("a", 1), ("b", 2)), True, False),
        (t(("b", 2), ("a", 1)), t(("a", 1), ("b", 2)), False, True),
        (t((1, "a", 9), (2, "b", 9)), t(("a", 1), ("b", 2)), True, True),  # columns moved, one extra
        (t(("a", 2), ("b", 1)), t(("a", 1), ("b", 2)), False, False),  # right values, wrong rows
        (t((33.33,)), t((33.3333,)), False, True),
        (t((0.3333,)), t((33.3333,)), False, False),  # fraction instead of percentage
        (t((10,)), t((11,)), False, False),
        (t((None,)), t((0,)), False, False),
        (t((None,)), t((None,)), False, True),
        (t(), t(), False, True),
        (t(), t((1,)), False, False),
        (t(("2026-06-01 00:00:00",)), t(("2026-06-01",)), False, True),
        (t((1,)), t((1, 1)), False, False),  # one column can't stand in for two
        (t((5.04, "x"), (5.0, "y")), t((5.0, "x"), (5.04, "y")), False, True),  # rounding must not misalign rows
    ],
)
def test_tables_match(got, want, ordered, expected):
    assert tables_match(got, want, ordered) is expected
