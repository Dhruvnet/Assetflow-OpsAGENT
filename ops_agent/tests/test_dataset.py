from ops_agent.data import build_dataset as B
from ops_agent.data import paraphrase as P
from ops_agent.data import templates as T


def test_mask_round_trip_and_rejections():
    text = "give Riya Sharma the R6 until saaturday, lap 003 by 6 Feb"
    masked, originals = P.mask(text, {"Riya Sharma": "PERSON", "R6": "ITEM"})
    assert masked == "give <PERSON1> the <ITEM2> until <WHEN3>, <ITEM4> by <WHEN5>"
    assert P.restore(masked, masked, originals) == text
    assert P.restore(masked.replace("<PERSON1> the <ITEM2>", "<ITEM2> the <PERSON1>"), masked, originals) is None
    assert P.restore(masked + " or friday", masked, originals) is None  # invented date
    assert P.restore(masked + " and Amit", masked, originals) is None  # invented name
    one, orig = P.mask("give Riya Sharma the R6", {"Riya Sharma": "PERSON", "R6": "ITEM"})
    assert P.restore("<ITEM2> goes to <PERSON1>", one, orig) == "R6 goes to Riya Sharma"
    assert P.restore("<ITEM2> <NOTEn> goes to <PERSON1>", one, orig) is None


def test_split_covers_every_category():
    split_of = B.split_templates(T.TEMPLATES)
    assert set(split_of) == {t.id for t in T.TEMPLATES}
    for category in {t.category for t in T.TEMPLATES}:
        assert {split_of[t.id] for t in T.TEMPLATES if t.category == category} == {"train", "val", "test"}


def test_drop_leaks_keeps_test():
    def row(text):
        return {"messages": [{"role": "user", "content": text}]}

    splits = {"train": [row("Return it!"), row("b")], "val": [], "test": [row("return it")]}
    assert B.drop_leaks(splits) == 1
    assert [r["messages"][0]["content"] for r in splits["train"]] == ["b"]