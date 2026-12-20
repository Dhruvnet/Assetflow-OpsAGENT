"""Daily overdue report. No Slack imports, no model."""
from datetime import timedelta


def format_report(data, day_label):
    """Report text, or None when nothing is overdue (post nothing)."""
    rows = data.get("overdue", []) if data.get("ok") else []
    if not rows:
        return None
    total = data.get("total", len(rows))
    lines = [f"Overdue report, {day_label}: {total} overdue checkout(s)."]
    for r in rows:
        lines.append(
            f"- {r['asset_name']} ({r['asset_tag']}) held by {r['employee_name']} "
            f"({r['employee_code']}), {r['days_overdue']} day(s) overdue"
        )
    if total > len(rows):
        lines.append(f"Showing {len(rows)} of {total}.")
    return "\n".join(lines)


def seconds_until(now, hour):
    """Seconds from now (timezone-aware) to the next time the clock reads hour:00."""
    target = now.replace(hour=hour, minute=0, second=0, microsecond=0)
    if target <= now:
        target += timedelta(days=1)
    return (target - now).total_seconds()