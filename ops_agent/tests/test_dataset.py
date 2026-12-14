from ops_agent.data import build_dataset as B
from ops_agent.data import paraphrase as P
from ops_agent.data import templates as T


def test_mask_round_trip_and_rejections():
    text = "give Riya Sharma the R6 until saaturday, lap 003 by 6 Feb"
    masked, originals = P.mask(text, {"Riya Sharma", "R6"})
    assert originals == ["Riya Sharma", "R6", "saaturday", "lap 003", "6 Feb"]
    assert P.restore(masked, originals) == text
    assert P.restore("<2> for <1>, <3> <4> <5>", originals) is None
    assert P.restore("<1> <2> <3> <4>", originals) is None
    assert P.restore(masked + " or friday", originals) is None
    assert P.restore(masked + " and Amit", originals) is None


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
