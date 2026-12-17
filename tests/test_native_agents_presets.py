from smara.native_agents import PRESETS, roster


def test_new_users_get_the_whole_team():
    names = [a["name"] for a in roster({})]
    for name in ("Smara", "Kiran", "Rohan", "Scout", "Nisha", "Kavya", "LinkedIn", "Meera", "Aarav"):
        assert name in names
    assert all(a["preset"] for a in roster({}))


def test_an_own_hire_with_the_same_name_is_kept_and_not_doubled():
    saved = {"agents": [{"id": "meera-bc5725", "name": "Meera", "role": "Instagram", "icon": "x", "instructions": "mine", "preset": False}]}
    meeras = [a for a in roster(saved) if a["name"] == "Meera"]
    assert [a["id"] for a in meeras] == ["meera-bc5725"]
    assert any(a["id"] == "aarav" for a in roster(saved))


def test_built_in_instructions_never_send_without_ok():
    for preset in PRESETS:
        if preset["id"] in {"linkedin", "meera", "aarav"}:
            assert "explicit OK" in preset["instructions"]
            assert len(preset["instructions"]) <= 1500
