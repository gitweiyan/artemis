# Copyright 2026 Google LLC
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""ADR-019: one keyboard vocabulary, projected onto schema, runtime and prompt.

The 2026-11-19 macOS run failed because the same "which keys can this target press"
fact lived in four tables that disagreed: the tool schema taught 14 keys, the Operator
accepted 4, the prompt taught a fifth (``cmd+l``), and the control layer knew more than
all of them. These tests pin the *link* between the layers, so a key can no longer be
taught without being declared, or declared without being executable.
"""

from __future__ import annotations

import re
from types import SimpleNamespace

import pytest

from artemis.actions.names import to_canonical_call
from artemis.core.keyboard import (
    FALLBACK_VOCABULARY,
    KeyBinding,
    KeyboardVocabulary,
    SEMANTIC_KEYS,
    UnsupportedKey,
    resolve_press_key,
)
from artemis.core.platform_extension import PlatformExtension, vocabulary_for
from artemis.drivers.ios.extension import IOS_VOCABULARY
from artemis.drivers.macos.extension import MACOS_VOCABULARY

PLATFORM_VOCABULARIES = {"macos": MACOS_VOCABULARY, "ios": IOS_VOCABULARY}


def _extension(vocabulary: KeyboardVocabulary) -> PlatformExtension:
    from artemis.core.capabilities import (
        CapabilityDeclaration,
        CapabilityId,
        CapabilityManifest,
    )

    return PlatformExtension(
        extension_id="test.extension",
        platform_family="test",
        capabilities=CapabilityManifest(
            adapter_id="test.extension",
            adapter_version="1",
            declarations=(CapabilityDeclaration(CapabilityId.KEYBOARD_KEY),),
        ),
        keyboard=vocabulary,
    )


def _ctx(vocabulary: KeyboardVocabulary | None = None):
    session = SimpleNamespace(adapter_state={})
    if vocabulary is not None:
        session.adapter_state["platform_extension"] = _extension(vocabulary)
    return SimpleNamespace(device_session=session)


# --- the vocabulary itself ------------------------------------------------------------


@pytest.mark.parametrize("platform", sorted(PLATFORM_VOCABULARIES))
def test_every_platform_key_is_a_known_semantic_name(platform):
    vocabulary = PLATFORM_VOCABULARIES[platform]

    unknown = vocabulary.keys - SEMANTIC_KEYS

    assert not unknown, f"{platform} declares names no dialect knows: {sorted(unknown)}"


@pytest.mark.parametrize("platform", sorted(PLATFORM_VOCABULARIES))
def test_app_scoped_keys_name_their_app_families(platform):
    vocabulary = PLATFORM_VOCABULARIES[platform]

    for binding in vocabulary.for_scope("app"):
        assert binding.app_families, f"{binding.key} is app-scoped but names no family"
    for binding in vocabulary.for_scope("system") + vocabulary.for_scope("field"):
        assert not binding.app_families, f"{binding.key} is not app-scoped"


def test_an_app_scoped_binding_without_a_family_is_rejected():
    with pytest.raises(ValueError, match="app families"):
        KeyBinding("address_bar", scope="app")


def test_a_duplicate_key_is_rejected():
    with pytest.raises(ValueError, match="duplicate key"):
        KeyboardVocabulary(
            adapter_id="test",
            bindings=(KeyBinding("enter"), KeyBinding("ENTER", chord="keypad_enter")),
        )


def test_macos_declares_browser_keys_that_ios_does_not():
    """App-level keys are a platform decision, not a global constant."""

    assert MACOS_VOCABULARY.binding("address_bar").app_families == frozenset({"browser"})
    assert MACOS_VOCABULARY.binding("address_bar").wire == "cmd+l"
    assert IOS_VOCABULARY.binding("address_bar") is None


# --- resolution: semantic name in, wire name out ---------------------------------------


@pytest.mark.parametrize(
    "key, expected",
    [
        ("address_bar", "cmd+l"),
        ("new_tab", "cmd+t"),
        ("refresh", "cmd+r"),
        ("select_all", "cmd+a"),
        ("escape", "escape"),
        ("KEYCODE_ENTER", "enter"),
        ("  address_bar  ", "cmd+l"),
    ],
)
def test_macos_resolves_semantic_names_to_chords(key, expected):
    assert resolve_press_key(key, MACOS_VOCABULARY) == expected


def test_a_raw_chord_is_not_an_agent_dialect_name():
    """The model must ask for ``address_bar``; ``cmd+l`` is a platform detail."""

    with pytest.raises(UnsupportedKey) as raised:
        resolve_press_key("cmd+l", MACOS_VOCABULARY)

    assert "ADDRESS_BAR" in str(raised.value), "the refusal has to name a key that works"


def test_ios_has_no_back_key_on_the_keyboard_route():
    binding = IOS_VOCABULARY.binding("back")

    assert binding is not None, "back exists on iOS, as a gesture"
    assert binding.route == "navigation", "a gesture must not be sent to the HID keyboard"


# --- the fallback is today's Android behaviour -----------------------------------------


def test_a_target_without_a_vocabulary_keeps_the_four_historical_keys():
    assert resolve_press_key("back", FALLBACK_VOCABULARY) == "back"
    assert resolve_press_key("APP_SWITCH", FALLBACK_VOCABULARY) == "app_switch"
    with pytest.raises(UnsupportedKey, match="ENTER, BACK, HOME, APP_SWITCH"):
        resolve_press_key("volume_up", FALLBACK_VOCABULARY)


def test_the_fallback_still_forwards_raw_key_events():
    assert resolve_press_key("KEYCODE_VOLUME_UP", FALLBACK_VOCABULARY) == "KEYCODE_VOLUME_UP"
    assert resolve_press_key("26", FALLBACK_VOCABULARY) == "26"


def test_a_declared_vocabulary_refuses_raw_passthrough():
    """A typo on a platform that declared its keys is a refusal, not a serial command."""

    with pytest.raises(UnsupportedKey):
        resolve_press_key("KEYCODE_VOLUME_UP", MACOS_VOCABULARY)


def test_vocabulary_for_falls_back_without_an_extension():
    assert vocabulary_for(_ctx()) is FALLBACK_VOCABULARY
    assert vocabulary_for(None) is FALLBACK_VOCABULARY
    assert vocabulary_for(_ctx(MACOS_VOCABULARY)) is MACOS_VOCABULARY


# --- the model-facing surface is a projection of the vocabulary ------------------------


def test_the_operator_shell_lists_exactly_the_declared_keys():
    from artemis.actions.specs import operator_shell_tool

    schema = operator_shell_tool(
        "press_key", keys=MACOS_VOCABULARY.key_list
    ).args_schema.model_json_schema()
    enum = schema["properties"]["key"]["enum"]

    assert tuple(enum) == MACOS_VOCABULARY.key_list
    assert "address_bar" in enum
    assert "cmd+l" not in enum, "the schema must not teach the wire chord"


def test_the_operator_shell_description_lists_the_declared_keys():
    from artemis.actions.specs import operator_shell_tool

    described = operator_shell_tool("press_key", keys=IOS_VOCABULARY.key_list)

    assert "address_bar" not in described.description
    for key in IOS_VOCABULARY.key_list:
        assert key in described.description


def test_a_key_dropped_from_the_vocabulary_disappears_from_every_projection():
    """The reverse self-proof: one declaration drives schema *and* runtime."""

    from artemis.actions.specs import operator_shell_tool

    trimmed = KeyboardVocabulary(
        adapter_id="test.trimmed",
        bindings=tuple(b for b in MACOS_VOCABULARY.bindings if b.key != "address_bar"),
    )

    enum = operator_shell_tool("press_key", keys=trimmed.key_list).args_schema.model_json_schema()[
        "properties"
    ]["key"]["enum"]
    assert "address_bar" not in enum
    with pytest.raises(UnsupportedKey):
        resolve_press_key("address_bar", trimmed)


# --- the prompt may only mention declared keys -----------------------------------------


def _mentioned_keys(body: str) -> set[str]:
    """Every key a prompt teaches through ``press_key`` (either spelling)."""

    names = set(re.findall(r'press_key\(\s*key\s*=\s*"([^"]+)"', body))
    names |= set(re.findall(r'press_key\(\s*"([^"]+)"', body))
    return {name.strip().lower() for name in names}


@pytest.mark.parametrize("platform", sorted(PLATFORM_VOCABULARIES))
def test_the_platform_prompt_teaches_only_declared_keys(platform):
    from artemis.drivers.ios.extension import _IOS_PROMPT_SECTION
    from artemis.drivers.macos.extension import _MACOS_PROMPT_SECTION

    section = {"macos": _MACOS_PROMPT_SECTION, "ios": _IOS_PROMPT_SECTION}[platform]
    vocabulary = PLATFORM_VOCABULARIES[platform]

    taught = _mentioned_keys(f"{section.title}\n{section.body}")

    assert taught, f"the {platform} guidance is supposed to teach keys"
    assert taught <= vocabulary.keys, (
        f"{platform} prompt teaches keys the Profile cannot press: "
        f"{sorted(taught - vocabulary.keys)}"
    )


# --- the control layer can actually execute what the vocabulary declares ---------------


@pytest.mark.parametrize("platform", sorted(PLATFORM_VOCABULARIES))
def test_every_keyboard_route_binding_is_executable_by_the_control_layer(platform):
    from artemis.adapters.legacy_control import Esp32HidControl

    vocabulary = PLATFORM_VOCABULARIES[platform]
    written: list[str] = []
    control = Esp32HidControl("/dev/fake", writer=written.append)

    for binding in vocabulary.bindings:
        if binding.route != "keyboard":
            continue
        control.press_named_key(binding.wire)

    assert written, "no command reached the firmware"


# --- both action entry paths agree -----------------------------------------------------


def test_the_operator_and_the_canonical_path_agree_on_a_semantic_key():
    from artemis.agents.operator.operator import OperatorNode

    state = SimpleNamespace(operator_raw_data={"width": 1672, "height": 1080})
    node = OperatorNode(_ctx(MACOS_VOCABULARY))

    actions, error = node._translate_and_validate_tool(
        {"name": "press_key", "args": {"key": "address_bar"}}, state
    )
    assert error is None
    assert actions == [{"action": "press_key", "keycode": "KEYCODE_ADDRESS_BAR"}]

    name, args = to_canonical_call(actions[0])
    assert (name, args) == ("press_key", {"key": "address_bar"})


def test_the_operator_refuses_a_chord_with_the_declared_list():
    from artemis.agents.operator.operator import OperatorNode

    state = SimpleNamespace(operator_raw_data={"width": 1672, "height": 1080})
    node = OperatorNode(_ctx(MACOS_VOCABULARY))

    actions, error = node._translate_and_validate_tool(
        {"name": "press_key", "args": {"key": "cmd+l"}}, state
    )

    assert actions == []
    assert "ADDRESS_BAR" in error


# --- the action entry translates exactly once ------------------------------------------


def test_the_action_entry_translates_the_semantic_key_once():
    from artemis.actions.device_actions import DeviceActionService

    service = DeviceActionService(_ctx(MACOS_VOCABULARY), port=object())
    state = SimpleNamespace()

    wire_name, wire_args, _, _ = service._translate("press_key", {"key": "address_bar"}, state)

    assert (wire_name, wire_args) == ("press_key", {"key": "cmd+l"})


def test_the_action_entry_refuses_an_undeclared_key_with_the_list():
    from artemis.actions.device_actions import DeviceActionService

    service = DeviceActionService(_ctx(MACOS_VOCABULARY), port=object())
    state = SimpleNamespace()

    with pytest.raises(ValueError) as raised:
        service._translate("press_key", {"key": "cmd+l"}, state)

    assert "ADDRESS_BAR" in str(raised.value)


# --- app families are a closed catalog, not free-form strings ---------------------------


def test_a_misspelled_app_family_is_rejected():
    """``{"browsers"}`` used to disable a binding silently."""

    from artemis.core.keyboard import AppFamily

    with pytest.raises(ValueError, match="unknown app family.*browsers"):
        KeyBinding("address_bar", scope="app", app_families={"browsers"})

    assert AppFamily.BROWSER in MACOS_VOCABULARY.binding("address_bar").app_families


def test_app_family_accepts_the_enum_and_the_plain_string():
    from artemis.core.keyboard import AppFamily

    binding = KeyBinding("address_bar", scope="app", app_families={AppFamily.BROWSER})

    assert binding.applies_to(AppFamily.BROWSER)
    assert binding.applies_to("Browser")
    assert not binding.applies_to("terminal")
    assert not binding.applies_to(None)


def test_every_declared_family_is_in_the_catalog():
    from artemis.core.keyboard import APP_FAMILIES

    for vocabulary in PLATFORM_VOCABULARIES.values():
        for binding in vocabulary.bindings:
            assert binding.app_families <= APP_FAMILIES
