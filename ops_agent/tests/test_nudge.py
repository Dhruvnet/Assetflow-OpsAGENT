from datetime import datetime, timedelta, timezone

from ops_agent.slack_bot.nudge import format_report, seconds_until

IST = timezone(timedelta(hours=5, minutes=30))
ROWS = [
    {"asset_name": "Sony FX3", "asset_tag": "CAM-003", "employee_code": "EMP001", "employee_name": "Riya Sharma", "days_overdue": 2},
    {"asset_name": "Canon R6", "asset_tag": "CAM-002", "employee_code": "EMP004", "employee_name": "Neha Kapoor", "days_overdue": 3},
]


def test_report_lists_every_item_with_its_holder():
    text = format_report({"ok": True, "total": 2, "overdue": ROWS}, "Mon 21 Dec 2026")

    assert "2 overdue checkout(s)" in text
    assert "Sony FX3 (CAM-003) held by Riya Sharma (EMP001), 2 day(s) overdue" in text
    assert "Canon R6 (CAM-002) held by Neha Kapoor (EMP004), 3 day(s) overdue" in text


def test_nothing_overdue_posts_nothing():
    assert format_report({"ok": True, "total": 0, "overdue": []}, "x") is None


def test_failed_fetch_posts_nothing():
    assert format_report({"ok": False, "error": "tool_error"}, "x") is None


def test_truncated_list_says_so():
    assert "Showing 2 of 30." in format_report({"ok": True, "total": 30, "overdue": ROWS}, "x")


def test_next_run_is_today_if_before_the_hour_else_tomorrow():
    assert seconds_until(datetime(2026, 12, 21, 9, 0, tzinfo=IST), 10) == 3600
    assert seconds_until(datetime(2026, 12, 21, 10, 0, tzinfo=IST), 10) == 86400
    assert seconds_until(datetime(2026, 12, 21, 11, 0, tzinfo=IST), 10) == 23 * 3600