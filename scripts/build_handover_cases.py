"""10 fresh handover cases for the bare-list fix. Run from repo root: python -m scripts.build_handover_cases"""
import json
from pathlib import Path

DIR = Path("data/processed")
SYSTEM = json.loads((DIR / "test_2030-03-11.jsonl").read_text(encoding="utf-8").splitlines()[0])["messages"][0]


def out(tag, emp, day):
    return {"op": "checkout", "asset_tag": tag, "employee_code": emp, "due_at": f"2030-03-{day}T18:00:00"}


def back(tag, fix=False, note=""):
    return {"op": "return", "asset_tag": tag, "condition_note": note, "needs_maintenance": fix}


# text, employees to resolve, assets to resolve, operations
CASES = [
    ("CAM-003 is back with a cracked lens, needs repair. Priya Nair takes the Sony A7 III till friday",
     ["Priya Nair"], ["CAM-003", "Sony A7 III"], [back("CAM-003", True, "cracked lens"), out("CAM-001", "EMP006", 15)]),
    ("SEN-001 returned, no issues. give Sam Fernandes LAP-004 for 3 days",
     ["Sam Fernandes"], ["SEN-001", "LAP-004"], [back("SEN-001"), out("LAP-004", "EMP008", 14)]),
    ("Amit Shah dropped off VEH-001, all fine. Riya Desai takes VEH-002 till tomorrow",
     ["Riya Desai"], ["VEH-001", "VEH-002"], [back("VEH-001"), out("VEH-002", "EMP007", 12)]),
    ("got LAP-002 back, screen is broken so send it for repair. also SEN-002 came back ok",
     [], ["LAP-002", "SEN-002"], [back("LAP-002", True, "screen broken"), back("SEN-002")]),
    ("Riya Sharma takes the Canon EOS R6 till wed, Amit Verma takes the ThinkPad till thursday",
     ["Riya Sharma", "Amit Verma"], ["Canon EOS R6", "ThinkPad"],
     [out("CAM-002", "EMP001", 13), out("LAP-003", "EMP003", 14)]),
    ("VEH-001 back. CAM-003 back too. Sam Fernandes gets the Sony A7 III for 5 days",
     ["Sam Fernandes"], ["VEH-001", "CAM-003", "Sony A7 III"],
     [back("VEH-001"), back("CAM-003"), out("CAM-001", "EMP008", 16)]),
    ("SEN-002 is back. EMP007 takes CAM-002 and EMP008 takes LAP-003, both till friday",
     ["EMP007", "EMP008"], ["SEN-002", "CAM-002", "LAP-003"],
     [back("SEN-002"), out("CAM-002", "EMP007", 15), out("LAP-003", "EMP008", 15)]),
    ("LAP-002 returned, battery is dead, needs repair. Priya Nair takes LAP-004 for 7 days",
     ["Priya Nair"], ["LAP-002", "LAP-004"], [back("LAP-002", True, "dead battery"), out("LAP-004", "EMP006", 18)]),
    ("SEN-001 and CAM-003 are back, both good. VEH-002 to Amit Verma till thursday",
     ["Amit Verma"], ["SEN-001", "CAM-003", "VEH-002"],
     [back("SEN-001"), back("CAM-003"), out("VEH-002", "EMP003", 14)]),
    ("EMP008 takes VEH-002 for 3 days, EMP003 takes CAM-001 till tomorrow, and VEH-001 is back",
     ["EMP008", "EMP003"], ["VEH-002", "CAM-001", "VEH-001"],
     [out("VEH-002", "EMP008", 14), out("CAM-001", "EMP003", 12), back("VEH-001")]),
]


def after(op):
    if op["op"] == "checkout":
        return {"status": "CHECKED_OUT", "holder": op["employee_code"]}
    return {"status": "MAINTENANCE" if op["needs_maintenance"] else "AVAILABLE", "holder": None}


def build(flat):
    def call(name, args):
        fn = {"name": name, "arguments": args}
        return {"role": "assistant", "content": "",
                "tool_calls": [fn if flat else {"type": "function", "function": fn}]}

    return [{"id": f"ho2-{i:02d}", "template_id": f"ho2_{i:02d}", "category": "handover", "today": "2030-03-11",
             "outcome": "plan", "facts": [],
             "expected_state": {o["asset_tag"]: after(o) for o in ops},
             "messages": [SYSTEM, {"role": "user", "content": text},
                          call("resolve", {"employees": emps, "assets": assets}),
                          call("propose_plan", {"operations": ops})]}
            for i, (text, emps, assets, ops) in enumerate(CASES, 1)]


for name, flat in (("ho2", False), ("ho2_scripted", True)):
    path = DIR / f"{name}_2030-03-11.jsonl"
    path.write_text("".join(json.dumps(r) + "\n" for r in build(flat)), encoding="utf-8")
    print(path, len(CASES))