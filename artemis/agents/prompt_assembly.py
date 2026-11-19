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

"""Helpers for assembling tool references into otherwise-static prompts.

Prompts stay hand-written text; only the spots that mention tools are assembled:

* **Enumeration slots** -- lists like ``(`click`, `swipe`, ... , or `wait_for_delay`)``
  are re-rendered from the actually-available tool set, so an absent tool never
  appears. With the full tool set the rendering reproduces the original wording
  byte-for-byte (ordering, backticks, Oxford ``or``/``and``), which is what the
  regression tests pin.
* **Instruction segments** -- self-contained blocks that teach one tool (e.g. the
  ``manage_app`` app-launching rule) are included only while that tool exists.

An unavailable tool therefore leaves no trace in the prompt at all -- the executable
definition of "an unimplemented tool must cost the model nothing".
"""

from collections.abc import Iterable, Sequence, Set

__all__ = [
    "append_platform_guidance",
    "gate_segment",
    "platform_prompt_vars",
    "render_tool_enum",
    "resolve_available",
]


def append_platform_guidance(prompt: str, ctx) -> str:
    """Append the Profile's prompt guidance once (ADR-010 D7).

    The guidance is data: the session's Platform Extension supplies the sections and
    L2 only renders them. A target whose Profile installs no guidance — and a context
    with no device session at all — leaves the prompt untouched, so L2 never needs to
    know which platform it is talking to.
    """

    from artemis.core.platform_extension import extension_from_context

    extension = extension_from_context(ctx)
    guidance = getattr(extension, "prompt_guidance", None) if extension is not None else None
    if guidance is None:
        return prompt
    marker = f"<!-- platform-extension:{guidance.guidance_id} -->"
    if marker in prompt:
        return prompt
    rendered = "\n\n".join(
        f"## {section.title}\n{section.body}" for section in guidance.sections
    )
    return prompt.rstrip() + "\n\n" + marker + "\n\n" + rendered


def render_tool_enum(
    tools: Sequence[str],
    available: Set[str],
    final_sep: str | None = None,
) -> str:
    """Renders an ordered, backticked tool enumeration limited to available tools.

    Args:
        tools: Tool names in the exact order the prompt historically used.
        available: Tools that currently exist.
        final_sep: ``"or"``/``"and"`` to join the last item Oxford-style
            (``"`a`, `b`, or `c`"``); ``None`` for a plain comma list.

    Returns:
        The rendered enumeration, or ``""`` when none of the tools are available.
    """
    ticked = [f"`{name}`" for name in tools if name in available]
    if not ticked:
        return ""
    if len(ticked) == 1:
        return ticked[0]
    if final_sep is None:
        return ", ".join(ticked)
    if len(ticked) == 2:
        return f"{ticked[0]} {final_sep} {ticked[1]}"
    return ", ".join(ticked[:-1]) + f", {final_sep} " + ticked[-1]


def gate_segment(segment: str, available: Set[str], *tools: str) -> str:
    """Returns ``segment`` when every tool it teaches is available, else ``""``."""
    if all(name in available for name in tools):
        return segment
    return ""


def resolve_available(available: Iterable[str] | None, full_set: Set[str]) -> Set[str]:
    """Normalizes an optional availability argument.

    ``None`` means "everything" -- callers that have no actuator wired yet keep
    today's output unchanged. Passing an explicit set opts into assembly.
    """
    if available is None:
        return full_set
    return frozenset(available)


#: What a target family calls itself and the noun it uses for the device. A Profile
#: supplies both through ``PlatformExtension.metadata``; L2 never branches on a platform
#: name (contract §2), so an absent extension simply gets the neutral wording.
DEFAULT_ROLE_TITLE = "Device Operator"
DEFAULT_DEVICE_NOUN = "device"


def platform_prompt_vars(ctx) -> dict[str, object]:
    """Prompt variables that describe the target family, as data.

    ``role_title``/``device_noun`` come from the Profile's extension metadata;
    ``has_ui_tree`` comes from the live capability view, so a target without an
    accessibility tree is never told to "prefer the element index".
    """

    from artemis.core.platform_extension import extension_from_context

    extension = extension_from_context(ctx) if ctx is not None else None
    metadata = getattr(extension, "metadata", None) or {}
    session = getattr(ctx, "device_session", None) if ctx is not None else None
    capabilities = getattr(session, "capabilities", None)
    return {
        "role_title": str(metadata.get("role_title") or DEFAULT_ROLE_TITLE),
        "device_noun": str(metadata.get("device_noun") or DEFAULT_DEVICE_NOUN),
        # No session at all is the legacy path: keep the element list rather than
        # silently changing the prompt for callers that never had one.
        "has_ui_tree": True
        if capabilities is None
        else bool(getattr(capabilities, "supports_ui_tree", False)),
    }
