"""macOS platform extension: Spotlight launch, Cmd+[ back, ASCII text (ADR-010).

The target is a Mac reached over HDMI in / USB HID out. There is no Accessibility tree
and no shell, so everything semantic that is not a click or a keystroke lives here, and
the generic layers keep seeing only the ``PlatformExtension`` ports.
"""

from __future__ import annotations

from typing import Any, Callable

from artemis.core.capabilities import (
    CapabilityDeclaration,
    CapabilityId,
    CapabilityManifest,
)
from artemis.core.keyboard import AppFamily, KeyBinding, KeyboardVocabulary
from artemis.core.platform_extension import (
    AppLifecycleResult,
    PlatformExtension,
    PromptGuidance,
    PromptSection,
    TextInputPlan,
    TextInputPolicy,
)

__all__ = [
    "MACOS_EXTENSION_ID",
    "MACOS_VOCABULARY",
    "MacosAppLifecycle",
    "MacosNavigation",
    "MacosPlatformExtension",
    "MacosTextInput",
    "build_macos_extension",
]

MACOS_EXTENSION_ID = "macos.keyboard_pointer"

#: Every key this Profile can press (ADR-019). Scope is data: ``system`` bindings hold
#: whatever is frontmost, ``app`` bindings only where the named app family is (``Cmd+L``
#: is the browser's address bar, ``Cmd+L`` in Finder means "go to folder").
MACOS_VOCABULARY = KeyboardVocabulary(
    adapter_id=MACOS_EXTENSION_ID,
    bindings=(
        KeyBinding("enter"),
        KeyBinding("escape"),
        KeyBinding("tab"),
        KeyBinding("shift_tab", chord="shift+tab"),
        KeyBinding("space"),
        KeyBinding("delete"),
        KeyBinding("up"),
        KeyBinding("down"),
        KeyBinding("left"),
        KeyBinding("right"),
        KeyBinding("select_all", chord="cmd+a"),
        KeyBinding("home"),  # the control layer's home chord is Cmd+H
        KeyBinding("app_switch"),  # Cmd+Tab
        KeyBinding("search"),  # Cmd+Space (Spotlight)
        KeyBinding("close", destructive=True),  # Cmd+W
        KeyBinding("back", route="navigation"),  # Cmd+[ through the navigation port
        KeyBinding("previous_input_source", chord="ctrl+space"),
        KeyBinding("next_input_source", chord="ctrl+opt+space"),
        KeyBinding(
            "address_bar", chord="cmd+l", scope="app", app_families=frozenset({AppFamily.BROWSER})
        ),
        KeyBinding(
            "new_tab", chord="cmd+t", scope="app", app_families=frozenset({AppFamily.BROWSER})
        ),
        KeyBinding(
            "new_window", chord="cmd+n", scope="app", app_families=frozenset({AppFamily.BROWSER})
        ),
        KeyBinding(
            "refresh", chord="cmd+r", scope="app", app_families=frozenset({AppFamily.BROWSER})
        ),
        # "Enter Full Screen" is the same chord in every macOS app, and it is the one
        # thing that stops a *moving* desktop window from making clicks fail with
        # screen_changed (MC1, 2026-11-27: a live terminal's elapsed counter cost a tap).
        # It is a toggle, so the caller must know the window is not already full screen.
        KeyBinding("fullscreen", chord="ctrl+cmd+f"),
    ),
)

