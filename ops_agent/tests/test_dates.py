from datetime import date

from ops_agent import dates
from ops_agent.agent.prompts import system_prompt

SATURDAY = date(2026, 12, 12)


def test_calendar_starts_today_and_gets_weekdays_right():
    lines = dates.calendar_lines(SATURDAY)

    assert len(lines) == 14
    assert lines[0] == "Sat 2026-12-12 (today)"
    assert "Fri 2026-12-18" in lines


def test_prompt_carries_today_and_calendar():
    prompt = system_prompt(SATURDAY)

    assert "Today is Saturday 2026-12-12" in prompt
    assert "Fri 2026-12-18" in prompt