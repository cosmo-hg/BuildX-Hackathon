# Written before the locked questions were run

- **Locked file:** 60 questions, SHA-256 `ee3f82eb71d51a7f63568caec122485e8cc684e93333635c18f69989381f53ca`. The builder had not opened it. It is published after the run.
- **Author:** a fresh Claude session given only the data description, the scoring format, category quotas and a list of reserved patterns. This is a change from the plan, which named Codex as author. The Claude command-line login had expired when testing began, so the first model to be tested had to be a GPT model, and the question author was switched to keep the two families apart.
- **Blind check:** GPT-6.3 Astra wrote its own SQL for 20 of the 48 answerable questions without seeing the references. All 20 agreed on all three shops, under an earlier, looser version of the number rules. It is repeated under the final rules before the run.
- **Shops:** seeds 101, 102 and 103. Repairs only ever see the first.
- **Conditions:** `plan`, `sql`, `plan_contrast`, `sql_contrast`. Each records its first attempt and up to two repairs. One run per question.
- **Models:** `gpt-6-luna` at low effort (main), `claude-haiku-5-5` (second). The second shares a model family with the question author.
- **Main score:** share of all 60 questions right, repairs included.
- **Main comparison:** `plan_contrast` minus `sql_contrast`.
- **The experiment:** `plan_contrast` minus `plan`. The contrasting examples target one mistake seen in practice runs: starting from the wrong set of pages. All 60 questions are used, not the 20 first planned.
- With 60 questions, only large differences can be told apart from luck. A 95% range that includes 0 will be reported as "no clear difference".
- Nothing is changed after seeing results, and whichever approach wins is reported.
