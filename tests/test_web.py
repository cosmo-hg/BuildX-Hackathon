import json

import pytest
from fastapi.testclient import TestClient

from evals.scoring import tables_match
from siteproof import web, worker
from siteproof.analyst import present
from siteproof.llm import ModelError, Reply
from siteproof.web import EXAMPLES, create_app


class Scripted:
    name = "scripted"

    def __init__(self, *replies):
        self.replies, self.seen = list(replies), []

    def complete(self, instructions, conversation):
        self.seen.append(conversation)
        reply = self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]
        if isinstance(reply, Exception):
            raise reply
        return Reply(reply if isinstance(reply, str) else json.dumps(reply), 0.1)


GOOD = {
    "kind": "query",
    "reading": "Count pages.",
    "sql": "WITH p AS (SELECT path FROM pages) SELECT COUNT(*) AS n FROM p",
}
BAD = GOOD | {"sql": "SELECT revenue FROM pages"}


class InProcess:
    """Stands in for the sealed runner, so the web tests also run on Linux. The SQL here is ours."""

    def __init__(self, database):
        self.con = worker.connect(str(database))

    def run(self, sql, max_rows=500, steps=False):
        return json.loads(worker.as_json(worker.run(self.con.cursor(), sql, max_rows, steps)))


@pytest.fixture()
def client(shop, monkeypatch):
    for name in ("SITEPROOF_LLM_API_KEY", "SITEPROOF_LLM_MODEL", "SITEPROOF_WORKER"):
        monkeypatch.delenv(name, raising=False)

    def make(model=None):
        return TestClient(create_app(model, shop, InProcess(shop)))

    return make


def ask(c, question="How many pages are there?"):
    return c.post("/api/ask", json={"question": question})


def test_works_without_any_ai_key(client):
    with client() as c:
        assert c.get("/").status_code == 200
        assert c.get("/api/about").json()["live"] is False
        assert ask(c).status_code == 503
        for example in EXAMPLES:
            data = c.get(f"/api/examples/{example['id']}").json()
            assert data["kind"] == example["reply"]["kind"]
            if data["kind"] == "query":
                assert data["result"]["rows"] and data["result"]["sql"]


def test_answers_with_evidence(client):
    with client(Scripted(GOOD)) as c:
        data = ask(c).json()
        assert data["result"]["rows"] == [[49]]
        assert [(s["name"], s["count"]) for s in data["result"]["steps"]] == [("p", 49)]
        assert data["result"]["answer"] == "n: 49."


def test_repairs_a_bad_query_using_the_exact_error(client):
    model = Scripted(BAD, GOOD)
    with client(model) as c:
        data = ask(c).json()
    assert data["kind"] == "query" and data["attempts"] == 2
    assert "revenue" in model.seen[1] and "exact problem" in model.seen[1]


def test_gives_up_instead_of_guessing(client):
    model = Scripted(BAD)
    with client(model) as c:
        data = ask(c).json()
    assert data["kind"] == "failed" and len(model.seen) == 3


def test_model_outage_is_reported(client):
    with client(Scripted(ModelError("secret detail"))) as c:
        response = ask(c)
    assert response.status_code == 502 and "secret" not in response.text


def test_limits(client, monkeypatch):
    monkeypatch.setenv("SITEPROOF_PER_MINUTE", "2")
    with client(Scripted(GOOD)) as c:
        assert [ask(c).status_code for _ in range(3)] == [200, 200, 429]
    monkeypatch.setenv("SITEPROOF_PER_DAY", "1")
    with client(Scripted(GOOD)) as c:
        assert [ask(c).status_code for _ in range(2)] == [200, 429]


def test_long_questions_are_refused_before_reaching_the_model(client):
    model = Scripted(GOOD)
    with client(model) as c:
        assert ask(c, "x" * 301).status_code == 422
    assert model.seen == []


def test_live_questions_are_off_without_a_wall(shop, monkeypatch):
    monkeypatch.setattr(web, "find_runner", lambda database: None)
    model = Scripted(GOOD)
    with TestClient(create_app(model, shop)) as c:
        assert c.get("/api/about").json()["live"] is False
        assert ask(c).status_code == 503
        assert c.get("/api/examples/rank-then-filter").json()["result"]["rows"]
    assert model.seen == []


J = "date BETWEEN '2026-06-01' AND '2026-06-30'"
P = f"WITH x AS (SELECT p.*, COALESCE((SELECT SUM(views) FROM traffic t WHERE t.path = p.path AND {J}), 0)::BIGINT AS v FROM pages p)"
EXPECTED = {
    "rank-then-filter": f"{P} SELECT path, v FROM (SELECT * FROM x ORDER BY v DESC, path LIMIT 10) WHERE description IS NULL ORDER BY v DESC",
    "filter-then-rank": f"{P} SELECT path, v FROM x WHERE description IS NULL ORDER BY v DESC, path LIMIT 10",
    "slow-for-section": "SELECT path, load_ms, a FROM (SELECT *, AVG(load_ms) OVER (PARTITION BY section) AS a FROM pages) WHERE load_ms > a",
    "losing-pages": "SELECT path, (SUM(views) FILTER (date > '2026-05-31') - SUM(views) FILTER (date BETWEEN '2026-05-02' AND '2026-05-31')) AS c "
    "FROM (SELECT * FROM traffic UNION ALL SELECT DATE '2026-06-30', path, 'none', 'none', 0, 0, 0 FROM pages) JOIN pages USING (path) "
    "WHERE indexable GROUP BY 1 ORDER BY c, path LIMIT 5",
    "wasted-views": f"SELECT 100.0 * SUM(views) FILTER (path IN (SELECT path FROM pages WHERE NOT indexable)) / SUM(views) FROM traffic WHERE {J}",
}


@pytest.mark.parametrize("name", EXPECTED)
def test_recorded_examples_are_right(client, con, name):
    """A model wrote these queries, so check each against SQL written separately."""
    with client() as c:
        got = c.get(f"/api/examples/{name}").json()["result"]
    want = [list(r) for r in con.execute(EXPECTED[name]).fetchall()]
    ordered = name not in ("slow-for-section",)
    assert tables_match(got, {"columns": ["x"] * len(want[0]), "rows": want}, ordered)


def test_half_the_traffic_example(client, con):
    totals = [
        v
        for (v,) in con.execute(f"SELECT SUM(views) v FROM traffic WHERE {J} GROUP BY path ORDER BY v DESC").fetchall()
    ]
    count = next(n for n in range(1, 60) if sum(totals[:n]) * 2 >= sum(totals))
    with client() as c:
        assert c.get("/api/examples/half-the-traffic").json()["result"]["rows"] == [[count]]


@pytest.mark.parametrize(
    "value, text",
    [(0.04, "0.0400"), (13.7326, "13.73"), (1601.875, "1,601.9"), (0.0, "0"), (None, "nothing"), (9167, "9,167")],
)
def test_small_numbers_are_not_rounded_away(value, text):
    result = {"columns": ["x"], "rows": [[value]], "tables": []}
    assert present("r", "s", result, [])["answer"] == f"x: {text}."
