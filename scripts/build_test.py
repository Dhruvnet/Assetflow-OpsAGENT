"""Write a held-out test set without touching train/val. Usage: python -m scripts.build_test YYYY-MM-DD"""
import json
import sys

from ops_agent.data.build_dataset import DATA, OUT, TEST_IDS, norms, to_chat, tool_schemas


def rows(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


day = sys.argv[1]
seen = set().union(*(norms(r) for n in ("train", "val") for r in rows(OUT / f"{n}.jsonl")))
tools, kept = tool_schemas(), []
for row in rows(OUT / "test_raw" / f"{day}.jsonl"):
    text = norms(row)
    if row["template_id"].startswith(("t2_", "mgr_t2_")) and not text & seen:
        kept.append(to_chat(row, tools))
        seen |= text

assert kept, "no test rows, check the date and TEST_IDS"
out = DATA / "eval_v3" / f"test_{day}.jsonl"
out.parent.mkdir(exist_ok=True)
with out.open("x", encoding="utf-8") as f:  # "x": never overwrite a frozen test set
    f.writelines(json.dumps(r) + "\n" for r in kept)
print(f"{len(kept)} rows, {len({r['template_id'] for r in kept})} templates -> {out}")