# Project plan

> **What happened:** the plan's main idea, a typed plan language, lost its own test. The product switched to checked SQL run in a sealed process, which the Safety section below originally ruled out for the web app. The plan is kept as written. See the [README](../README.md) for the outcome.

Working name: **SiteProof**. It answers plain-English questions about a website's traffic and page health, shows how it got every number, says when it can't answer, and publishes how often it is right.

This is the rebuild of a hackathon project (tag `hackathon`). The plan was argued out between Claude and Codex (GPT-6.3 Astra, high). See "Decisions".

## The demo to remember

- "Which of my 10 most visited pages have no meta description?" ranks first, then filters.
- "What are my 10 most visited pages with no meta description?" filters first, then ranks.

They look alike and have different answers. The demo shows both plans, results and supporting rows.

## How a question is answered

1. One AI call turns the question into a typed plan: an ordered list of steps, or `clarify`, or `unsupported`.
2. Code rejects invalid operations and incompatible fields. It never silently edits a plan to make it run. It shows how the question was interpreted, because a valid plan can still misread the user.
3. An invalid plan goes back with the exact error, at most 2 times. Then the system refuses.
4. Code compiles the plan to parameterised DuckDB SQL. The AI never supplies executable text.
5. A template writes the answer. The AI never writes a number.
6. Evidence is shown: plan, SQL, rows, dates, and pages that couldn't be matched.

Stack: Python 3.12, FastAPI, Pydantic, DuckDB, one web page served by the same app, Docker, GitHub Actions.

## Data

- **Main:** a seeded fictional shop with GA4-shaped traffic and a Screaming-Frog-shaped crawl. It has planted faults: duplicates, redirects, trailing slashes, tracking parameters and uncrawled pages. Always labelled synthetic.
- **Other seeds** of the same shop, so an accidentally correct plan fails.
- **External:** daily Wikipedia pageviews (CC0) for a fixed article list, plus facts from pinned revisions. It has different metrics, so it is an external check, not proof of generalisation.

Join rules: every table declares its grain. One resolved crawl record per URL. Joining must preserve additive totals. Summing distinct users across days or pages is rejected. "Not crawled" is never reported as "missing description".

## Accuracy test

- 150 questions, 90 for development and 60 locked, split by question family so paraphrases stay together. Traffic 30, page health 30, combined 50, ambiguous or unsupported 25, adversarial 15.
- Each is pre-labelled answerable, ambiguous or unsupported, and as expressible in the plan language or not. Reference answers come from independently written SQL.
- Ordering, ties, tolerance and null rules are fixed before scoring.
- Reported: accuracy on all answerable questions, accuracy among attempted, coverage, clarification accuracy, refusal accuracy, confidently wrong rate, joint score on look-alike pairs, time, tokens.
- Compared with the same model, data and definitions, and the same right to abstain:
  1. direct SQL, one attempt
  2. typed plan, one attempt
  3. direct SQL with up to 2 error-feedback retries
  4. typed plan with up to 2 validation-feedback retries
- Uncertainty comes from resampling question families. Repeated runs are never counted as separate questions.
- Prompts, models and scoring are frozen in a commit before the locked set runs. CI uses development questions only.
- **Results are published whichever approach wins.** If direct SQL wins on accuracy, the README says so.

## How the first evaluation is run

- One question per fresh model call. Questions are never batched, because look-alike pairs would give each other away.
- One repetition. So no claim is made about run-to-run stability.
- Two model conversations per question (direct SQL, typed plan). Each records its first attempt and any repairs, which gives all four score columns.
- Order of approaches is randomised from a fixed seed. Model, prompts and tool version are pinned. Every response is cached and interrupted runs resume.
- Calls run outside the repository with tools switched off, so the model can't look up answers.
- **Separate authors.** Claude builds the system and writes the 90 development questions. A **fresh** Codex session writes the 60 locked questions and their reference SQL. It receives only the data schema, metric definitions, benchmark format, category quotas and reserved question-family boundaries. It receives no implementation, development examples or planner prompts. The builder doesn't open them, or their results, until everything is frozen in a commit. The planner under test is a Claude model, so it isn't answering questions its own family wrote.
- **Blind check.** A separate model session writes its own SQL for 20 locked questions without seeing the references. Results are compared on three seeds. Disagreements are counted in the README, and unresolved questions are removed before the freeze.
- Tiny hand-worked fixtures cover ranking, missing data, joins and date edges.

Disclosure that must appear beside the score:

> The implementation, benchmark questions and reference SQL were AI-generated. Evaluation uses synthetic data and automated reference checks. The benchmark has not been independently validated by a human and may contain correlated errors or authoring bias.

## The AI experiment

Take one real failure seen in development (expected: operation order), design one fix (contrastive examples), and measure gains and regressions on 20 locked questions. Before unlocking, commit both original and intervention prompts, the intervention subset, scoring rules and evaluation configuration. Execute all conditions without inspecting intermediate results or modifying either prompt. A negative result is published too.

## Safety

- Model-written SQL, AI-written reference SQL, blind-check SQL and the original hackathon logic run only in throwaway isolated workers: no network, credentials or host files, with time and memory limits. Neither is reachable from the web app. If isolation can't be verified by tests on the machine, those runs are skipped, never downgraded.
- The public demo has sample data only, rate limits, a daily spending cap, and recorded examples that work with no AI key.

## Stages

First release:

1. Data and catalogue. Exit: joins proven safe.
2. Plan language and compiler, no AI. Exit: hand-written plans correct, including the look-alike pair.
3. Accuracy test. Exit: 90 development questions, 60 locked, blind check done, isolation tests passing.
4. AI planner with repair. Exit: scored on 20 representative development questions, failures grouped by cause.
5. Freeze everything including the experiment, then run all conditions on the locked set once.
6. Web demo with recorded examples, tests on every change, Docker file.
7. README led by results and a failure gallery.

Later, in this order: second model, human check of the questions, public hosting, Wikipedia external check, original design on its nine questions, thin MCP plug-in for Claude Code and Codex.

If short of time, cut the experiment first, then reduce the locked run to 30 preselected questions and say so. Never cut stages 2, 3 or 6.

## Not building

Multiple agents, vector search, model training, billing, large dashboards, traffic-gain predictions, open-ended "why did traffic drop?" investigation, live GA4 connection.

## Decisions

| Topic | Outcome |
|---|---|
| Typed plan over AI-written SQL | Both proposed it independently |
| Original design as a baseline | Codex: keep it out of the controlled comparison. Accepted |
| Four-way comparison separating plan from retries | Codex. Accepted |
| Synthetic data first, 150 questions, hosted model first | Claude. Codex conceded |
| Investigation mode | Claude proposed, Codex rejected. Dropped |
| MCP plug-in | Codex sees little hiring signal. Moved to last, kept because the owner asked for agent access |
| Who writes the locked questions | Codex warned the builder must not see them. Resolved by having Codex write them |
