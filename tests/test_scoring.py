import pytest

from evals.scoring import answers_match, tables_match
from siteproof.analyst import Unusable, read_reply


@pytest.mark.parametrize(
    "reply", ['{"kind": "clarify"}', '{"kind": "query", "sql": "SELECT 1"}', '{"kind": ["query"]}', "no", "[1]"]
)
def test_malformed_replies_are_unusable(reply):
    with pytest.raises(Unusable):
        read_reply(reply)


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
        (t((0.01, 10.0), (0.02, 10.08)), t((0.0, 10.04), (0.04, 10.0)), False, True),
        (t((0.01, 10.0), (0.02, 10.08)), t((0.04, 10.0), (0.0, 10.04)), False, True),  # reference order is irrelevant
        (t((50, 30)), t((30, 50)), False, False),  # one row, stated order reversed
        (t((9974,)), t((9970,)), False, False),  # counts are exact
        (t((9970.0,)), t((9970,)), False, True),
        (t((["/a", "/b"],)), t(("/a",)), False, False),  # a list in a cell must not crash scoring
        (t((True,)), t((1,)), False, False),
        (t((1,)), t((1, 1)), False, False),  # one column can't stand in for two
        (t((5.04, "x"), (5.0, "y")), t((5.0, "x"), (5.04, "y")), False, True),  # rounding must not misalign rows
    ],
)
def test_tables_match(got, want, ordered, expected):
    assert tables_match(got, want, ordered) is expected


def test_a_repeated_bad_reply_still_gets_every_attempt(monkeypatch, tmp_path):
    from evals import run
    from siteproof.analyst import Attempt, ask
    from siteproof.llm import Reply

    class Model:
        name, replies = "m", ["bad", "bad", "good"]

        def complete(self, instructions, conversation):
            return Reply(self.replies.pop(0), 0)

    def use(text):
        if text == "bad":
            raise Unusable("no")
        return Attempt(None, "query")

    monkeypatch.setattr(run, "CACHE", tmp_path)
    assert [a.kind for a in ask(run.Cached(Model(), "Q1 plan"), "q", "i", use, 2).attempts] == [None, None, "query"]


def test_large_tables_do_not_crash_matching():
    rows = {"columns": ["n"], "rows": [[1]] * 1100}
    nearly = {"columns": ["n"], "rows": [[1.01]] * 1100}
    assert tables_match(rows, rows, False)
    assert tables_match(nearly, {"columns": ["n"], "rows": [[1.0]] * 1100}, False)


def test_matching_agrees_with_trying_every_order():
    import itertools
    import random

    from evals.scoring import _pair_up

    rng = random.Random(3)
    for _ in range(400):
        size = rng.randint(1, 5)
        links = {(g, w) for g in range(size) for w in range(size) if rng.random() < 0.45}
        brute = any(all((g, w) in links for w, g in enumerate(p)) for p in itertools.permutations(range(size)))
        assert _pair_up(list(range(size)), list(range(size)), lambda g, w: (g, w) in links) is brute  # noqa: B023


def test_guesses_cannot_be_mixed_between_shops():
    guess = {"columns": ["a", "b"], "rows": [[0, 1]]}
    assert not answers_match([guess] * 3, [t((0,)), t((1,)), t((0,))], False)
    assert answers_match([guess] * 3, [t((1,))] * 3, False)


def test_attempts_before_a_timeout_are_kept():
    from siteproof.analyst import ask
    from siteproof.llm import ModelTimeout, Reply

    class Model:
        name, replies = "m", [Reply("bad", 5, 0, 20)]

        def complete(self, instructions, conversation):
            if self.replies:
                return self.replies.pop(0)
            raise ModelTimeout("slow")

    with pytest.raises(ModelTimeout) as caught:
        ask(Model(), "q", "i", read_reply, 2)
    assert [a.reply.output_tokens for a in caught.value.attempts] == [20]
