from ops_agent.slack_bot.app import present
def test_present():
    row = "- asset tag: CAM-002, name: Canon EOS R6, category: CAMERA, status: AVAILABLE"
    assert present(row) == "*1 found* (all available)\n• `CAM-002`  Canon EOS R6 · Camera"
    done = present("Done. Applied:\n- RETURN CAM-002, due 2027-01-01T18:00:00")
    assert done.startswith("✅ *Done*") and "Fri 01 Jan 2027, 18:00" in done
    assert present("Which camera?") == "Which camera?"


def test_checkout_rows_are_formatted():
    text = ("- asset name: Van, asset tag: VEH-001, checked out at: 2027-03-19T15:30, "
            "due at: 2027-03-26T15:30, status: HELD")
    assert present(text) == (
        "*1 found* (all held)\n• `VEH-001`  Van\n"
        "      checked out Fri 19 Mar 2027, 15:30 · due Fri 26 Mar 2027, 15:30"
    )