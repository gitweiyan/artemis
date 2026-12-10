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

"""The one declaration of which keys a Profile can press (ADR-019).

``press_key`` used to be described in four places that drifted in both directions:
the tool schema advertised 14 keys, the Operator accepted 4, the wire layer had its
own special cases, and the control layer knew ~20 names plus arbitrary ``mod+key``
chords. The 2026-11-19 macOS run paid for it: the prompt taught ``cmd+l``, the
Operator rejected it, and the model was pushed into the pointer path where a locator
hit on another window sent the URL and an Enter keystroke into a shell.

This module is the contract, and only the contract:

* a :class:`KeyBinding` says what the agent calls a key (``address_bar``), what the
  wire layer must execute (``cmd+l``), and **when it is applicable** (``scope``);
* a :class:`KeyboardVocabulary` is the Profile's list of them;
* :func:`resolve_press_key` is the single semantic-name -> wire-name translation.

Platforms differ by vocabulary, never by an ``if platform == ...`` in L2: macOS
declares ``address_bar`` -> ``cmd+l``, iOS does not declare it at all, and a target
with no vocabulary falls back to :data:`FALLBACK_VOCABULARY`, whose four keys and raw
``KEYCODE_*`` passthrough are exactly the historical Android behaviour.

Scope is data here because it decides *applicability*, not just ownership:

* ``system`` -- true whatever is frontmost (``home``, ``escape``, ``app_switch``);
* ``app`` -- only inside the named app families (``address_bar`` is a browser key;
  in Finder ``Cmd+L`` means "go to folder", in Terminal it clears the screen);
* ``field`` -- meaning changes with text-field focus (``tab``, arrows, ``delete``).

App-scoped bindings are *declared and projected* here; gating them on the observed
frontmost application needs ``window.inspect`` (ADR-020). Until that lands they are
sent, and the caller marks the action unverified.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Iterable

__all__ = [
    "APP_FAMILIES",
    "AppFamily",
    "FALLBACK_VOCABULARY",
    "KeyBinding",
    "KeyboardVocabulary",
    "KEYCODE_PREFIX",
    "ROUTES",
    "SCOPES",
    "SEMANTIC_KEYS",
    "UnsupportedKey",
    "normalize_app_family",
    "resolve_press_key",
]

KEYCODE_PREFIX = "keycode_"


class AppFamily(StrEnum):
    """The target applications a binding can be scoped to (ADR-019 §2.2).

    Closed on purpose. ``scope="app"`` is only meaningful if the family it names is
    a known one; a free-form string lets a typo (``"browsers"``) disable a binding
    silently, which is the same class of defect as the four drifting key tables this
    contract replaced. Each entry is justified by a window actually observed on the
    macOS rig: the browser was the 2026-11-19 target, the terminal was the window the
    locator hit by mistake, and Finder/System Settings are the other two surfaces the
    rig experiments touch.

    ADR-020 (app recipes) selects content by these families; adding one is a contract
    change, not a Profile decision.
    """

    BROWSER = "browser"
    FINDER = "finder"
    TERMINAL = "terminal"
    SETTINGS = "settings"


#: Every legal app-family value, as plain strings.
APP_FAMILIES: frozenset[str] = frozenset(family.value for family in AppFamily)


def normalize_app_family(family: object) -> str:
    """``AppFamily`` or string -> its lower-case value."""

    value = getattr(family, "value", family)
    return str(value if value is not None else "").strip().lower()


#: Where a binding's wire name goes. ``navigation`` bindings are not keystrokes at
#: all (iOS/macOS ``back`` is the navigation port / a left-edge drag).
SCOPES: tuple[str, ...] = ("system", "app", "field")
ROUTES: tuple[str, ...] = ("keyboard", "navigation")

#: Every semantic name any dialect may use. ``artemis.actions.names`` reads it to
#: decide whether a recorded key is a name or an opaque ``KEYCODE_*`` passthrough;
#: it deliberately lists the union of all platforms, never one platform's subset.
SEMANTIC_KEYS: frozenset[str] = frozenset(
    {
        "app_switch",
        "address_bar",
        "back",
        "backspace",
        "close",
        "close_window",
        "delete",
        "down",
        "enter",
        "esc",
        "escape",
        "fullscreen",
        "home",
        "left",
        "menu",
        "new_tab",
        "new_window",
        "next_input_source",
        "previous_input_source",
        "refresh",
        "right",
        "search",
        "select_all",
        "shift_tab",
        "space",
        "tab",
        "up",
    }
)


def normalize_key(key: object) -> str:
    """Lower-cases a key name and drops the historical ``KEYCODE_`` prefix."""

    text = str(key if key is not None else "").strip()
    if text.lower().startswith(KEYCODE_PREFIX):
        text = text[len(KEYCODE_PREFIX) :]
    return text.strip().lower()


class UnsupportedKey(ValueError):
    """A key the installed vocabulary does not declare.

    Carries the acceptable set so the caller can hand the model a real list instead
    of a bare refusal -- the 2026-11-19 failure mode was a refusal that named four
    keys while the prompt taught a fifth.
    """

    def __init__(self, key: str, supported: Iterable[str]) -> None:
        self.key = key
        self.supported = tuple(supported)
        names = ", ".join(name.upper() for name in self.supported) or "(none)"
        super().__init__(f"Unsupported key {key!r}. Supported keys: {names}.")


@dataclass(frozen=True)
class KeyBinding:
    """One key the Profile can press, and when it is applicable.

    ``chord`` is what the control layer must execute (``cmd+l``, ``shift+tab``). It is
    ``None`` when the semantic name is itself the wire name (``escape``, ``enter``), so
    the vocabulary carries no redundant mapping for the common case.
    """

    key: str
    chord: str | None = None
    scope: str = "system"
    app_families: frozenset[str] = frozenset()
    route: str = "keyboard"
    destructive: bool = False

    def __post_init__(self) -> None:
        key = normalize_key(self.key)
        if not key:
            raise ValueError("key must not be empty")
        if any(character.isspace() for character in key):
            raise ValueError(f"key {key!r} must not contain whitespace")
        object.__setattr__(self, "key", key)

        chord = self.chord
        if chord is not None:
            chord = str(chord).strip().lower()
            if not chord:
                raise ValueError(f"chord for {key!r} must not be empty")
            object.__setattr__(self, "chord", chord)

        scope = str(self.scope or "").strip().lower()
        if scope not in SCOPES:
            raise ValueError(f"unknown scope {self.scope!r} for {key!r}; use {SCOPES}")
        object.__setattr__(self, "scope", scope)

        families = frozenset(
            normalize_app_family(family)
            for family in self.app_families
            if normalize_app_family(family)
        )
        if scope == "app" and not families:
            raise ValueError(f"app-scoped key {key!r} must name the app families it works in")
        if scope != "app" and families:
            raise ValueError(f"{scope}-scoped key {key!r} must not carry app families")
        unknown = families - APP_FAMILIES
        if unknown:
            raise ValueError(
                f"unknown app family {sorted(unknown)} for {key!r}; use one of"
                f" {', '.join(sorted(APP_FAMILIES))}"
            )
        object.__setattr__(self, "app_families", families)

        route = str(self.route or "").strip().lower()
        if route not in ROUTES:
            raise ValueError(f"unknown route {self.route!r} for {key!r}; use {ROUTES}")
        object.__setattr__(self, "route", route)

    @property
    def wire(self) -> str:
        """The name the control layer receives for this binding."""
        return self.chord or self.key

    def applies_to(self, app_family: str | None) -> bool:
        """Whether this binding is meaningful with ``app_family`` frontmost.

        ``field``-scoped bindings are always sent: there is no focus observation yet,
        and the model is told to verify the effect on the next frame.
        """
        if self.scope != "app":
            return True
        return normalize_app_family(app_family) in self.app_families


@dataclass(frozen=True)
class KeyboardVocabulary:
    """A Profile's declared keys (ADR-019).

    ``raw_keys`` keeps the historical passthrough for ``KEYCODE_*``/numeric key events.
    It defaults to ``False`` for platforms that declare a vocabulary -- a typo must be
    a refusal with a list, not a serial command the firmware rejects. The fallback
    vocabulary (Android, and every target with no extension) turns it on, which is
    what today's behaviour is.
    """

    adapter_id: str
    bindings: tuple[KeyBinding, ...] = ()
    raw_keys: bool = False

    def __post_init__(self) -> None:
        adapter_id = str(self.adapter_id or "").strip()
        if not adapter_id:
            raise ValueError("adapter_id must not be empty")
        object.__setattr__(self, "adapter_id", adapter_id)
        bindings = tuple(self.bindings)
        seen: set[str] = set()
        for binding in bindings:
            if not isinstance(binding, KeyBinding):
                raise TypeError(f"bindings must be KeyBinding, got {type(binding).__name__}")
            if binding.key in seen:
                raise ValueError(f"duplicate key {binding.key!r} in vocabulary {adapter_id!r}")
            seen.add(binding.key)
        object.__setattr__(self, "bindings", bindings)

    # --- the model-facing surface -----------------------------------------------------

    @property
    def key_list(self) -> tuple[str, ...]:
        """Declared keys in declaration order -- the order the model sees."""
        return tuple(binding.key for binding in self.bindings)

    @property
    def keys(self) -> frozenset[str]:
        return frozenset(self.key_list)

    @property
    def destructive_keys(self) -> frozenset[str]:
        return frozenset(b.key for b in self.bindings if b.destructive)

    # --- lookup -----------------------------------------------------------------------

    def binding(self, key: object) -> KeyBinding | None:
        name = normalize_key(key)
        for candidate in self.bindings:
            if candidate.key == name:
                return candidate
        return None

    def accepts(self, key: object) -> bool:
        return self.binding(key) is not None

    def for_scope(self, scope: str) -> tuple[KeyBinding, ...]:
        wanted = str(scope or "").strip().lower()
        return tuple(binding for binding in self.bindings if binding.scope == wanted)

    def for_app(self, app_family: str | None) -> tuple[KeyBinding, ...]:
        """Bindings that apply with ``app_family`` frontmost (system + matching app)."""
        return tuple(binding for binding in self.bindings if binding.applies_to(app_family))

    def wire_key(self, key: object) -> str:
        binding = self.binding(key)
        if binding is None:
            raise UnsupportedKey(str(key), self.key_list)
        return binding.wire


def resolve_press_key(key: object, vocabulary: KeyboardVocabulary) -> str:
    """Translate one agent-facing key name into the wire name (ADR-019 §2.4).

    The single translation point for both action entry paths, so the Operator's Pro
    path and the Validator's canonical path cannot disagree about what ``address_bar``
    means. Raises :class:`UnsupportedKey` -- never silently forwards a name the
    Profile did not declare, except for the raw ``KEYCODE_*``/numeric passthrough that
    ``raw_keys`` targets still rely on.
    """

    raw = str(key if key is not None else "").strip()
    binding = vocabulary.binding(raw)
    if binding is not None:
        return binding.wire

    if vocabulary.raw_keys:
        if raw.lower().startswith(KEYCODE_PREFIX) or raw.isdigit():
            return raw

    raise UnsupportedKey(raw, vocabulary.key_list)


#: What a target with no declared vocabulary gets: exactly the four names the
#: Operator has always accepted, with the raw passthrough Android relies on.
FALLBACK_VOCABULARY = KeyboardVocabulary(
    adapter_id="keyboard.fallback",
    bindings=(
        KeyBinding("enter"),
        KeyBinding("back"),
        KeyBinding("home"),
        KeyBinding("app_switch"),
    ),
    raw_keys=True,
)
