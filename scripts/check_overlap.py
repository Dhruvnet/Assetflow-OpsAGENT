import difflib, json, re
from pathlib import Path

DIR = Path("data/processed/v2")

def load(name):
    path = next(DIR.glob(f"{name}.json*"))
    text = path.read_text(encoding="utf-8")
    rows = [json.loads(l) for l in text.splitlines() if l.strip()] if path.suffix == ".jsonl" else json.loads(text)
    out = []
    for r in rows:  # assumes chat format: {"messages": [{"role", "content"}]}
        user = " ".join(m["content"] for m in r["messages"] if m["role"] == "user")
        out.append(re.sub(r"\d+", "0", user.lower()).strip())
    assert out and all(out), f"no user text read from {path}"
    return out

train, test = load("train"), load("test")
seen = set(train)
exact = sum(t in seen for t in test)
near = sum(bool(difflib.get_close_matches(t, train, n=1, cutoff=0.85)) for t in test)
print(f"test={len(test)} exact={exact} near_or_exact={near}")