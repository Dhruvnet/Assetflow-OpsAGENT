from datetime import date, timedelta


def today():
    # shortcut: real clock. B10b adds the ASSETFLOW_FIXED_NOW override here.
    return date.today()


def calendar_lines(start, days=14):
    """'Sat 2026-12-12 (today)', 'Sun 2026-12-13', ... so the model never does weekday arithmetic."""
    lines = []
    for offset in range(days):
        day = start + timedelta(days=offset)
        lines.append(f"{day:%a %Y-%m-%d}" + (" (today)" if offset == 0 else ""))
    return lines