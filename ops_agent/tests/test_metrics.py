import pytest
import json 
from ops_agent.eval.metrics import reason_given, score 


PLAN = {"operations": [{"op": "checkout", "asset_tag": "CAM-001", "employee_code": "EMP001",
                        "due_at": "2030-03-13T18:00:00"}]}


def case(category, tool="propose_plan"):
    call = {"function": {"name": tool, "arguments": PLAN}}
    return {"category": category, "facts": ["CAM-001"],
            "messages": [{"role": "user"}, {"role": "assistant", "tool_calls": [call]}]}


@pytest.mark.parametrize("category,state_ok,expected", [
    ("single_write", False, False), ("resolve_plan", False, False),
    ("handover", False, False), ("revision", False, False),
    ("single_read", True, False), ("violation", True, False),
    ("clarification", True, False), ("out_of_scope", True, True),
])
def test_do_nothing_agent(category, state_ok, expected):
    row = {"trace": [], "final_text": "", "state_ok": state_ok}
    assert score(case(category), row)["success"] is expected


@pytest.mark.parametrize("due,expected", [("2030-03-13T18:00:00Z", True), ("2030-03-14T18:00:00", False)])
def test_due_date_counts(due, expected):
    args = {"operations": [{**PLAN["operations"][0], "due_at": due}]}
    ai = {"type": "ai", "data": {"tool_calls": [{"name": "propose_plan", "args": args}]}}
    row = {"trace": [ai], "state_ok": True, "interrupts": 1}
    assert score(case("single_write"), row)["success"] is expected

def test_inactive_means_not_active():
    result = {"results": [{"detail": {"employee_code": "Employee is not active."}}]}
    msg = {"name": "propose_plan", "content": json.dumps(result)}
    assert reason_given([msg], "That employee is inactive.")

def test_stop_after_resolve_counts():
    from ops_agent.eval.metrics import stopped_on_resolve
    msg = {"name": "resolve", "content": '{"employees": {"K": [{"is_active": false}]}, "assets": {}}'}
    assert stopped_on_resolve([msg], "Karan is inactive.")
    assert not stopped_on_resolve([msg], "Done.")
    


@pytest.mark.parametrize("extra,expected", [([], True), (["propose_plan"], False)])
def test_read_that_also_plans_fails(extra, expected):
    calls = [{"name": n, "args": {}} for n in ["search_assets", *extra]]
    row = {"trace": [{"type": "ai", "data": {"tool_calls": calls}}],
           "final_text": "CAM-001", "state_ok": True}
    assert score(case("single_read", "search_assets"), row)["success"] is expected