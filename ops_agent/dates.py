import os
from datetime import date, datetime, timedelta


def today():
    """Same env var the Django server freezes its clock with, so both sides agree."""
    fixed = os.environ.get("ASSETFLOW_FIXED_NOW")
    return datetime.fromisoformat(fixed).date() if fixed else date.today()


def next_weekday(start, weekday):
    """First `weekday` (Mon=0) strictly after `start`. A Friday asked on a Friday is next week's."""
    return start + timedelta(days=(weekday - start.weekday() - 1) % 7 + 1)


def due_iso(day, hour=18):
    return f"{day:%Y-%m-%d}T{hour:02d}:00:00"


def calendar_lines(start, days=14):
    """'Sat 2026-12-12 (today)', 'Sun 2026-12-13', ... so the model never does weekday arithmetic."""
    lines = []
    for offset in range(days):
        day = start + timedelta(days=offset)
        lines.append(f"{day:%a %Y-%m-%d}" + (" (today)" if offset == 0 else ""))
    return lines