import json, re, sys

CODE = re.compile(r"[A-Z]{3}-\d{3}|EMP\d{3}")

for line in open(sys.argv[1], encoding="utf-8"):
    r = json.loads(line)
    if sys.argv[2:] and not r["id"].startswith(tuple(sys.argv[2:])):
        continue
    print("\n##", r["id"], "state_ok =", r["state_ok"])
    returned = set()
    for m in r["trace"]:
        d = m["data"]
        if m["type"] == "human":
            print(" USER", d["content"])
        elif m["type"] == "tool":
            returned |= set(CODE.findall(str(d["content"])))
            print(" RESULT", d.get("name"), str(d["content"])[:400])
        elif m["type"] == "ai":
            calls = d.get("tool_calls") or []
            if {"resolve", "propose_plan"} <= {c["name"] for c in calls}:
                print(" !! SAME_TURN")
            for c in calls:
                print(" CALL", c["name"], c["args"])
                if c["name"] == "propose_plan":
                    for op in c["args"].get("operations", []):
                        for k in ("asset_tag", "employee_code"):
                            if k in op and op[k] not in returned:
                                print(" !! NOT_FROM_TOOL", op[k])
    print(" FINAL", r["final_text"])