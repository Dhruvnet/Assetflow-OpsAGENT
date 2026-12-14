"""Rewrite train/val user turns with the hosted model. Protected spans never reach the model.

Safe to stop and rerun: finished turns are cached in data/para_cache.jsonl.
"""
import argparse
import difflib
import json
import re
import sys
import time

import httpx

from ops_agent.data import build_dataset as B
from ops_agent.data import entities as E
from ops_agent.data import templates as T
from ops_agent.settings import Env, load_agent_config

URL = "https://api.groq.com/openai/v1/chat/completions"
DAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday", "tomorrow", "yesterday"]
DAY = "|".join(DAYS) + "|mon|tue|wed|thu|fri|sat|sun|today"
MONTH = "(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*"
PATTERNS = [
    r"\b(?:cam|lap|sen|veh|emp)[\s-]?\d+\b",
    rf"\b\d{{1,2}}\s+{MONTH}\b",
    rf"\b{MONTH}\s+\d{{1,2}}\b",
    r"\b\d+(?:st|nd|rd|th)?\b(?:\s+(?:more\s+)?days?\b)?",
    rf"\b(?:{DAY})\b",
    r"\b(?:first|second|third)\b",
]
NAMES = {part.lower() for e in E.EMPLOYEES for part in e.name.split()}
PROMPT = """Rewrite the message below 3 different ways, as a busy staff member typing to an equipment assistant.
Rules:
- Same meaning: who takes what, what comes back, and request vs report stay as they are.
- Tokens like <1> are fixed values. Use each exactly once, in the same order.
- Do not add names, dates, numbers or details.
Reply with only a JSON array of 3 strings.

Message: """


def spans(text, values):
    """Non-overlapping (start, end) ranges to protect: given values, codes, dates, typo'd day words."""
    patterns = [re.escape(v) for v in sorted(values, key=len, reverse=True) if v] + PATTERNS
    found = [m.span() for p in patterns for m in re.finditer(p, text, re.I)]
    found += [m.span() for m in re.finditer(r"[A-Za-z]{5,}", text)
              if difflib.get_close_matches(m.group(0).lower(), DAYS, 1, 0.8)]
    kept = []
    for start, end in found:  # earlier entries win
        if all(end <= s or start >= e for s, e in kept):
            kept.append((start, end))
    return sorted(kept)


def mask(text, values):
    parts, originals, last = [], [], 0
    for number, (start, end) in enumerate(spans(text, values), 1):
        parts += [text[last:start], f"<{number}>"]
        originals.append(text[start:end])
        last = end
    return "".join(parts) + text[last:], originals


def restore(variant, originals):
    """The variant with real values put back, or None if it broke a rule."""
    if re.findall(r"<\d+>", variant) != [f"<{i}>" for i in range(1, len(originals) + 1)]:
        return None
    rest = re.sub(r"<\d+>", " ", variant)
    if spans(rest, []) or NAMES & set(re.findall(r"[a-z]+", rest.lower())):
        return None
    for number, value in enumerate(originals, 1):
        variant = variant.replace(f"<{number}>", value)
    return variant.strip() or None


def protected_values(row):
    """Strings the gold calls depend on."""
    values = set()
    for message in row["messages"]:
        for call in message.get("tool_calls", []):
            args = call["arguments"]
            if call["name"] == "resolve":
                values.update(args["employees"] + args["assets"])
            values.add(args.get("query") or "")
            values.update(op.get("condition_note", "") for op in args.get("operations", []))
    return values - {""}


def ask_model(http, model, effort, masked):
    body = {"model": model, "temperature": 0.9, "reasoning_effort": effort,
            "messages": [{"role": "user", "content": PROMPT + masked}]}
    for attempt in range(6):
        response = http.post(URL, json=body)
        if response.status_code == 200:
            content = response.json()["choices"][0]["message"]["content"]
            try:
                items = json.loads(content[content.index("["):content.rindex("]") + 1])
                return [v for v in items if isinstance(v, str)]
            except ValueError:
                continue
        if response.status_code == 429:
            wait = float(response.headers.get("retry-after", 30))
            if wait > 300:
                sys.exit(f"Rate limit: retry in {wait / 60:.0f} min. Progress is saved, rerun this command then.")
            time.sleep(wait + 1)
        elif response.status_code >= 500:
            time.sleep(5 * (attempt + 1))
        else:
            sys.exit(f"Groq {response.status_code}: {response.text[:300]}")
    return []


def main(limit):
    cfg = load_agent_config()
    model, effort = cfg["models"]["hosted"], cfg.get("reasoning_effort", "none")
    split_of, cache = B.split_templates(T.TEMPLATES), B.load_cache()
    todo = []
    for row in B.load_raw():
        if split_of[row["template_id"]] != "test":
            for index, _, text in B.user_turns(row):
                key = B.cache_key(row, index, text)
                if key not in cache:
                    todo.append((key, row, text))
    print(f"{len(todo)} turns to paraphrase with {model}")
    B.CACHE.parent.mkdir(parents=True, exist_ok=True)
    headers = {"Authorization": f"Bearer {Env().groq_api_key}"}
    asked = good = 0
    with httpx.Client(headers=headers, timeout=60) as http, B.CACHE.open("a", encoding="utf-8") as out:
        for number, (key, row, text) in enumerate(todo[:limit], 1):
            masked, originals = mask(text, protected_values(row))
            variants = []
            for raw in ask_model(http, model, effort, masked)[:3]:
                new = restore(raw, originals)
                if new and new.lower() != text.lower() and new not in variants:
                    variants.append(new)
            asked, good = asked + 3, good + len(variants)
            out.write(json.dumps({"key": key, "original": text, "variants": variants, "protect": originals}) + "\n")
            out.flush()
            if number % 25 == 0:
                print(f"  {number}/{len(todo)}  accepted {good}/{asked}")
    print(f"done: accepted {good}/{asked} variants")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, default=None, help="only the first N turns, for a trial run")
    main(parser.parse_args().limit)