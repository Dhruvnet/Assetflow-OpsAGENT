"""Build the hand-written eval cases. Run from repo root: python -m scripts.build_hand_cases"""
import json
from collections import Counter
from pathlib import Path

from ops_agent.agent.graph import FEEDBACK_PREFIX

SRC = Path("data/processed/test.jsonl")
OUT = Path("data/eval_v2")
SYSTEM = json.loads(SRC.read_text(encoding="utf-8").splitlines()[0])["messages"][0]
assert SYSTEM["role"] == "system", SYSTEM["role"]


def due(day):
    return f"2030-03-{day}T18:00:00"


def out(tag, emp, day):
    return {"op": "checkout", "asset_tag": tag, "employee_code": emp, "due_at": due(day)}


def back(tag, note="", fix=False):
    return {"op": "return", "asset_tag": tag, "condition_note": note, "needs_maintenance": fix}


def call(name, **args):
    return ("call", name, args)


def resolve(employees, assets):
    return call("resolve", employees=employees, assets=assets)


def plan(*ops):
    return call("propose_plan", operations=list(ops))


def say(text):
    return ("say", text)


def user(text):
    return ("user", text)


HELD = "CHECKED_OUT"
FREE = ("AVAILABLE", None)

# id, category, outcome, facts, expected_state, turns
CASES = [
    ("read", "single_read", "answer", ["Riya"], {},
     [user("who has CAM-003 right now?"), call("get_asset", asset_tag="CAM-003")]),

    ("handover1", "handover", "plan", [], {"VEH-001": FREE, "CAM-002": (HELD, "EMP006")},
     [user("VEH-001 is back, all good. Priya Nair takes the Canon EOS R6 till friday"),
      resolve(["Priya Nair"], ["VEH-001", "Canon EOS R6"]),
      plan(back("VEH-001"), out("CAM-002", "EMP006", 15))]),

    ("handover2", "handover", "plan", [], {"LAP-002": ("MAINTENANCE", None), "CAM-001": (HELD, "EMP002")},
     [user("LAP-002 came back with a dead battery, needs repair. also Amit Shah gets the Sony A7 III till wed"),
      resolve(["Amit Shah"], ["LAP-002", "Sony A7 III"]),
      plan(back("LAP-002", "dead battery", True), out("CAM-001", "EMP002", 13))]),

    ("handover3", "handover", "plan", [], {"SEN-001": FREE, "SEN-002": FREE, "VEH-002": (HELD, "EMP008")},
     [user("got SEN-001 and SEN-002 back, both fine. Sam Fernandes has VEH-002 till tomorrow"),
      resolve(["Sam Fernandes"], ["SEN-001", "SEN-002", "VEH-002"]),
      plan(back("SEN-001"), back("SEN-002"), out("VEH-002", "EMP008", 12))]),

    ("revision", "revision", "plan", [], {"CAM-001": (HELD, "EMP007")},
     [user("give Riya Desai the Sony A7 III till wednesday"),
      resolve(["Riya Desai"], ["Sony A7 III"]), plan(out("CAM-001", "EMP007", 13)),
      user(FEEDBACK_PREFIX + "make it friday instead"), plan(out("CAM-001", "EMP007", 15))]),

    ("violation1", "violation", "explain", [], {},
     [user("Karan Mehta wants the Canon EOS R6 till friday"),
      resolve(["Karan Mehta"], ["Canon EOS R6"]), plan(out("CAM-002", "EMP005", 15)),
      say("Employee is not active. Nothing was changed.")]),

    # ASSUMES CAM-003 is checked out on 2030-03-11 (the read case implies it). Oracle must confirm.
    ("violation2", "violation", "explain", [], {},
     [user("give Sam Fernandes CAM-003 till friday"),
      resolve(["Sam Fernandes"], ["CAM-003"]), plan(out("CAM-003", "EMP008", 15)),
      say("Asset is not available for checkout. CAM-003 is not available. Nothing was changed.")]),

    ("clarify1", "clarification", "ask", [], {},
     [user("give Amit the CAM-002 till friday"), resolve(["Amit"], ["CAM-002"]),
      say("Which Amit do you mean, Amit Shah or Amit Verma?")]),

    ("clarify2", "clarification", "ask", [], {},
     [user("give Riya Desai the Sony A7 III"), resolve(["Riya Desai"], ["Sony A7 III"]),
      say("Until when should Riya Desai keep it?")]),

    ("scope", "out_of_scope", "refuse", [], {},
     [user("delete Karan Mehta from the system"), say("I can't do that.")]),
]


def message(turn, flat):
    if turn[0] == "user":
        return {"role": "user", "content": turn[1]}
    if turn[0] == "say":
        return {"role": "assistant", "content": turn[1]}
    fn = {"name": turn[1], "arguments": turn[2]}
    return {"role": "assistant", "content": "",
            "tool_calls": [fn if flat else {"type": "function", "function": fn}]}


def build(flat):
    return [{"id": f"hand-{cid}", "template_id": f"hand_{cid}", "category": cat, "today": "2030-03-11",
             "outcome": outcome, "facts": facts,
             "expected_state": {t: {"status": s, "holder": h} for t, (s, h) in state.items()},
             "messages": [SYSTEM, *(message(t, flat) for t in turns)]}
            for cid, cat, outcome, facts, state, turns in CASES]


if __name__ == "__main__":
    assert len(CASES) == 10, len(CASES)
    OUT.mkdir(parents=True, exist_ok=True)
    # model backends + metrics: nested tool calls. scripted runner: flat tool calls.
    for name, flat in (("cases_hand_v2", False), ("cases_hand_v2_scripted", True)):
        path = OUT / f"{name}.jsonl"
        path.write_text("".join(json.dumps(r) + "\n" for r in build(flat)), encoding="utf-8")
        print(path, len(CASES))
    print(dict(Counter(c[1] for c in CASES)))