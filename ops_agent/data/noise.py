import re

PRE = ("hey ", "pls ", "quick one: ", "hi, ", "urgent - ")
POST = (" pls", " thanks", " asap", " thx", " please")


def _typo(rng, word):
    i = rng.randrange(1, len(word) - 2)  # word has 5+ letters
    kind = rng.choice(("swap", "drop", "dup", "trunc"))
    if kind == "swap":
        return word[:i] + word[i + 1] + word[i] + word[i + 2:]
    if kind == "drop":
        return word[:i] + word[i + 1:]
    if kind == "dup":
        return word[:i] + word[i] + word[i:]
    return word[:-1]


def noisy(rng, text, protect=(), p_typo=0.3, p_style=0.4):
    """Typos never touch protected words (names, tags, notes): gold labels depend on them."""
    keep = {w.lower() for item in protect for w in re.findall(r"[A-Za-z0-9]+", item)}
    if rng.random() < p_typo:
        words = text.split(" ")
        idx = [i for i, w in enumerate(words) if len(w) >= 5 and w.isalpha() and w.lower() not in keep]
        for i in rng.sample(idx, min(len(idx), rng.choice((1, 1, 2)))):
            words[i] = _typo(rng, words[i])
        text = " ".join(words)
    if rng.random() < p_style:
        kind = rng.choice(("lower", "lower", "bare", "pre", "post"))
        if kind == "lower":
            text = text.lower()
        elif kind == "bare":
            text = text.rstrip("?.! ")
        elif kind == "pre":
            head = text[0].lower() if text[1:2].islower() else text[0]
            text = rng.choice(PRE) + head + text[1:]
        else:
            text = text.rstrip(".") + rng.choice(POST)
    return text


def _as_typed(value, said):
    """Gold resolve args copy the user's exact casing, whatever the noise did to it."""
    hit = re.search(re.escape(value), said, re.I)
    return hit.group(0) if hit else value


def render(case, rng):
    steps, said = [], ""
    for step in case.steps:
        if step[0] in ("user", "feedback"):
            said = noisy(rng, step[1], case.protect)
            steps.append((step[0], said))
        elif step[0] == "call" and step[1] == "resolve":
            args = {key: [_as_typed(v, said) for v in values] for key, values in step[2].items()}
            steps.append(("call", "resolve", args))
        else:
            steps.append(step)
    return steps