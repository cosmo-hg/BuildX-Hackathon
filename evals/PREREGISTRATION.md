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

---

# Second locked run: the finished product

Written before the run. The first run showed direct SQL beating the typed plan, so the product became checked SQL. The first run's score belongs to that experiment. The finished product has to earn its own.

- **Locked file:** 30 new questions, SHA-256 `3c7d286a01af913b29bf0755942741711bac0c191a5e66f98fead2636d00b3f7`. Written by another fresh Claude session, told to aim harder. The builder had not opened it.
- **Blind check:** GPT-6.3 Astra answered all 25 answerable questions without seeing the references. All 25 agreed on all three shops.
- **Conditions:** `product` (what the app does, with its own row limit and step previews) and `unchecked` (the same without the allowlist). Same prompt. One run per question.
- **Models:** `gpt-6-luna` at low effort (main), `claude-haiku-5-5` (second, same family as the question author).
- **Main score:** share of all 30 questions `product` gets right, repairs included.
- **Second question:** does the checker cost accuracy? Wins and losses are listed. 30 questions can't prove the two are equal, so no such claim will be made.
- Nothing is changed after seeing results.
