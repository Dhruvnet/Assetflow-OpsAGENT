"""Rewrite train/val user turns with the hosted model. Protected spans never reach the model.

Safe to stop and rerun: finished turns are cached in data/processed/v2/para_cache_v2.jsonl.
Set PARA_MODEL to use another Groq model (each model has its own daily limit).
"""
import argparse
import difflib
import json
import os
import re
import sys
import time
import random
import httpx

from ops_agent.data import build_dataset as B
from ops_agent.data import entities as E
from ops_agent.data import templates as T
from ops_agent.settings import Env, load_agent_config

URL = "https://api.groq.com/openai/v1/chat/completions"
OLLAMA_URL = "http://localhost:11434/v1/chat/completions"
HARD = ("handover", "resolve_plan")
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
PATTERNS.append(rf"\b(?:{'|'.join(map(re.escape, NAMES))})\b")
PROMPT = """Rewrite the message below 3 different ways, as a busy staff member typing to an equipment assistant.
Tokens are fixed values: <PERSONn> is a person, <ITEMn> is equipment, <WHENn> is a date or duration,
<NOTEn> is the condition of the item next to it, <VALUEn> is any other fixed word.
Rules:
- A person gets or returns an item. Never swap that direction.
- Keep the same action. Lending, returning, asking and changing a plan must never turn into one another.
- Keep a request a request and a report a report. Keep each <NOTEn> beside its item.
- Use each token exactly once, in the same order. Do not add names, dates, numbers, reasons or details.
- A message may have no tokens at all. Rewrite it anyway. Never reply with an error.
- Never use the words reserve, book, hold or set aside.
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


def kind_of(value, kinds):
    low = value.lower()
    if low in kinds:
        return kinds[low]
    if low in NAMES:
        return "PERSON"
    if re.match(r"emp[\s-]?\d", low):
        return "PERSON"
    if re.match(r"(?:cam|lap|sen|veh)[\s-]?\d", low):
        return "ITEM"
    return "VALUE" if low in ("first", "second", "third") else "WHEN"


def mask(text, kinds):
    """kinds: {protected string: PERSON | ITEM | NOTE | VALUE}. Returns (masked text, originals)."""
    kinds = {k.lower(): v for k, v in kinds.items()}
    parts, originals, last = [], [], 0
    for number, (start, end) in enumerate(spans(text, kinds), 1):
        value = text[start:end]
        parts += [text[last:start], f"<{kind_of(value, kinds)}{number}>"]
        originals.append(value)
        last = end
    return "".join(parts) + text[last:], originals

RESERVE = re.compile(r"\b(?:reserv\w*|book(?:ed|ing)?|aside|hold)\b", re.I)

def restore(variant, masked, originals):
    """The variant with real values put back, or None if it broke a rule."""
    tokens = re.findall(r"<[A-Z]+\d+>", masked)
    found = re.findall(r"<[A-Z]+\d+>", variant)
    kinds = [t.strip("<>").rstrip("0123456789") for t in tokens]
    if len(set(kinds)) == len(kinds):  # one of each kind: reorder cannot re-pair anything
        if sorted(found) != sorted(tokens):
            return None
    elif found != tokens:
        return None
    rest = re.sub(r"<[A-Z]+\d+>", " ", variant)
    if re.search(r"<\w+>", rest):  # invented token such as <NOTEn>
        return None
    if RESERVE.search(rest) and not RESERVE.search(masked):
        return None
    if spans(rest, []) or NAMES & set(re.findall(r"[a-z]+", rest.lower())):
        return None
    for token, value in zip(tokens, originals):
        variant = variant.replace(token, value)
    return variant.strip() or None

def protected_values(row):
    """{string the gold calls depend on: what it is}."""
    values = {}
    for message in row["messages"]:
        for call in message.get("tool_calls", []):
            args = call["arguments"]
            if call["name"] == "resolve":
                values.update(dict.fromkeys(args["employees"], "PERSON"))
                values.update(dict.fromkeys(args["assets"], "ITEM"))
            values[args.get("query") or ""] = "VALUE"
            values.update({op.get("condition_note", ""): "NOTE" for op in args.get("operations", [])})
    values.pop("", None)
    return values


def ask_model(http, url, model, effort, masked):
    local = url == OLLAMA_URL
    # gpt-oss spends output tokens on reasoning, so it needs extra room
    extra = 500 if "gpt-oss" in model else 0
    cap = min(900, len(masked) + 100 + extra)
    body = {"model": model, "temperature": 0.7,
            "messages": [{"role": "user", "content": PROMPT + masked}]}
    if local:
        body.update(max_tokens=cap, reasoning_effort="none")  # thinking would eat the token cap
        body["response_format"] = {"type": "json_schema", "json_schema": {"name": "variants", "schema": {
            "type": "array", "items": {"type": "string"}, "minItems": 3, "maxItems": 3}}}
    else:
        body.update(reasoning_effort=effort, max_completion_tokens=cap)
    unusable = 0
    for attempt in range(6):
        if not local:
            time.sleep(cap / 15)  # stay under the free per-minute limits
        response = http.post(url, json=body)
        if response.status_code == 200:
            content = response.json()["choices"][0]["message"]["content"] or ""
            try:
                items = json.loads(content[content.index("["):content.rindex("]") + 1])
                return [v for v in items if isinstance(v, str)]
            except ValueError:
                unusable += 1
                print(f"  unusable reply: {content[:150]!r}", flush=True)
                if unusable == 2:  # each Groq retry costs one of the daily requests
                    return []
                continue
        if response.status_code == 429:
            wait = float(response.headers.get("retry-after", 30))
            if wait > 300:
                sys.exit(f"Rate limit: retry in {wait / 60:.0f} min. Progress is saved, rerun this command then.")
            print(f"  rate limited, waiting {wait:.0f}s: {response.text[:300]}", flush=True)
            time.sleep(wait + 1)
        elif response.status_code >= 500:
            time.sleep(5 * (attempt + 1))
        else:
            sys.exit(f"{url} {response.status_code}: {response.text[:300]}")
    return None

def main(limit, backend, include_hard, only):
    cfg = load_agent_config()
    local = backend == "ollama"
    if local:
        url, model = OLLAMA_URL, os.getenv("PARA_MODEL") or cfg["models"]["ollama_base"]
    else:
        url, model = URL, os.getenv("PARA_MODEL") or cfg["models"]["hosted"]
    effort = "low" if "gpt-oss" in model else cfg.get("reasoning_effort", "none")
    split_of, cache = B.split_templates(T.TEMPLATES), B.load_cache()
    todo = []
    for row in B.load_raw():
        if split_of[row["template_id"]] != "test":
            for index, _, text in B.user_turns(row):
                key = B.cache_key(row, index, text)
                if key not in cache:
                    todo.append((key, row, text))
    if local and not include_hard:
        todo = [t for t in todo if t[1]["category"] not in HARD]
    # spend the daily limit on the weakest categories first
    todo.sort(key=lambda t: t[1]["category"] not in HARD)
    if only:
        todo = [t for t in todo if t[1]["template_id"] in only]
        random.Random(0).shuffle(todo)  # don't spend the whole budget on one date or template
    print(f"{len(todo)} turns to paraphrase with {model}")
    B.CACHE.parent.mkdir(parents=True, exist_ok=True)
    headers = {} if local else {"Authorization": f"Bearer {Env().groq_api_key}"}
    asked = good = 0
    with httpx.Client(headers=headers, timeout=300) as http, B.CACHE.open("a", encoding="utf-8") as out:
        for number, (key, row, text) in enumerate(todo[:limit], 1):
            masked, originals = mask(text, protected_values(row))
            answers = ask_model(http, url, model, effort, masked)
            if answers is None:
                print(f"  gave up on {key}, will retry on next run", flush=True)
                continue
            variants = []
            for raw in answers[:3]:
                new = restore(raw, masked, originals)
                if new is None:
                    print(f"  rejected: {masked!r} -> {raw!r}", flush=True)
                if new and new.lower() != text.lower() and new not in variants:
                    variants.append(new)
            asked, good = asked + 3, good + len(variants)
            if local and not variants:
                continue  # leave uncached so a Groq run can pick it up
            out.write(json.dumps({"key": key, "original": text, "variants": variants,
                                  "protect": originals, "model": model}) + "\n")
            out.flush()
            if number % 25 == 0:
                print(f"  {number}/{len(todo)}  accepted {good}/{asked}")
    print(f"done: accepted {good}/{asked} variants")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, default=None, help="only the first N turns, for a trial run")
    parser.add_argument("--backend", choices=["groq", "ollama"], default="groq")
    parser.add_argument("--include-hard", action="store_true")
    parser.add_argument("--templates", nargs="+", default=None, help="only these template ids")
    args = parser.parse_args()
    main(args.limit, args.backend, args.include_hard, args.templates)
