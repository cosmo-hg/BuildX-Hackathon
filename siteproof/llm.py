"""Model adapters. The web app uses any OpenAI-compatible endpoint. The CLI adapters exist for evaluation."""

import json
import os
import subprocess
import tempfile
import time
from dataclasses import dataclass
from typing import Protocol

import httpx


class ModelError(RuntimeError):
    """The model could not be reached or gave nothing usable."""


class ModelTimeout(ModelError):
    """The model took too long. In evaluation this counts as a wrong answer, unlike a dropped connection."""

    attempts: list = []  # what was tried before the timeout


@dataclass
class Reply:
    text: str
    seconds: float
    input_tokens: int = 0
    output_tokens: int = 0


class Model(Protocol):
    name: str

    def complete(self, instructions: str, conversation: str) -> Reply: ...


class HttpModel:
    def __init__(self, base_url: str, api_key: str, model: str):
        self.name = model
        self.client = httpx.Client(
            base_url=base_url.rstrip("/"), headers={"Authorization": f"Bearer {api_key}"}, timeout=60
        )

    def complete(self, instructions: str, conversation: str) -> Reply:
        body = {
            "model": self.name,
            "messages": [{"role": "system", "content": instructions}, {"role": "user", "content": conversation}],
        }
        began = time.monotonic()
        try:
            response = self.client.post("/chat/completions", json=body)
            response.raise_for_status()
            data = response.json()
            text = data["choices"][0]["message"]["content"]
        except (httpx.HTTPError, KeyError, IndexError, ValueError) as error:
            raise ModelError(f"model request failed: {type(error).__name__}") from error
        if not text:
            raise ModelError("the model returned an empty reply")
        usage = data.get("usage") or {}
        return Reply(
            text, time.monotonic() - began, usage.get("prompt_tokens") or 0, usage.get("completion_tokens") or 0
        )


def _run(command: list[str], prompt: str, timeout: float) -> tuple[str, float]:
    began = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="siteproof-") as empty:
        try:
            done = subprocess.run(
                command, input=prompt, capture_output=True, text=True, timeout=timeout, cwd=empty, check=False
            )
        except subprocess.TimeoutExpired as error:
            raise ModelTimeout(f"{command[0]} timed out") from error
    if done.returncode != 0:
        raise ModelError(f"{command[0]} failed: {(done.stderr or done.stdout).strip()[-300:]}")
    return done.stdout, time.monotonic() - began


class CodexModel:
    """One fresh Codex session per call, in an empty folder. A reply that used any tool is thrown away."""

    def __init__(self, model: str, effort: str = "low", timeout: float = 180):
        self.name, self.effort, self.timeout = model, effort, timeout

    def complete(self, instructions: str, conversation: str) -> Reply:
        command = ["codex", "exec", "--ephemeral", "--ignore-user-config", "--ignore-rules", "--skip-git-repo-check"]
        command += ["--sandbox", "read-only", "--disable", "shell_tool", "--disable", "apps", "--json"]
        command += ["-m", self.name, "-c", f"model_reasoning_effort={self.effort}", "-"]
        out, seconds = _run(command, f"{instructions}\n\n{conversation}", self.timeout)
        text, usage = "", {}
        for line in out.splitlines():
            if not line.startswith("{"):
                continue
            event = json.loads(line)
            item = event.get("item") or {}
            if item.get("type") == "agent_message":
                text = item.get("text", "")
            elif item and item.get("type") not in ("reasoning", "error"):
                raise ModelError(f"the model used a tool ({item.get('type')}), so this reply doesn't count")
            usage = event.get("usage") or usage
        if not text:
            raise ModelError("codex returned no message")
        return Reply(text, seconds, usage.get("input_tokens", 0), usage.get("output_tokens", 0))


class ClaudeModel:
    """One fresh Claude Code session per call, with every tool and all personal settings switched off."""

    def __init__(self, model: str, timeout: float = 180):
        self.name, self.timeout = model, timeout

    def complete(self, instructions: str, conversation: str) -> Reply:
        command = ["claude", "-p", "--model", self.name, "--restricted", "--tools", "", "--strict-mcp-config"]
        command += ["--no-session-persistence", "--output-format", "json", "--system-prompt", instructions]
        out, seconds = _run(command, conversation, self.timeout)
        data = json.loads(out)
        if data.get("is_error") or not data.get("result"):
            raise ModelError(f"claude failed: {data.get('result')}")
        usage = data.get("usage") or {}
        read = sum(
            usage.get(k) or 0 for k in ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")
        )
        return Reply(data["result"], seconds, read, usage.get("output_tokens") or 0)


def from_environment() -> HttpModel | None:
    """The model for the web app, or None if no key is set. Then only recorded examples are available."""
    key, model = os.getenv("SITEPROOF_LLM_API_KEY"), os.getenv("SITEPROOF_LLM_MODEL")
    if not key or not model:
        return None
    return HttpModel(os.getenv("SITEPROOF_LLM_BASE_URL", "https://api.openai.com/v1"), key, model)
