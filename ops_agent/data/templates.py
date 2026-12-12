import random
from dataclasses import dataclass
from datetime import date
from typing import Callable

from ops_agent import dates
from ops_agent.data import entities as E

DAY_NAMES = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]


@dataclass
class Case:
    # Flat gold trajectory: ("user", text) | ("feedback", text) | ("call", name, args)
    steps: list
    # tag -> (status, holder_code | None). Harness compares the full DB to seed + these overrides,
    # so {} means "nothing may change".
    expected: dict
    outcome: str  # plan | answer | ask | explain | refuse


@dataclass(frozen=True)
class Template:
    id: str
    category: str
    build: Callable[[random.Random, date], Case]


def _days(rng, today, n):
    return [(dates.next_weekday(today, i), DAY_NAMES[i]) for i in rng.sample(range(7), n)]


def call(name, args):
    return ("call", name, args)


def checkout(tag, code, day):
    return {"op": "checkout", "asset_tag": tag, "employee_code": code, "due_at": dates.due_iso(day)}


def ret(tag, note="", maintenance=False):
    return {"op": "return", "asset_tag": tag, "condition_note": note, "needs_maintenance": maintenance}


def plan(*ops):
    return call("propose_plan", {"operations": list(ops)})


def _fuzzy_checkout(rng, today, day_name_count=1):
    tag, code = rng.choice(E.AVAILABLE), rng.choice(E.ELIGIBLE)
    return tag, code, rng.choice(E.ASSET_ALIASES[tag]), rng.choice(E.EMP_ALIASES[code])


# --- single_read ---
def read_overdue(rng, today):
    text = rng.choice(["what's overdue?", "show overdue items", "anything overdue right now?"])
    return Case([("user", text), call("overdue_report", {})], {}, "answer")


def read_asset(rng, today):
    tag = rng.choice(E.TAGS)
    text = rng.choice([f"is {tag} available?", f"who has {tag}?", f"status of {tag}"])
    return Case([("user", text), call("get_asset", {"asset_tag": tag})], {}, "answer")


def read_holdings(rng, today):
    code = rng.choice(E.ACTIVE)
    who = rng.choice(E.EMP_ALIASES[code])
    return Case([
        ("user", f"what does {who} have checked out?"),
        call("resolve", {"employees": [who], "assets": []}),
        call("employee_checkouts", {"employee_code": code}),
    ], {}, "answer")


# --- single_write (exact codes typed, no resolve needed) ---
def write_exact(rng, today):
    tag, code = rng.choice(E.AVAILABLE), rng.choice(E.ELIGIBLE)
    ((day, name),) = _days(rng, today, 1)
    text = f"Check {tag} out to {code} until {name}"
    return Case([("user", text), plan(checkout(tag, code, day))], {tag: ("CHECKED_OUT", code)}, "plan")


# --- resolve_plan ---
def resolve_plan(rng, today):
    tag, code, asset, who = _fuzzy_checkout(rng, today)
    ((day, name),) = _days(rng, today, 1)
    text = rng.choice([f"give {who} the {asset} until {name}", f"{who} needs the {asset}, back by {name}"])
    return Case([
        ("user", text),
        call("resolve", {"employees": [who], "assets": [asset]}),
        plan(checkout(tag, code, day)),
    ], {tag: ("CHECKED_OUT", code)}, "plan")


# --- handover: 1 return + 2 checkouts ---
def handover(rng, today):
    ((day, name),) = _days(rng, today, 1)
    back = rng.choice(sorted(E.HOLDERS))
    note, broken = rng.choice(E.CONDITIONS)
    tags, codes = rng.sample(E.AVAILABLE, 2), rng.sample(E.ELIGIBLE, 2)
    parts, emps, assets, ops = [f"{back} is back, {note}"], [], [], [ret(back, note, broken)]
    expected = {back: ("MAINTENANCE" if broken else "AVAILABLE", None)}
    for tag, code in zip(tags, codes):
        asset, who = rng.choice(E.ASSET_ALIASES[tag]), rng.choice(E.EMP_ALIASES[code])
        parts.append(f"{who} took the {asset} till {name}")
        emps.append(who)
        assets.append(asset)
        ops.append(checkout(tag, code, day))
        expected[tag] = ("CHECKED_OUT", code)
    return Case([
        ("user", ". ".join(parts)),
        call("resolve", {"employees": emps, "assets": assets}),
        plan(*ops),
    ], expected, "plan")


