import json
from itertools import chain, zip_longest
from pathlib import Path

src = sorted(Path("data/eval_v3").glob("test_*.jsonl"))[0]
groups = {}
for line in src.read_text(encoding="utf-8").splitlines():
    groups.setdefault(json.loads(line)["category"], []).append(line)

mixed = [x for x in chain.from_iterable(zip_longest(*groups.values())) if x]
out = src.parent / f"smoke10_{src.stem.removeprefix('test_')}.jsonl"
out.write_text("\n".join(mixed[:10]) + "\n", encoding="utf-8")
print(out, len(mixed[:10]), list(groups))