"""Would the checker have blocked anything good? Replays every SQL answer from the frozen run through it.

uv run python -m evals.replay
"""

import json
import tempfile
from pathlib import Path

from siteproof import worker
from siteproof.data import build

RESULTS = Path(__file__).parent / "results"


def main() -> None:
    right = blocked = wrong = 0
    with tempfile.TemporaryDirectory() as folder:
        con = worker.connect(str(build(Path(folder) / "shop.duckdb", 101, keep_raw=False)))
        for file in sorted(RESULTS.glob("locked-*.jsonl")):
            for row in map(json.loads, file.read_text().splitlines()):
                last = row["attempts"][-1]
                if not row["approach"].startswith("sql") or last["kind"] != "query":
                    continue
                reply = last["reply"]
                result = worker.run(con, json.loads(reply[reply.find("{") : reply.rfind("}") + 1])["sql"])
                right += last["correct"]
                wrong += not last["correct"]
                if last["correct"] and "error" in result:
                    blocked += 1
                    print(row["id"], row["model"], result["error"])
        con.close()
    print(f"{right} correct queries replayed, {blocked} blocked by the checker ({wrong} wrong ones ignored)")


if __name__ == "__main__":
    main()
