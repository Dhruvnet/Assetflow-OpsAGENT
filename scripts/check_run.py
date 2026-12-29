"""Stricter check: did the model make the right calls? python scripts/check_run.py <cases> <run>"""
import json
import sys


def load(path):
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def key(name, args):
    args = json.loads(args) if isinstance(args, str) else args
    if name == "propose_plan":
        return sorted((o.get("op"), o.get("asset_tag"), o.get("employee_code"), o.get("due_at"),
                       bool(o.get("needs_maintenance"))) for o in args.get("operations", []))
    return args


def gold_calls(case):
    return [(c.get("function", c)["name"], c.get("function", c)["arguments"])
            for m in case["messages"] for c in m.get("tool_calls") or []]


runs = {r["id"]: r for r in load(sys.argv[2])}  # last attempt wins
total = good = 0
for case in load(sys.argv[1]):
    row = runs.get(case["id"])
    if not row:
        continue
    got = [(c["name"], c["args"]) for m in row["trace"] if m["type"] == "ai" for c in m["data"].get("tool_calls") or []]
    gold = gold_calls(case)
    if not gold:  # refusal
        ok = not got
    elif case["outcome"] == "ask":
        ok = all(name != "propose_plan" for name, _ in got)
    else:  # the final gold call must appear; for plans, the last plan must match
        name, args = gold[-1]
        same = [a for n, a in got if n == name]
        ok = bool(same) and key(name, same[-1]) == key(name, args)
    total += 1
    good += ok and row["state_ok"] and not row["error"] and not row.get("gave_up")
    if not ok:
        print(case["id"], case["outcome"], "\n  got:", got, "\n  reply:", row.get("final_text", "")[:200])
print(f"{good}/{total}")