_MACOS_PROMPT_SECTION = PromptSection(
    section_id="macos.keyboard",
    title="macOS: drive the keyboard, not the wallpaper",
    body="""You are controlling a Mac through an HDMI capture card and a USB HID board. There
is no accessibility tree, no shell and no clipboard: every action is a click at a
screen coordinate or a keystroke.

Rules that save turns:

1. Text goes to the *focused* field. Click the field first when it is not obviously
   focused; typing into the desktop does nothing.
2. The browser address bar is `press_key(key="address_bar")`; then `type` the URL (or use
   `input_text` with the address bar already focused) and press Enter. `new_tab` opens a
   tab, `new_window` a window, `close` closes one. Do not hunt for the address bar with
   the pointer unless `address_bar` visibly fails.
3. If there is no browser window at all, launch it first: `manage_app(action="launch",
   app_name="Chrome")` (Spotlight), or `press_key(key="new_window")` when it is already
   frontmost. Clicking an address bar that does not exist changes nothing and counts as
   a failed action.
4. Typing is ASCII (letters, digits, common punctuation). Chinese text cannot be typed
   by this board — prefer URLs, search in English, or on-screen controls.
5. Destructive shortcuts are real here: `Cmd+Q` quits the app, `Cmd+W` closes the
   window, `Cmd+H` hides it. Use them only when the goal asks for it.
6. A click that changes nothing on screen is reported as a failed action. Clicking
   empty desktop is therefore a dead end; aim at a control that reacts.
7. Launch apps with `manage_app(action="launch", ...)`: it presses `Cmd+Space`, types
   the name and opens the top hit (Spotlight). Verify the next screen.
8. Permission sheets (location, local network) may appear over the page. `Escape` or
   the "don't allow" button dismisses them; the page content behind them is still real.
9. Input sources: `press_key(key="previous_input_source")` selects the previous input
   source and `next_input_source` the next one (the macOS defaults). Opening the input
   menu once shows
   every installed source and a checkmark on the active one: read it, and if the state is
   already what the goal asks for, report the answer — do not press Escape and open the
   same menu again to re-confirm. A menu you opened yourself is a one-shot probe.
10. **Describing an input field.** When the target is a text field, the description
   carries three things, no exceptions: (1) *where* — the surface and the bar ("in the
   search bar at the top of the page", "inside the dialog"), not just "top"; (2) *the
   literal inside it, quoted* — the placeholder or the text already typed ("showing
   「Search products」"), or state that it is an empty box with no placeholder; (3) *one
   shape or landmark* — "white rounded pill", "grey rounded field with a magnifier on
   the left", "single-line box with an underline", "the white URL bar". Before writing
   it, ask: could another control on this screen match my sentence? If yes, add the one
   feature only this field has. Never a bare noun ("search box", "address bar", "input
   field") — those describe a category, and on a busy screen the locator answers with a
   whole region: `Chrome 地址栏` came back as a box 269 grid units tall that swallowed
   the tab strip, the bookmarks bar and the page's own search box, while `地址栏里显示
   网址的白条` came back 31 units tall (2026-11-27).
11. `press_key(key="fullscreen")` is Cmd+Ctrl+F (Enter Full Screen). Use it when the app
   you are driving does not cover the screen: any *other* window still moving (a terminal
   printing output, a video, a clock) changes the frame between your observation and the
   click, and the driver then refuses the click as `screen_changed`. `launch_app` already
   goes full screen for you; this key is for apps you brought forward another way.
12. When the goal is already satisfied, say so and end the turn. Every extra probe costs
   a full turn (several seconds), and repeating a probe you already answered is the most
   common way a correct run gets stopped by the stagnation guard.""",
)


#: ``ARTEMIS_MACOS_FULLSCREEN_LAUNCH=0`` keeps the historical plain launch.
ENV_FULLSCREEN_LAUNCH = "ARTEMIS_MACOS_FULLSCREEN_LAUNCH"
#: The full-screen chord, shared by the vocabulary and the launch path.
FULLSCREEN_CHORD = "ctrl+cmd+f"
#: How long to wait for the launched app to become frontmost before full-screening it.
#: Sending the chord earlier would full-screen whatever was in front (the terminal, in the
#: 2026-11-27 run) instead of the app we just launched. The wait ends as soon as the app is
#: frontmost; the budget only matters for a cold start that restores a heavy session.
FULLSCREEN_SETTLE_S = 4.0
FULLSCREEN_POLL_S = 0.2
#: A window covering at least this share of the screen is already full screen; pressing
#: the (toggle) chord again would leave full screen.
FULLSCREEN_COVERAGE = 0.98


def fullscreen_launch_enabled(env: Any = None) -> bool:
    import os

    source = os.environ if env is None else env
    raw = str(source.get(ENV_FULLSCREEN_LAUNCH, "1")).strip().lower()
    return raw not in {"0", "false", "off", "no"}


def _app_matches(app: Any, wanted: str) -> bool:
    """Whether a frontmost app is the one the agent asked to launch.

    Spotlight accepts a prefix ("Chrom" finds Chrome), and NSWorkspace reports the
    bundle's name ("Google Chrome"), so neither side contains the other reliably.
    """

    needle = str(wanted or "").strip().lower()
    if not needle:
        return False
    for field in (getattr(app, "name", ""), getattr(app, "app_id", "")):
        value = str(field or "").strip().lower()
        if value and (needle in value or value in needle):
            return True
    return False


def _already_fullscreen(app: Any) -> bool:
    bounds = getattr(app, "bounds", None)
    if not bounds or len(bounds) < 4:
        return False
    left, top, right, bottom = (int(value) for value in bounds[:4])
    area = max(0, right - left) * max(0, bottom - top) / 1_000_000
    return area >= FULLSCREEN_COVERAGE


