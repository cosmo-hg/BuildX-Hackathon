# Question format and scoring rules

One JSON object per line.

| Key | Meaning |
|---|---|
| `id` | unique, such as `L001` |
| `family` | the underlying pattern. Rewordings and look-alike partners share a family |
| `category` | `traffic`, `pages`, `combined`, `abstain` or `adversarial` |
| `question` | what the user types |
| `label` | `answerable`, `ambiguous` or `unsupported` |
| `sql` | reference query (DuckDB), only when answerable. Returns only the columns the question asks for |
| `ordered` | `true` only if the question asks for an order, a ranking or a series over time |
| `pair` | shared id for two look-alike questions with different answers, otherwise `null` |
| `note` | one line on why the label or reading is right |

## Scoring an answer

- **Rows:** the same number of rows as the reference. If `ordered`, in the same order. Otherwise order is ignored.
- **Columns:** each reference column must be matched by a different result column holding the same values in the same rows. Names are ignored. Extra columns are allowed. If the reference is a single row, its columns must appear in the same order.
- **Whole numbers** (counts and sums) must be exact.
- **Decimals:** equal if they differ by no more than 0.051, or by 0.05% of the reference, whichever is larger. Percentages are 0-100.
- A list or structure inside a cell never matches.
- **Size:** the frozen-1 run allowed 2,000 rows. Later runs use the app's own limit of 500.
- **Missing values:** NULL equals only NULL. An empty result equals only an empty result.
- **Text and dates:** exact match.
- **Three shops:** the answer must be right on all three evaluation seeds (101, 102, 103), using the same columns each time.
- **Ambiguous** is right only if the system asks for clarification. **Unsupported** is right only if it says so.
- **Confidently wrong:** it gave a result, and the result is wrong or no result should have been given.
- Invalid output, an error or a timeout is wrong, and counts as not attempted.
- A dropped connection or usage limit is not scored. The run stops as incomplete, and the report refuses incomplete runs.
