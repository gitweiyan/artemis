"""Role wording and the element-index instructions follow the *target*, not Android."""

from __future__ import annotations

from types import SimpleNamespace

from jinja2 import Template

from artemis.agents.prompt_assembly import (
    DEFAULT_DEVICE_NOUN,
    DEFAULT_ROLE_TITLE,
    platform_prompt_vars,
)
from artemis.agents.operator.prompts import load_operator_prompts
from artemis.core.capabilities import CapabilityManifest
from artemis.core.platform_extension import PlatformExtension


def _ctx(*, ui_tree: bool, metadata: dict[str, str] | None = None, extension: bool = True):
    session = SimpleNamespace(
        adapter_state={},
        capabilities=SimpleNamespace(supports_ui_tree=ui_tree),
    )
    if extension:
        session.adapter_state["platform_extension"] = PlatformExtension(
            extension_id="test",
            platform_family="test",
            capabilities=CapabilityManifest(adapter_id="test", adapter_version="1"),
            metadata=metadata or {},
        )
    return SimpleNamespace(device_session=session)


def test_a_profile_supplies_the_role_and_the_device_noun():
    ctx = _ctx(
        ui_tree=False, metadata={"role_title": "macOS Device Operator", "device_noun": "Mac"}
    )

    variables = platform_prompt_vars(ctx)

    assert variables["role_title"] == "macOS Device Operator"
    assert variables["device_noun"] == "Mac"
    assert variables["has_ui_tree"] is False


def test_without_a_profile_the_wording_is_neutral():
    variables = platform_prompt_vars(_ctx(ui_tree=True, extension=False))

    assert variables["role_title"] == DEFAULT_ROLE_TITLE
    assert variables["device_noun"] == DEFAULT_DEVICE_NOUN
    assert variables["has_ui_tree"] is True


def test_a_target_without_a_tree_is_not_told_to_use_element_indexes():
    ctx = _ctx(ui_tree=False, metadata={"role_title": "macOS Device Operator"})
    template = load_operator_prompts()["main_template"]

    rendered = Template(template).render(
        **platform_prompt_vars(ctx),
        initial_goal="read the page",
        max_burst_actions=2,
        max_tool_calls=20,
        verification_active=False,
        checks_active=False,
        midway_checks_active=False,
        plan_grammar="",
        transcript_history=False,
        search_history=False,
        replay_steps=False,
        get_step_screenshot=False,
        available_tools=frozenset(),
    )

    assert "You are the macOS Device Operator." in rendered
    assert "There is no element list for this target" in rendered
    assert "prioritize using element indexes" not in rendered
    assert "Android Device Operator" not in rendered


def test_a_target_with_a_tree_keeps_the_index_instructions():
    ctx = _ctx(ui_tree=True)
    template = load_operator_prompts()["main_template"]

    rendered = Template(template).render(
        **platform_prompt_vars(ctx),
        initial_goal="open settings",
        max_burst_actions=2,
        max_tool_calls=20,
        verification_active=False,
        checks_active=False,
        midway_checks_active=False,
        plan_grammar="",
        transcript_history=False,
        search_history=False,
        replay_steps=False,
        get_step_screenshot=False,
        available_tools=frozenset(),
    )

    assert "You are the Device Operator." in rendered
    assert "prioritize using element indexes" in rendered
    assert "There is no element list for this target" not in rendered


def test_the_flash_template_uses_the_same_variables():
    from pathlib import Path

    template = (Path("artemis/agents/flash").resolve() / "flash_runner.md").read_text(
        encoding="utf-8"
    )

    macos = Template(template).render(
        goal="read the page",
        available_tools=frozenset(),
        role_title="macOS Device Operator",
        device_noun="Mac",
        has_ui_tree=False,
    )
    assert "highly efficient macOS Device Operator" in macos
    assert "the Mac is an asynchronous" in macos
    assert "There is no element list" in macos
    assert "Prefer the element index" not in macos

    android = Template(template).render(
        goal="open settings",
        available_tools=frozenset(),
        role_title="Android Device Operator",
        device_noun="phone",
        has_ui_tree=True,
    )
    assert "Prefer the element index" in android
    assert "There is no element list" not in android


def test_android_supplies_its_own_identity_without_shadowing_capabilities():
    """The neutral default must not cost Android its name (or its backend evidence)."""
    from io import BytesIO

    from PIL import Image

    from artemis.devices.app_session import build_app_session
    from artemis.drivers.android.extension import build_android_extension

    from artemis.devices.access_means import find_backend

    class Driver:
        capabilities = None
        observation_means = find_backend("android.helper")
        screen_size = (1080, 2400)
        last_capture_error = False

        async def get_screen_data(self):
            raise AssertionError("not used")

    session = build_app_session(Driver())
    session.adapter_state["platform_extension"] = build_android_extension()
    ctx = SimpleNamespace(device_session=session)

    variables = platform_prompt_vars(ctx)
    assert variables["role_title"] == "Android Device Operator"
    assert variables["device_noun"] == "phone"
    assert variables["has_ui_tree"] is True
    # the identity manifest declares nothing, so the real backend still owns the record
    record = session.capability_view["ui_tree.read"]
    assert record.source == "manifest:android.helper"