class MacosAppLifecycle:
    """Launch/quit through the keyboard; the caller verifies the resulting screen."""

    def __init__(self, control, *, capture=None, window_inspect=None) -> None:
        self.control = control
        self.capture = capture
        self.window_inspect = window_inspect

    def launch(self, identifier: str) -> AppLifecycleResult:
        name = str(identifier or "").strip()
        if not name:
            return AppLifecycleResult(False, "an app name is required", needs_observation=False)
        if not name.isascii():
            return AppLifecycleResult(
                False, f"the HID board types ASCII only: {name!r}", needs_observation=False
            )
        try:
            self.control.press_named_key("spotlight")
            self.control.type_text(name)
            self.control.press_named_key("enter")
        except (OSError, RuntimeError, ValueError, AttributeError) as exc:
            return AppLifecycleResult(
                False, f"Spotlight launch failed: {exc}", needs_observation=False
            )
        note = self._enter_fullscreen(name) if fullscreen_launch_enabled() else ""
        # Spotlight needs a moment; the caller must look at the next frame anyway.
        return AppLifecycleResult(
            True, f"Spotlight launch requested for {name!r}{note}", needs_observation=True
        )

    def _enter_fullscreen(self, name: str) -> str:
        """Full-screens the launched app, so the captured desktop holds only that app.

        A single moving window anywhere on the desktop changes the frame between the
        observation and the click, and the driver then refuses the click as
        ``screen_changed``. Full screen removes every other window from the picture.
        """

        import time

        inspect = self.window_inspect
        if inspect is None:
            # No way to tell which app is frontmost: the chord could full-screen the
            # wrong window, so it is not sent.
            return "; fullscreen skipped (no window.inspect on this rig)"
        deadline = time.monotonic() + FULLSCREEN_SETTLE_S
        app = None
        while time.monotonic() < deadline:
            app = inspect.foreground()
            if app is not None and _app_matches(app, name):
                break
            time.sleep(FULLSCREEN_POLL_S)
        else:
            app = None
        if app is None:
            return f"; fullscreen skipped ({name!r} did not become frontmost)"
        if _already_fullscreen(app):
            return "; already full screen"
        try:
            self.control.press_named_key(FULLSCREEN_CHORD)
        except (OSError, RuntimeError, ValueError, AttributeError) as exc:
            return f"; fullscreen failed: {exc}"
        return "; went full screen (Cmd+Ctrl+F)"

    def stop(self, identifier: str | None = None) -> AppLifecycleResult:
        try:
            self.control._timed("keymod 8 20")  # Cmd+Q quits the frontmost app
        except (OSError, RuntimeError, ValueError, AttributeError) as exc:
            return AppLifecycleResult(False, f"quit failed: {exc}", needs_observation=False)
        return AppLifecycleResult(
            True, "quit requested for the frontmost app", needs_observation=True
        )

    def current(self) -> str | None:
        return None


class MacosNavigation:
    """BACK is ``Cmd+[``; ``home`` hides the frontmost app (the closest analogue)."""

    def __init__(self, control) -> None:
        self.control = control

    def back(self) -> None:
        self.control._timed("keymod 8 47")  # Cmd+[

    def home(self) -> None:
        self.control._timed("keymod 8 11")  # Cmd+H hides the app

    def app_switch(self) -> None:
        self.control._timed("keymod 8 43")  # Cmd+Tab


class MacosTextInput(TextInputPolicy):
    """The board types ASCII (letters, digits, common punctuation) and nothing else."""

    def prepare(self, text: str) -> TextInputPlan:
        prepared = str(text)
        if not prepared.isascii():
            raise ValueError(
                f"this HID board types ASCII only, refusing {prepared!r}; use a URL, an"
                " English query, or an on-screen control instead"
            )
        return TextInputPlan(text=prepared, encoding="ascii")


class MacosPlatformExtension(PlatformExtension):
    """The macOS profile's extension, with its capability manifest."""

    @classmethod
    def build(
        cls, control, *, sink=None, capture=None, locator=None, window_inspect=None
    ) -> MacosPlatformExtension:
        if window_inspect is None:
            from artemis.drivers.macos.window_inspect import build_macos_window_inspect

            window_inspect = build_macos_window_inspect()
        capabilities = CapabilityManifest(
            adapter_id=MACOS_EXTENSION_ID,
            adapter_version="1",
            declarations=(
                CapabilityDeclaration(CapabilityId.APP_LAUNCH),
                CapabilityDeclaration(CapabilityId.KEYBOARD_KEY),
                CapabilityDeclaration(CapabilityId.TEXT_INPUT),
                *(
                    (CapabilityDeclaration(CapabilityId.GROUNDING_LOCATE),)
                    if locator is not None
                    else ()
                ),
                *(
                    # Declared with its precondition: the answer describes this machine,
                    # which is the target only when the rig drives itself (ADR-020).
                    (
                        CapabilityDeclaration(
                            CapabilityId.WINDOW_INSPECT,
                            preconditions=("host==target",),
                        ),
                    )
                    if window_inspect is not None
                    else ()
                ),
            ),
        )
        return cls(
            extension_id=MACOS_EXTENSION_ID,
            platform_family="macos",
            capabilities=capabilities,
            app_lifecycle=MacosAppLifecycle(
                control, capture=capture, window_inspect=window_inspect
            ),
            navigation=MacosNavigation(control),
            text_input=MacosTextInput(),
            grounding=locator,
            prompt_guidance=PromptGuidance(
                guidance_id="macos.keyboard",
                sections=(_MACOS_PROMPT_SECTION,),
            ),
            keyboard=MACOS_VOCABULARY,
            window_inspect=window_inspect,
            metadata={
                "role_title": "macOS Device Operator (HDMI capture + USB HID)",
                "device_noun": "Mac",
            },
        )


def build_macos_extension(
    control, *, sink=None, capture=None, locator=None, window_inspect=None
) -> MacosPlatformExtension:
    return MacosPlatformExtension.build(
        control, sink=sink, capture=capture, locator=locator, window_inspect=window_inspect
    )
