import json
from pathlib import Path

lines = Path("data/processed/v2/test.jsonl").read_text(encoding="utf-8").splitlines()
days = {}
for line in filter(str.strip, lines):
    days.setdefault(json.loads(line)["today"], []).append(line)

out = Path("data/eval_v3")
out.mkdir(parents=True, exist_ok=True)
for day, rows in sorted(days.items()):
    (out / f"test_{day}.jsonl").write_text("\n".join(rows) + "\n", encoding="utf-8")
    print(day, len(rows))