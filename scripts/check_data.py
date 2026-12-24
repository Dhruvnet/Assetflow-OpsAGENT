import json
from collections import Counter
from datetime import date
from pathlib import Path

from ops_agent.agent.prompts import system_prompt
from ops_agent.data import templates as T

D = Path("data/processed/v2")


def read(p):
    return [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines() if l.strip()]


def first_user(row):
    return next(m["content"] for m in row["messages"] if m["role"] == "user")


raw = []
for p in sorted(D.glob("20*.jsonl")):
    rows = read(p)
    raw += rows
    print(p.name, len(rows), "rows")
for p in sorted(D.glob("drops_*.jsonl")):
    for d in read(p):
        print("  DROP", p.name, d["template_id"], d["reason"][:150])

counts = Counter(r["template_id"] for r in raw)
print("\nrows:", len(raw))
print("templates with 0 rows:", [t.id for t in T.TEMPLATES if not counts[t.id]])
print("templates under 4 rows:", {k: v for k, v in counts.items() if v < 4})
print("rows with old prompt:", sum(
    r["messages"][0]["content"] != system_prompt(date.fromisoformat(r["today"])) for r in raw))
print("inactive rows:", sum('"is_active": false' in str(r["messages"]) for r in raw))

evals = {first_user(r) for p in Path("data/eval_v2").glob("cases_*.jsonl") for r in read(p)}
for split in ("train", "val", "test"):
    p = D / f"{split}.jsonl"
    if p.exists():
        rows = read(p)
        print(f"{split}: {len(rows)} rows, eval overlap {sum(first_user(r) in evals for r in rows)}")

print("\n--- one sample per new template")
for tid in ("read_late", "read_status_filter", "violation_inactive_borrow", "scope_reserve_extend", "ho_mixed_codes"):
    row = next((r for r in raw if r["template_id"] == tid), None)
    print("\n##", tid, "" if row else "MISSING")
    for m in row["messages"][1:] if row else []:
        print(" ", m["role"], m.get("tool_calls") or str(m.get("content"))[:250])