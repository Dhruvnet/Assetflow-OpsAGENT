from ops_agent.eval.metrics import load, score

cases = load("data/processed/v2/test.jsonl")
rows = load("data/eval_v3/runs/full_vllm_tuned.jsonl")
for cid, row in rows.items():
    if row.get("error"):
        continue
    s = score(cases[cid], row)
    if s["success"]:
        continue
    print(f"\n=== {cid} wrong_approved={s['wrong_approved']}")
    for m in row["trace"]:
        if m["type"] != "system":
            d = m["data"]
            print(m["type"], str(d.get("content"))[:300], [(c["name"], c["args"]) for c in d.get("tool_calls", [])])