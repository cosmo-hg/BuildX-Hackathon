"""The demo site. Sample data only, no login, with limits so a public copy can't run up a bill."""

import json
import logging
import os
import threading
import time
from collections import defaultdict, deque
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from siteproof import catalog, worker
from siteproof.analyst import Analyst, never_crawled, present
from siteproof.data import build
from siteproof.llm import Model, ModelError, from_environment
from siteproof.sandbox import IsolationUnavailable, Runner, find_runner

HERE = Path(__file__).parent
EXAMPLES = json.loads((HERE / "examples.json").read_text())
RESULTS = HERE / "results.json"
HEADERS = {
    "Content-Security-Policy": "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
}
log = logging.getLogger("siteproof")


class Limits:
    """In memory, so it covers one server process. The daily cap is what protects the budget."""

    def __init__(self, per_minute: int, per_day: int):
        self.per_minute, self.per_day = per_minute, per_day
        self.recent: dict[str, deque] = defaultdict(deque)
        self.day, self.used = "", 0
        self.lock = threading.Lock()

    def take(self, visitor: str) -> str | None:
        """Use one question, or return why not."""
        now, today = time.monotonic(), time.strftime("%Y-%m-%d", time.gmtime())
        with self.lock:
            if today != self.day:
                self.day, self.used = today, 0
                self.recent.clear()
            times = self.recent[visitor]
            while times and now - times[0] > 60:
                times.popleft()
            if len(times) >= self.per_minute:
                return "That's a lot of questions at once. Wait a minute and try again."
            if self.used >= self.per_day:
                return "The demo has used its AI budget for today. The recorded examples still work."
            times.append(now)
            self.used += 1
        return None


class Question(BaseModel):
    question: str = Field(min_length=3, max_length=300)


def create_app(model: Model | None = None, database: Path | None = None, runner: Runner | None = None) -> FastAPI:
    model = model or from_environment()
    database = database or Path(os.getenv("SITEPROOF_DB", "data/shop.duckdb"))
    limits = Limits(int(os.getenv("SITEPROOF_PER_MINUTE", "6")), int(os.getenv("SITEPROOF_PER_DAY", "200")))

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if not database.exists():
            database.parent.mkdir(parents=True, exist_ok=True)
            build(database, keep_raw=False)
        # Only for the recorded examples, whose SQL ships with the app. Live SQL goes to the sealed runner.
        app.state.examples = worker.connect(str(database))
        app.state.uncrawled = never_crawled(lambda sql: worker.run(app.state.examples, sql))
        app.state.runner = runner
        if model and get_runner() is None:
            log.warning("live questions are off until AI-written SQL can run sealed")
        yield
        app.state.examples.close()

    app = FastAPI(title="SiteProof", lifespan=lifespan, docs_url=None, redoc_url=None)

    def get_runner() -> Runner | None:
        """Looks again when there is none yet, because the worker container may start after this one."""
        if app.state.runner is None:
            app.state.runner = find_runner(database)
        return app.state.runner

    @app.middleware("http")
    async def secure(request: Request, call_next):
        response = await call_next(request)
        response.headers.update(HEADERS)
        return response

    @app.get("/api/about")
    def about():
        return {
            "live": model is not None and get_runner() is not None,
            "model": model.name if model else None,
            "first_day": str(catalog.FIRST_DAY),
            "last_day": str(catalog.LAST_DAY),
            "examples": [{k: e.get(k) for k in ("id", "question", "pair")} for e in EXAMPLES],
            "results": json.loads(RESULTS.read_text()) if RESULTS.exists() else None,
        }

    @app.get("/api/examples/{name}")
    def example(name: str):
        """The reply was recorded. The numbers are worked out now."""
        found = next((e for e in EXAMPLES if e["id"] == name), None)
        if found is None:
            raise HTTPException(404, "No such example.")
        reply = found["reply"]
        base = {"question": found["question"], "recorded": found["model"], "attempts": 1, "kind": reply["kind"]}
        if reply["kind"] != "query":
            return base | {"message": reply.get("question") or reply["reason"]}
        result = worker.run(app.state.examples.cursor(), reply["sql"], steps=True)
        return base | {
            "result": present(reply["reading"], reply["sql"], json.loads(worker.as_json(result)), app.state.uncrawled)
        }

    @app.post("/api/ask")
    def ask(body: Question, request: Request):
        if model is None or get_runner() is None:
            raise HTTPException(503, "Live questions are off here, so only the recorded examples work.")
        refusal = limits.take(request.client.host if request.client else "unknown")
        if refusal:
            raise HTTPException(429, refusal)
        try:
            outcome = Analyst(model, app.state.runner).ask(body.question)
        except (ModelError, IsolationUnavailable) as error:
            log.warning("no answer: %s", error)
            raise HTTPException(
                502, "Something behind the demo didn't respond. Try again, or use an example."
            ) from error
        last = outcome.last
        log.info(
            "asked kind=%s attempts=%d seconds=%.1f output_tokens=%d",
            last.kind,
            len(outcome.attempts),
            sum(a.reply.seconds for a in outcome.attempts),
            sum(a.reply.output_tokens for a in outcome.attempts),
        )
        base = {"question": body.question, "recorded": None, "attempts": len(outcome.attempts)}
        if last.kind == "query":
            return base | {"kind": "query", "result": present(last.message, last.sql, last.result, app.state.uncrawled)}
        if last.kind:
            return base | {"kind": last.kind, "message": last.message}
        return base | {"kind": "failed", "message": "I couldn't write a valid query for that, so I won't guess."}

    @app.get("/healthz")
    def health():
        return {"ok": True}

    @app.get("/")
    def home():
        return FileResponse(HERE / "static" / "index.html")

    app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")
    return app
