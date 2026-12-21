# The design that lost

`typed_plan/` is a small language of steps: filter, rank, join, add up. The AI filled in a plan, and code checked it and built the SQL. The AI could never write SQL itself.

It lost to plain AI-written SQL by 13.3 points with gpt-6-luna and 10 points with claude-haiku-5-5, on 60 locked questions.

**Why it lost**

- It couldn't express comparisons with an average, the top item in each group, or running totals. Five of the 60 questions needed one of these, and it failed all five on both models.
- When the language fell short, the model often sent a plan for a different question instead of declining. The checks passed, because the plan was valid. It just answered the wrong thing.

**What it was good for**

- Its strict rules, such as never adding up daily users, became the written definitions that both designs were given.
- Its tests found real traps in the data, such as pages that were never crawled.

The language could have been extended. Each addition would have rebuilt something SQL already does, so it was dropped.

To reproduce the comparison, check out the tag `frozen-1` and copy in `evals/questions_locked.jsonl` from the main branch. The questions were only published after the run.
