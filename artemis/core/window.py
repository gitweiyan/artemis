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

"""Which application is in front, and which rectangle belongs to it (ADR-020).

Keystrokes go to whatever is frontmost: there is no per-window keyboard channel on an
HID board. The 2026-11-19 macOS run typed a URL and an Enter into the agent's own
Terminal because a wrong locator hit at (289, 58) raised the full-screen Terminal over
Safari, and nothing in the action layer noticed the application had changed.

This module is the contract that makes such a change observable to the *runner*, not
just to the model:

* :class:`ForegroundApp` -- which application is front, its family, and the rectangle
  its windows occupy (``None`` when the platform cannot tell);
* :class:`WindowInspectPort` -- the L4 port a Profile installs when it can answer;
* no policy: the guards that consume this live with the actions and the validator.

The model already reads the menu bar from the screenshot; that is not enough. An action
takes seconds (locate 5-6 s, dispatch 2-8 s), and a click can change the frontmost
application *inside* the action, after the model looked. A guard has to be a
deterministic predicate evaluated at dispatch time by the runner.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol, runtime_checkable

__all__ = ["ForegroundApp", "WindowInspectPort"]

Bounds = tuple[int, int, int, int]


@dataclass(frozen=True)
class ForegroundApp:
    """The frontmost application as the platform reports it.

    ``family`` is the :class:`artemis.core.keyboard.AppFamily` value when the platform
    recognises the application and ``""`` when it does not -- an unknown family is a
    fact, not an error.

    ``bounds`` is the union of the application's on-screen windows in the **0-1000
    normalized grid the action layer speaks**, not device pixels: the capture frame and
    the host's screen are different sizes (a 1728x1117 desktop reached the runner as
    1672x1080), and a pixel comparison across those two would be a coordinate-space
    bug. ``None`` means "this platform cannot say", which makes ownership checks fall
    through instead of guess.
    """

    app_id: str
    name: str = ""
    family: str = ""
    bounds: Bounds | None = None

    def __post_init__(self) -> None:
        app_id = str(self.app_id or "").strip()
        if not app_id:
            raise ValueError("app_id must not be empty")
        object.__setattr__(self, "app_id", app_id)
        object.__setattr__(self, "name", str(self.name or "").strip())
        object.__setattr__(self, "family", str(self.family or "").strip().lower())
        bounds = self.bounds
        if bounds is not None:
            try:
                left, top, right, bottom = (int(value) for value in bounds)
            except (TypeError, ValueError) as exc:
                raise ValueError(f"bounds must be four integers, got {bounds!r}") from exc
            if right <= left or bottom <= top:
                raise ValueError(f"bounds must have positive area, got {bounds!r}")
            object.__setattr__(self, "bounds", (left, top, right, bottom))

    def same_app(self, other: ForegroundApp | None) -> bool:
        """Whether ``other`` is the same application (bundle/package identity)."""
        if other is None:
            return False
        return self.app_id.strip().lower() == other.app_id.strip().lower()

    def contains(self, x: int, y: int) -> bool | None:
        """Whether a normalized point lies inside this application's windows.

        ``None`` when the platform did not report bounds: callers must fall through,
        never treat "unknown" as "outside".
        """
        if self.bounds is None:
            return None
        left, top, right, bottom = self.bounds
        return left <= int(x) <= right and top <= int(y) <= bottom

    def describe(self) -> str:
        label = self.name or self.app_id
        if self.family and self.family not in label.lower():
            return f"{label} ({self.family})"
        return label


@runtime_checkable
class WindowInspectPort(Protocol):
    """Reports the frontmost application; ``None`` when it cannot be determined."""

    def foreground(self) -> ForegroundApp | None: ...
