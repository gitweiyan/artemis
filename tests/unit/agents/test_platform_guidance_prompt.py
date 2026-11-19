"""Prompt guidance is Profile data, never a platform branch inside L2 (ADR-010 D7).

The rules for a target family (keyboard-first navigation, "BACK is a gesture", pinyin
typing) live in that family's Platform Extension. L2 only renders whatever the session
installed — it must not know what an iPhone is.
"""

from __future__ import annotations

from types import SimpleNamespace

from artemis.agents.prompt_assembly import append_platform_guidance
from artemis.core.capabilities import CapabilityManifest
from artemis.core.platform_extension import (
    PlatformExtension,
    PromptGuidance,
    PromptSection,
)


def _ctx(platform="ios", *, guidance=None):
    extension = None
    if guidance is not None:
        extension = PlatformExtension(
            extension_id="test.keyboard",
            platform_family=platform,
            capabilities=CapabilityManifest("test", "1"),
            prompt_guidance=guidance,
        )
    return SimpleNamespace(
        device=SimpleNamespace(mobile_platform=platform),
        device_session=SimpleNamespace(adapter_state={"platform_extension": extension})
        if extension is not None
        else None,
    )


def _guidance():
    return PromptGuidance(
        guidance_id="test.keyboard",
        sections=(PromptSection("rule", "Profile rule", "Use the profile keyboard rule."),),
    )


def test_profile_guidance_is_appended_once():
    ctx = _ctx(guidance=_guidance())

    prompt = append_platform_guidance("BASE", ctx)

    assert prompt.startswith("BASE")
    assert "## Profile rule" in prompt
    assert "Use the profile keyboard rule." in prompt
    assert append_platform_guidance(prompt, ctx) == prompt, "idempotent"


def test_guidance_is_data_not_a_platform_branch():
    """Any target family gets its guidance; nothing here checks for "ios"."""
    for family in ("ios", "macos", "android", "tv"):
        prompt = append_platform_guidance("BASE", _ctx(family, guidance=_guidance()))
        assert "Use the profile keyboard rule." in prompt, family


def test_a_device_without_an_extension_gets_no_guidance():
    """The legacy per-platform fallback is gone: an unextended iOS context stays bare.

    Every production path installs the Profile's extension (build_ios_profile →
    build_uvc_hid_session → policy.extension_factory), so the fallback was dead code
    that duplicated the guidance text in L2.
    """
    for family in ("ios", "android", "macos"):
        assert append_platform_guidance("BASE", _ctx(family)) == "BASE", family


def test_a_context_without_a_session_is_left_alone():
    assert append_platform_guidance("BASE", SimpleNamespace(device=None)) == "BASE"
    assert append_platform_guidance("BASE", None) == "BASE"


def test_the_platform_named_l2_module_is_gone():
    """ADR-010 D7: L2 must not own iOS guidance. Pinned so it cannot come back."""
    from pathlib import Path

    module = Path(__file__).resolve().parents[3] / "artemis/agents/ios_shortcuts.py"
    assert not module.exists(), "platform guidance belongs to the Profile (L4)"
