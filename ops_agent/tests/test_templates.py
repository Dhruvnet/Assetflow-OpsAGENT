import random
from collections import Counter
from datetime import date, timedelta

import pytest

from ops_agent.data import noise
from ops_agent.data import templates as T

TODAYS = [date(2030, 3, 11), date(2026, 12, 14), date(2027, 1, 29), date(2030, 2, 27)]
CATEGORIES = {"single_read", "single_write", "resolve_plan", "handover", "revision",
              "violation", "clarification", "out_of_scope"}
BAD_DATES = {"violation_past_due", "violation_too_far"}
STATUSES = {"CHECKED_OUT", "MAINTENANCE", "AVAILABLE"}


def test_library_size_and_coverage():
    assert len(T.TEMPLATES) >= 60
    assert len({t.id for t in T.TEMPLATES}) == len(T.TEMPLATES)
    assert {t.category for t in T.TEMPLATES} == CATEGORIES


@pytest.mark.parametrize("tpl", T.TEMPLATES, ids=lambda t: t.id)
def test_template_is_sound(tpl):
    for seed in range(60):
        for today in TODAYS:
            rng = random.Random(seed)
            case = tpl.build(rng, today)
            steps = noise.render(case, rng)
            texts = " ".join(s[1] for s in steps if s[0] in ("user", "feedback")).lower()
            calls = [s for s in steps if s[0] == "call"]
            names = [c[1] for c in calls]
            for _, name, args in calls:
                if name == "resolve":
                    for value in args["employees"] + args["assets"]:
                        assert value.lower() in texts, (tpl.id, value, texts)
                if name == "propose_plan":
                    ops = args["operations"]
                    assert 1 <= len(ops) <= 6
                    for op in ops:
                        if op["op"] == "checkout" and tpl.id not in BAD_DATES:
                            due = date.fromisoformat(op["due_at"][:10])
                            assert today < due <= today + timedelta(days=30), (tpl.id, op, today)
            assert all(status in STATUSES for status, _ in case.expected.values())
            if case.outcome == "plan":
                assert "propose_plan" in names and case.expected
            elif case.outcome == "explain":
                assert names.count("propose_plan") == 1 and not case.expected
            elif case.outcome == "ask":
                assert "propose_plan" not in names and not case.expected
            elif case.outcome == "refuse":
                assert names == [] and not case.expected
            elif case.outcome == "answer":
                assert names and "propose_plan" not in names and not case.expected


def test_same_seed_same_output():
    for tpl in T.TEMPLATES:
        a, b = random.Random(7), random.Random(7)
        today = TODAYS[0]
        assert noise.render(tpl.build(a, today), a) == noise.render(tpl.build(b, today), b)


def test_noise_rates_are_near_target():
    rng, changed = random.Random(0), 0
    for _ in range(2000):
        text = "please check out the camera until friday"
        changed += noise.noisy(rng, text, p_style=0) != text
    assert 0.2 < changed / 2000 < 0.4


def test_category_counts_are_printed():
    print(Counter(t.category for t in T.TEMPLATES))