# SiteProof

Ask a website's traffic and page data a question in plain English. Get an answer you can check.

An AI model writes one database query. The database works out the numbers, and a template presents them. The query is checked, run in a sealed process, and shown next to the answer, because a valid query can still answer the wrong question.

![checks](https://github.com/cosmo-hg/BuildX-Hackathon/actions/workflows/ci.yml/badge.svg)

## The result that changed the design

I built a small plan language so the AI would never write SQL. It seemed safer. Then I tested it against plain AI-written SQL on 60 locked questions. **My design lost, so I replaced it.**

| 60 locked questions, run once | gpt-6-luna | claude-haiku-5-5 | Confidently wrong |
|---|---|---|---|
| AI writes SQL | **98.3%** | **98.3%** | 0 to 1.7% |
| AI fills in my plan language | 85.0% | 88.3% | 6.7 to 11.7% |
| AI writes SQL, with extra examples | **96.7%** | **98.3%** | 0 to 1.7% |
| Plan language, with extra examples | 83.3% | 88.3% | 5.0 to 13.3% |

The last two rows are the main comparison I [committed to in advance](evals/PREREGISTRATION.md). The gap was 13.3 points for GPT (95% range 3.4 to 23.7) and 10 points for Claude (1.6 to 19.4).

The plan language couldn't say things like "slower than the average *for its own section*". Worse, the model then often returned a confident wrong answer instead of declining.

The extra examples were an experiment: two contrasting cases aimed at the most common practice mistake. They raised the plan language's practice score with GPT by 7.8 points (77 to 84 of 90). On the locked questions the change was **-1.7 points for GPT and zero for Claude**. Without a locked set, I would have reported a success.

The finished product then got its own test on 30 new questions, written to be harder:

| 30 new locked questions, run once | Right | Range the true rate could be in (95%) |
|---|---|---|
| gpt-6-luna | 30 of 30 | 88 to 100% |
| claude-haiku-5-5 | 29 of 30 | 83 to 99.9% |

### What these scores don't show

- The code, questions and reference answers were AI-generated, on made-up data. No human has independently checked the questions. GPT-6.3 answered 45 of the 73 locked answerable questions blind and agreed with every reference.
- The ranges assume the questions are independent, and say nothing about accuracy on a real website.
- On the 90 practice questions, the product scores **93%**. Real questions may do worse.
- Each question ran once, so nothing here measures run-to-run luck.
- The second model shares a family with the question author.

Rules, file hashes and changes of plan were written down [before each run](evals/PREREGISTRATION.md). The frozen code is at the tags `frozen-1` and `frozen-2`.

## Where it still fails

All six practice misses, from [the raw results](evals/results/practice-gpt-6-luna.jsonl):

| Question | What went wrong |
|---|---|
| "What are the top 10 pages by views, and their title tags?" (and one like it) | A busy page was never crawled, so its title is unknown. The AI left the page out instead of listing it |
| "Give both averages in one row" (and one like it) | Right numbers, wrong shape: two rows |
| "What is the title tag of /sale?" | Returned nothing instead of saying the page was never crawled |
| "Which of our 3 channels brings the most views?" | There are 5 channels. It asked which 3, instead of correcting the number and answering |

The first kind is the dangerous one, because the answer looks fine. The app now shows a warning whenever an answer combines traffic with crawl data.

## Try it

You need [uv](https://docs.astral.sh/uv/). No keys are needed for the recorded examples.

```bash
uv run siteproof serve
```

Open http://localhost:8080. The recorded examples replay queries a model wrote earlier, and work out the numbers fresh.

For live questions, copy `.env.example` to `.env` and fill in a model. It needs a service that accepts OpenAI-style chat completions requests.

```bash
docker compose up --build
```

On a Mac you can skip Docker: `uv run --env-file .env siteproof serve`.

### Use it from Claude Code or Codex

The agent writes the query itself, so no model key is needed. This currently works on macOS. Run it from this folder:

```bash
claude mcp add siteproof -- uv run --directory "$PWD" --extra agent siteproof mcp
```

```bash
codex mcp add siteproof -- uv run --directory "$PWD" --extra agent siteproof mcp
```

Then ask: "Using siteproof, which page had the most views in each section last month?"

## How it works

```mermaid
flowchart LR
    Q[Question] --> M[AI model]
    M -->|one SQL query| C{Allowed?}
    M -->|unclear or not in the data| D[Asks or declines]
    C -->|no: exact reason, 2 retries| M
    C -->|yes| S[Sealed process]
    S --> A[Answer, steps, SQL, warnings]
```

**Running SQL an AI wrote is the risky part.** The hackathon version passed AI-written text to a function that could run system commands. Now there are two locks:

1. **An allowlist.** DuckDB's own parser reads the query. Only three tables, about 100 functions and basic SELECT parts are allowed. Replaying 190 correct queries, it blocked none.
2. **A wall.** Each query gets its own short-lived process with time, memory and output limits. On macOS the system blocks its network, writes, other programs and your files. On Linux it runs in a container with no network and no keys.

If the app can't confirm the wall is up, live questions switch off. There is no weaker fallback. Tests try to break both locks on every pull request.

**The data is realistic in its faults.** The fictional shop has tracking parameters, redirects, repeat crawls and pages the crawl never reached. Tests check that cleaning keeps every view and that adding page facts to traffic keeps the total.

## Limits

- It answers questions about the built-in sample shop only. Connecting a real Google Analytics account is not built.
- The usage limits live in memory, so they cover one server process.
- It reports what happened. It won't explain why traffic changed or predict what will happen.

## Check the work

```bash
uv run pytest
```

```bash
uv run python -m evals.report evals/results/product-gpt-6-luna.jsonl
```

| Folder | What's in it |
|---|---|
| `siteproof/` | The product |
| `evals/` | Questions, [scoring rules](evals/FORMAT.md), raw results |
| `research/` | [The design that lost](research/README.md), still tested |
| `docs/PLAN.md` | The original plan and how it changed |
| `legacy/` | The hackathon version this grew from |

Built with Claude Code. Codex reviewed the plan, the code and the scoring, and found more than 20 real problems before the runs that count.
