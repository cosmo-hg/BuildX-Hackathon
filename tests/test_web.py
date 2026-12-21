import json

import pytest
from fastapi.testclient import TestClient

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


COUNT = {"op": "aggregate", "measures": [{"name": "n", "fn": "count"}]}
GOOD = {"kind": "query", "reading": "Count pages.", "start": {"source": "pages"}, "steps": [COUNT]}
BAD = GOOD | {"steps": [{"op": "filter", "where": [{"field": "revenue", "test": ">", "value": 1}]}]}


@pytest.fixture()
def client(shop, monkeypatch):
    for name in ("SITEPROOF_LLM_API_KEY", "SITEPROOF_LLM_MODEL"):
        monkeypatch.delenv(name, raising=False)

    def make(model=None):
        return TestClient(create_app(model, shop))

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
            assert data["kind"] == example["plan"]["kind"]
            if data["kind"] == "query":
                assert data["result"]["rows"] and data["result"]["steps"]


def test_answers_with_evidence(client):
    with client(Scripted(GOOD)) as c:
        data = ask(c).json()
        assert data["result"]["rows"] == [[49]]
        assert [s["rows"] for s in data["result"]["steps"]] == [49, 1]


def test_repairs_a_bad_plan_using_the_exact_error(client):
    model = Scripted(BAD, GOOD)
    with client(model) as c:
        data = ask(c).json()
    assert data["kind"] == "query" and data["attempts"] == 2
    assert "no field 'revenue'" in model.seen[1]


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
