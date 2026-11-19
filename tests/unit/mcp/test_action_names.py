def test_keyboard_shortcut_names_reach_the_canonical_tool():
    """The iOS rig is keyboard-first: these names must survive verbatim."""
    from artemis.mcp.action_names import to_canonical_call

    for keycode in ("KEYCODE_DPAD_DOWN", "KEYCODE_ESCAPE", "KEYCODE_ENTER"):
        name, args = to_canonical_call({"action": "press_key", "keycode": keycode})
        assert name == "press_key"
        assert args["key"] in {"down", "escape", "enter"}


def test_coordinate_swipe_forwards_its_description_to_the_service():
    """2026-11-18 Pro run: 5 swipes, all "‘target_description’ is required".

    ``ActionService`` requires the description for a coordinate swipe, and
    ``to_canonical_call`` dropped it — the Validator's canonical path failed every
    swipe on every platform while the MCP transport (tested above) was fine.
    """

    from artemis.actions.names import to_canonical_call

    name, args = to_canonical_call(
        {
            "action": "swipe",
            "normalized_coordinates": [600, 700, 600, 300],
            "duration": 550,
            "target_description": "携程航班列表区域",
        }
    )

    assert name == "swipe"
    assert args["target_description"] == "携程航班列表区域"
    assert args["start"] == [600, 700] and args["end"] == [600, 300]
