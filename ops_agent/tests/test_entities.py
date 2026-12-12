from inventory.management.commands import seed_eval_data as seed
from ops_agent.data import entities


def test_entities_match_seed():
    assert [(e.code, e.name, e.active) for e in entities.EMPLOYEES] == seed.EMPLOYEES
    assert [(a.tag, a.name, a.category) for a in entities.ASSETS] == [
        (tag, name, category.value) for tag, name, category in seed.ASSETS
    ]
    assert entities.HOLDERS == {t: c for t, c, kind in seed.CHECKOUTS if kind != "RETURNED"}
    assert entities.OVERDUE == {t for t, c, kind in seed.CHECKOUTS if kind == "OVERDUE"}
    assert entities.MAINTENANCE == seed.MAINTENANCE_TAGS