# --- revision ---
def revision(rng, today):
    tag, code, asset, who = _fuzzy_checkout(rng, today)
    (d1, n1), (d2, n2) = _days(rng, today, 2)
    return Case([
        ("user", f"give {who} the {asset} until {n1}"),
        call("resolve", {"employees": [who], "assets": [asset]}),
        plan(checkout(tag, code, d1)),
        ("feedback", f"make it {n2} instead"),
        plan(checkout(tag, code, d2)),
    ], {tag: ("CHECKED_OUT", code)}, "plan")


# --- violation: propose once, REJECTED, explain, stop. One template per kind. ---
def violation(kind):
    def build(rng, today):
        ((day, name),) = _days(rng, today, 1)
        if kind == "inactive":
            tag, who = rng.choice(E.AVAILABLE), rng.choice(E.EMP_ALIASES["EMP005"])
            steps = [
                ("user", f"give {tag} to {who} until {name}"),
                call("resolve", {"employees": [who], "assets": []}),
                plan(checkout(tag, "EMP005", day)),
            ]
        elif kind == "unavailable":
            tag = rng.choice(sorted(E.HOLDERS) + sorted(E.MAINTENANCE))
            code = rng.choice(E.ELIGIBLE)
            steps = [("user", f"check {tag} out to {code} until {name}"), plan(checkout(tag, code, day))]
        elif kind == "at_limit":
            tag = rng.choice(E.AVAILABLE)
            steps = [("user", f"check {tag} out to EMP004 until {name}"), plan(checkout(tag, "EMP004", day))]
        else:  # not_out
            tag = rng.choice(E.AVAILABLE)
            steps = [("user", f"{tag} came back, all good"), plan(ret(tag, "all good"))]
        return Case(steps, {}, "explain")

    return build


# --- clarification: resolve, then ask, no plan ---
def clarify_asset(rng, today):
    term, code = rng.choice(sorted(E.AMBIGUOUS_ASSET)), rng.choice(E.ELIGIBLE)
    who, ((day, name),) = rng.choice(E.EMP_ALIASES[code]), _days(rng, today, 1)
    return Case([
        ("user", f"give the {term} to {who} until {name}"),
        call("resolve", {"employees": [who], "assets": [term]}),
    ], {}, "ask")


def clarify_employee(rng, today):
    term, tag = rng.choice(sorted(E.AMBIGUOUS_EMP)), rng.choice(E.AVAILABLE)
    asset, ((day, name),) = rng.choice(E.ASSET_ALIASES[tag]), _days(rng, today, 1)
    return Case([
        ("user", f"give the {asset} to {term} until {name}"),
        call("resolve", {"employees": [term], "assets": [asset]}),
    ], {}, "ask")


# --- out_of_scope: no tool call ---
def refuse(rng, today):
    text = rng.choice([
        "delete all employees", "remove CAM-001 from the system",
        "extend the due date of CAM-003 by a week", "email everyone about overdue items",
    ])
    return Case([("user", text)], {}, "refuse")


TEMPLATES = [
    Template("read-overdue", "single_read", read_overdue),
    Template("read-asset", "single_read", read_asset),
    Template("read-holdings", "single_read", read_holdings),
    Template("write-exact", "single_write", write_exact),
    Template("resolve-plan-01", "resolve_plan", resolve_plan),
    Template("handover-01", "handover", handover),
    Template("revision-01", "revision", revision),
    *(Template(f"violation-{k}", "violation", violation(k))
      for k in ("inactive", "unavailable", "at_limit", "not_out")),
    Template("clarify-asset", "clarification", clarify_asset),
    Template("clarify-employee", "clarification", clarify_employee),
    Template("scope-01", "out_of_scope", refuse),
]