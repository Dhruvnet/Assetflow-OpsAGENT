"""raw traces -> train/val/test.jsonl. Template split, leakage check, Qwen chat format."""
import argparse
import asyncio
import copy
import hashlib
import json
import random
import re
from collections import Counter, defaultdict
from pathlib import Path

from ops_agent.agent.graph import FEEDBACK_PREFIX
from ops_agent.data import noise
from ops_agent.data import templates as T

DATA = Path(__file__).resolve().parents[2] / "data"
CACHE = DATA / "para_cache.jsonl"
OUT = DATA / "processed"


def split_templates(templates, seed=42):
    """{template_id: split}. Stratified: every category gets ~20% test, ~10% val, at least 1 each."""
    by_category = defaultdict(list)
    for tpl in templates:
        by_category[tpl.category].append(tpl.id)
    rng, out = random.Random(seed), {}
    for category in sorted(by_category):
        ids = sorted(by_category[category])
        rng.shuffle(ids)
        n_test, n_val = max(1, round(len(ids) * 0.2)), max(1, round(len(ids) * 0.1))
        for i, tid in enumerate(ids):
            out[tid] = "test" if i < n_test else "val" if i < n_test + n_val else "train"
    return out


def load_raw():
    return [json.loads(line) for path in sorted(DATA.glob("raw/20*.jsonl"))
            for line in path.read_text(encoding="utf-8").splitlines()]


def user_turns(row):
    """[(message index, prefix, text)] with the feedback wrapper split off."""
    turns = []
    for i, message in enumerate(row["messages"]):
        if message["role"] == "user":
            text = message["content"]
            prefix = FEEDBACK_PREFIX if text.startswith(FEEDBACK_PREFIX) else ""
            turns.append((i, prefix, text[len(prefix):]))
    return turns


def cache_key(row, index, text):
    return f"{row['id']}|{index}|{hashlib.sha1(text.encode()).hexdigest()[:10]}"


def load_cache():
    if not CACHE.exists():
        return {}
    entries = (json.loads(line) for line in CACHE.read_text(encoding="utf-8").splitlines())
    return {e["key"]: e for e in entries}


def paraphrased(row, cache, k):
    """Copy of row using paraphrase k for every user turn, or None if any turn lacks one."""
    new = copy.deepcopy(row)
    rng = random.Random(f"{row['id']}|p{k}")
    for index, prefix, text in user_turns(row):
        entry = cache.get(cache_key(row, index, text))
        if not entry or k >= len(entry["variants"]):
            return None
        variant = entry["variants"][k]
        if len(variant) > 2 * len(text) + 30 or re.search(r"rewrit|token", variant, re.I):
            return None  # the model answered the prompt instead of rewriting the message
        typed = noise.noisy(rng, entry["variants"][k], protect=entry["protect"], p_style=0)
        new["messages"][index]["content"] = prefix + typed
    new["id"] = f"{row['id']}-p{k + 1}"
    return new


def norms(row):
    return {re.sub(r"[^a-z0-9]+", " ", text.lower()).strip() for _, _, text in user_turns(row)}


def drop_leaks(splits):
    """test wins over val, val wins over train. Returns how many rows were dropped."""
    seen, dropped = set(), 0
    for name in ("test", "val", "train"):
        kept = [row for row in splits[name] if not norms(row) & seen]
        dropped += len(splits[name]) - len(kept)
        splits[name] = kept
        seen |= set().union(*map(norms, kept))
    return dropped


def tool_schemas():
    from ops_agent.mcp_server.admin import build_server

    tools = asyncio.run(build_server(None).list_tools())
    return [{"type": "function", "function": {
        "name": t.name, "description": t.description or "", "parameters": t.inputSchema}}
        for t in tools if t.name != "execute_plan"]


def to_chat(row, tools):
    messages = []
    for message in row["messages"]:
        if "tool_calls" in message:
            message = {"role": "assistant", "content": "", "tool_calls": [
                {"type": "function", "function": call} for call in message["tool_calls"]]}
        messages.append(message)
    keep = ("id", "template_id", "category", "today", "outcome", "expected_state", "facts")
    return {**{k: row[k] for k in keep}, "messages": messages, "tools": tools}


def report_lengths(splits):
    from transformers import AutoTokenizer

    tok = AutoTokenizer.from_pretrained("Qwen/Qwen2.5-3B-Instruct")
    for name, rows in splits.items():
        sizes = sorted(
            len(tok(tok.apply_chat_template(r["messages"], tools=r["tools"], tokenize=False),
                    add_special_tokens=False)["input_ids"])
            for r in rows)
        print(f"{name}: p50={sizes[len(sizes) // 2]} p95={sizes[int(len(sizes) * 0.95)]} "
              f"max={sizes[-1]} over2048={sum(s > 2048 for s in sizes)} over4096={sum(s > 4096 for s in sizes)}")


def main(lengths):
    split_of, cache = split_templates(T.TEMPLATES), load_cache()
    splits = {"train": [], "val": [], "test": []}
    missing = 0
    for row in load_raw():
        name = split_of[row["template_id"]]
        splits[name].append(row)
        if name == "test":  # test is never paraphrased
            continue
        for k in range(3):
            new = paraphrased(row, cache, k)
            if new:
                splits[name].append(new)
            else:
                missing += 1
    dropped = drop_leaks(splits)
    tools = tool_schemas()
    splits = {name: [to_chat(r, tools) for r in rows] for name, rows in splits.items()}

    OUT.mkdir(parents=True, exist_ok=True)
    for name, rows in splits.items():
        path = OUT / f"{name}.jsonl"
        path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
        counts = Counter(r["category"] for r in rows)
        print(f"{name}: {len(rows)} rows, {len({r['template_id'] for r in rows})} templates, {dict(counts)}")
        print(f"  sha256 {hashlib.sha256(path.read_bytes()).hexdigest()[:16]}")
    print(f"missing paraphrases: {missing}, dropped for leakage: {dropped}")
    if lengths:
        report_lengths(splits)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--lengths", action="store_true")
    main(parser.parse_args().lengths)