"""A UVC-observed, HID-actuated target with no platform semantics of its own.

The iOS rig and the macOS rig differ in *policy* (pointer form, home chord, extension),
not in shape: one capture card feeds frames, one ESP32 board moves a pointer and types.
This driver is the shape. Platform behaviour arrives through the session's
``platform_extension`` (ADR-016 §4.4), so ``launch_app`` works where an extension exists
and honestly reports "unsupported" where it does not.

Everything a *rig* can do lives here, not in a platform driver: the eye-to-hand pointer
precheck, the filtered frame a caller may act on, the reflex control entry point, the
BACK-is-a-gesture route and the connect ritual. A platform subclass adds only what is
truly platform-specific (iOS adds the Spotlight app launcher).
"""

from __future__ import annotations

import asyncio
import base64
import time
from dataclasses import dataclass

from artemis.control.base import ActionResult
from artemis.core.platform_extension import extension_from_session
from artemis.devices.capabilities import CapabilitySet
from artemis.devices.session import DeviceSessionError
from artemis.drivers.base import BaseDeviceDriver, ScreenData
from artemis.perception.incidents import (
    UVC_NO_SIGNAL,
    UnhealthyFrame,
    incident_for_error,
    incident_for_health,
)
from artemis.perception.pointer_detection import CompositePointerDetector
from artemis.safety.pointer import check_in_box
from third_party.mobile_use.utils.logger import get_logger

logger = get_logger(__name__)

__all__ = ["PointerValidation", "UvcHidDriver"]


@dataclass(frozen=True)
class PointerValidation:
    """A read-only answer to "is the pointer on this target right now?"."""

    ok: bool
    incident: str | None
    error_px: float | None
    pointer: tuple[float, float] | None


def _health_from_message(message: str) -> str | None:
    marker = "frame health="
    index = message.find(marker)
    if index < 0:
        return None
    tail = message[index + len(marker) :].lstrip("=\"'")
    return tail.split("'")[0].split('"')[0].split(";")[0].strip() or None


def _session_detector(session):
    """The pointer detector the session already uses, if any.

    One rig has one pointer detector: a second instance in the driver would be a
    silently different configuration (and a second place to fix when the pointer's
    appearance changes).
    """

    for sink in getattr(session, "control", []) or []:
        detector = getattr(getattr(sink, "controller", None), "detector", None)
        if detector is not None:
            return detector
    return None


def _pointer_ritual_owed(pointer) -> bool:
    """Whether connecting owes the pointer's own ritual (preflight → chord → anchor).

    A target family that asks for neither a Home chord nor a top-left anchor (a
    windowed desktop: ``DESKTOP_POLICY``) must not pay one; a session that declares
    no policy at all keeps the historical behaviour and runs it.
    """

    home = getattr(pointer, "home_screen", None)
    anchor = getattr(pointer, "anchor_on_connect", None)
    if home is None and anchor is None:
        return True
    return bool(home or anchor)


class UvcHidDriver(BaseDeviceDriver):
    """Perception through UVC, control through relative/absolute HID reports.

    ``capabilities`` is the class-level contract used *before* a session exists. An
    instance reports what this rig actually offers (the aggregate of its sources and
    sinks), so ``requires_pointer_precheck`` follows the firmware: a board with the
    absolute collection does not owe a pre-click pointer check.
    """

    capabilities = CapabilitySet(
        supports_relative_pointer=True,
        requires_pointer_precheck=True,
        supports_text_input=True,
        supports_app_launch=False,
    )

    def __init__(
        self,
        session,
        *,
        device_id: str = "uvc-hid",
        platform: str = "uvc-hid",
        detector=None,
    ):
        self.session = session
        self._device_id = device_id
        self._platform = str(platform)
        # The session's own detector is the rig's detector: one instance, not a second
        # silently different configuration (a bare session still needs something to aim).
        self.detector = detector or _session_detector(session) or CompositePointerDetector()
        session_capabilities = getattr(session, "capabilities", None)
        if session_capabilities is not None:
            declared = type(self).capabilities
            self.capabilities = session_capabilities.__class__(
                **{
                    **{
                        name: getattr(session_capabilities, name)
                        for name in session_capabilities.__dataclass_fields__
                    },
                    "supports_app_launch": declared.supports_app_launch,
                    "supports_ui_tree": declared.supports_ui_tree,
                }
            )
        geometry = getattr(session, "geometry", None)
        self._screen_size = geometry.screen_size if geometry is not None else (1920, 1080)

    # -- identity ---------------------------------------------------------------

    @property
    def device_id(self) -> str:
        return self._device_id

    @property
    def screen_size(self) -> tuple[int, int]:
        return self._screen_size

    # -- lifecycle --------------------------------------------------------------

    async def connect(self) -> None:
        opener = getattr(self.session, "open", None)
        if callable(opener):
            opener()
        pointer = getattr(self.session, "pointer", None)
        if pointer is not None and _pointer_ritual_owed(pointer):
            ritual = getattr(pointer, "connect", None)
            if callable(ritual):
                # One place for the whole ritual: preflight -> Home chord -> pointer
                # home. It belongs here, before anyone observes a frame, because the
                # chord replaces the screen: a caller that already chose a target on the
                # previous screen would tap blind (2026-11-05: the first click of a run
                # dismissed Settings mid-tap; ``reflex/mouse.py::_connect_pointer`` is
                # the backstop).
                await asyncio.to_thread(ritual)
            else:
                pointer.connected = True
                home = getattr(pointer, "home", None)
                if callable(home):
                    home()
        prober = getattr(self.session, "probe_capabilities", None)
        if callable(prober):
            try:
                await prober()
            except (OSError, RuntimeError, ValueError, AttributeError) as exc:
                logger.warning(f"Capability probes failed after connect: {exc}")

    async def _prepare_pointer(self) -> None:
        """Run the pointer session's connect ritual before the first observed frame.

        Best-effort: a dead HID link must not hide the screen, so a failed prep is logged
        and the frame is still returned. The tap path has its own ``screen_changed``
        refusal for the case where a connect still happens inside a click.
        """

        pointer = getattr(self.session, "pointer", None)
        if pointer is None or getattr(pointer, "connected", True):
            return
        if not _pointer_ritual_owed(pointer):
            return
        ritual = getattr(pointer, "connect", None)
        if not callable(ritual):
            return
        try:
            await asyncio.to_thread(ritual)
        # The serial/HID stack raises these; an unexpected exception is a bug and should
        # surface instead of being swallowed by a best-effort prep.
        except (AttributeError, RuntimeError, OSError, ValueError) as exc:
            logger.warning(
                f"Pointer preflight failed before the first frame ({exc});"
                " continuing so the screen is still observable"
            )

    async def disconnect(self) -> None:
        closer = getattr(self.session, "close", None)
        if callable(closer):
            await closer()
            return
        pointer = getattr(self.session, "pointer", None)
        if pointer is not None:
            pointer.connected = False

    # -- observation ------------------------------------------------------------

    async def snapshot_frame(self):
        """The one frame this driver may act on, or a named failure.

        A ``DeviceSession`` tries its sources and raises ``DeviceSessionError`` when none
        is healthy; a bare session-like object (tests, a future single-source rig) is
        gated here instead. Either way a black frame never becomes an "observation",
        and a capture crash is an incident rather than a lost run.
        """

        await self._prepare_pointer()
        snapshot = getattr(self.session, "snapshot", None)
        if callable(snapshot):
            try:
                return await snapshot()
            except DeviceSessionError as exc:
                # "health=<value>" means a frame arrived but is unusable; anything else
                # is a capture failure whose message decides timeout vs no signal.
                health = _health_from_message(str(exc))
                incident = incident_for_health(health) if health else incident_for_error(exc)
                raise UnhealthyFrame(incident, str(exc)) from exc
            except UnhealthyFrame:
                raise
            except Exception as exc:  # noqa: BLE001 - a capture failure is data
                raise UnhealthyFrame(incident_for_error(exc), str(exc)) from exc
        try:
            frame = await self.session.perception[0].snapshot()
        except Exception as exc:  # noqa: BLE001 - a capture failure is data
            raise UnhealthyFrame(incident_for_error(exc), str(exc)) from exc
        incident = incident_for_health(getattr(frame, "health", "ok"))
        if incident:
            raise UnhealthyFrame(incident, f"frame health={getattr(frame, 'health', None)!r}")
        return frame

    async def get_screen_data(self, skip_settling: bool = False) -> ScreenData:
        frame = await self.snapshot_frame()
        width, height = self._screen_size
        return ScreenData(
            screenshot_bytes=frame.image,
            screenshot_base64=base64.b64encode(frame.image).decode("ascii"),
            ui_elements=[],
            width=width,
            height=height,
            timestamp=getattr(frame, "captured_at", time.time()),
            platform=self._platform,
        )

    # -- actuation --------------------------------------------------------------

    def _relative_sink(self):
        finder = getattr(self.session, "control_for", None)
        if finder is not None:
            return finder(absolute=False)
        for sink in self.session.control:
            if sink.capabilities.supports_relative_pointer:
                return sink
        raise RuntimeError("no relative HID control sink")

    def pointer_control(self):
        """A reflex ``Control`` for this rig: absolute gestures, relative pointer.

        Skills emit device-pixel taps and swipes; this adapter turns them into the same
        verified pointer path the agent uses, so a skill can run on a target without a
        digitizer.
        """

        from artemis.adapters.pointer_control import PointerControl

        sink = self._relative_sink()
        return PointerControl(sink.controller, session=sink.session, geometry=self.session.geometry)

    async def validate_pointer(self, target, *, tolerance_px: float = 8.0) -> PointerValidation:
        """Read-only precheck: is the pointer on this target *right now*?

        The rule itself lives in ``artemis.safety.pointer`` so the smoke, the driver and
        the controller cannot drift apart on what "on target" means.
        """

        frame = await self.snapshot_frame()
        return self._pointer_verdict(frame, target, tolerance_px=tolerance_px)

    def _pointer_verdict(self, frame, target, *, tolerance_px: float) -> PointerValidation:
        left, top, right, bottom = target.box
        center_norm = ((left + right) / 2, (top + bottom) / 2)
        pointer = self.detector.detect(frame.image, near=center_norm)
        if pointer is None:
            return PointerValidation(False, "pointer_missing", None, None)
        px, py = pointer.x * frame.width, pointer.y * frame.height
        box = (
            left * frame.width,
            top * frame.height,
            right * frame.width,
            bottom * frame.height,
        )
        verdict = check_in_box(box, px, py, tolerance_px=tolerance_px)
        return PointerValidation(verdict.ok, verdict.incident, verdict.error_px, (px, py))

    async def validate_pointer_by_diff(
        self, target, *, tolerance_px: float = 8.0
    ) -> PointerValidation:
        """Locate a pointer the colour detector cannot see (a grey ring, a system arrow).

        The controller's tracker nudges the pointer and diffs two frames, so this works
        without any appearance model. It moves the pointer as part of the measurement;
        the smoke uses it only after the read-only precheck reported ``pointer_missing``.
        """

        sink = self._relative_sink()
        controller = getattr(sink, "controller", None)
        tracker = getattr(controller, "tracker", None)
        if controller is None or tracker is None:
            return PointerValidation(False, "pointer_missing", None, None)
        frame = await self.snapshot_frame()
        try:
            later, pointer = await asyncio.to_thread(controller._observe_by_diff, frame)
        except (OSError, RuntimeError, ValueError, AttributeError):
            return PointerValidation(False, "pointer_missing", None, None)
        if pointer is None:
            return PointerValidation(False, "pointer_missing", None, None)
        width = int(getattr(later, "width", frame.width) or frame.width)
        height = int(getattr(later, "height", frame.height) or frame.height)
        px, py = pointer.x * width, pointer.y * height
        left, top, right, bottom = target.box
        verdict = check_in_box(
            (left * width, top * height, right * width, bottom * height),
            px,
            py,
            tolerance_px=tolerance_px,
        )
        return PointerValidation(verdict.ok, verdict.incident, verdict.error_px, (px, py))

    async def tap_with_result(self, x, y) -> ActionResult:
        try:
            return await self._relative_sink().tap_abs(int(x), int(y))
        except UnhealthyFrame as exc:
            return ActionResult(
                False,
                "tap_abs",
                exc.incident,
                str(exc),
                {"target_x": float(x), "target_y": float(y)},
            )
        except DeviceSessionError as exc:
            return ActionResult(
                False,
                "tap_abs",
                UVC_NO_SIGNAL,
                str(exc),
                {"target_x": float(x), "target_y": float(y)},
            )
        except (OSError, RuntimeError, ValueError, AttributeError, TimeoutError) as exc:
            # The sink returns ActionResult for device refusals; these are the transport
            # and session errors it can still raise.
            return ActionResult(
                False,
                "tap_abs",
                incident_for_error(exc),
                str(exc),
                {"target_x": float(x), "target_y": float(y)},
            )

    async def tap(self, x, y, duration_ms=100, times=1, delay_ms=100) -> bool:
        return (await self.tap_with_result(x, y)).ok

    async def long_press(self, x, y, duration_ms=1000) -> bool:
        # An absolute click has no hold phase on this rig: the press and release are one
        # pair of reports, so a "long press" is the same click. Saying so beats inventing
        # a hold the firmware cannot express.
        return await self.tap(x, y, duration_ms=duration_ms)

    async def swipe(self, start_x, start_y, end_x, end_y, duration_ms=800) -> bool:
        """Scroll the content: a wheel on a desktop, a drag on a touch target (ADR-018).

        A desktop has no "drag to scroll": a held button over page text selects it
        (measured 2026-11-18 on macOS). The policy says which gesture this family
        uses; the action layer keeps speaking ``swipe`` either way.
        """

        scroll = self._scroll_model()
        if scroll is not None and scroll.kind == "wheel":
            return await self._wheel_scroll(
                (int(start_x), int(start_y)), int(end_y) - int(start_y), duration_ms, scroll
            )
        result = await self._relative_sink().swipe(
            int(start_x), int(start_y), int(end_x), int(end_y), duration_ms
        )
        return result.ok

    def _scroll_model(self):
        """This session's declared scroll gesture, or ``None`` for the legacy drag."""

        state = getattr(self.session, "adapter_state", None) or {}
        return state.get("scroll") if isinstance(state, dict) else None

    async def _place_pointer(self, sink, start_px: tuple[int, int]) -> bool:
        """Move the pointer to the gesture's start point (normalized 0..1000)."""

        move = getattr(sink, "move_abs", None)
        if move is None:
            return False
        width, height = self._screen_size
        nx = int(round(int(start_px[0]) * 1000 / max(1, width)))
        ny = int(round(int(start_px[1]) * 1000 / max(1, height)))
        nx = max(0, min(1000, nx))
        ny = max(0, min(1000, ny))
        result = await move(nx, ny)
        return bool(getattr(result, "ok", False))

    async def _wheel_scroll(self, start_px: tuple[int, int], dy_px: int, duration_ms: int, scroll) -> bool:
        """Place the pointer on the content, then turn the swipe's delta into wheel ticks.

        A HID wheel scrolls the window **under the pointer**, so the gesture's start
        point is a precondition, not decoration (measured 2026-11-18: with the
        pointer over a non-scrolling window the ticks moved nothing). ``natural``
        mirrors macOS "natural scrolling" (a swipe up is a positive delta); ticks are
        paced over the gesture's duration, and a delta shorter than a tick still
        scrolls once instead of silently doing nothing.
        """

        ticks = int(round(abs(dy_px) / max(1, scroll.px_per_tick)))
        if dy_px == 0 or ticks == 0:
            ticks = 1 if dy_px else 0
        if ticks == 0:
            return True
        sign = 1 if scroll.natural else -1
        # A swipe up (dy < 0) scrolls the content up: positive ticks under natural.
        step = sign if dy_px < 0 else -sign
        sink = self._relative_sink()
        wheel = getattr(sink, "wheel", None)
        if wheel is None:
            return False
        placed = await self._place_pointer(sink, start_px)
        if not placed:
            logger.warning("Scroll: could not place the pointer on the target; ticks may land elsewhere")
        chunks = min(ticks, 12)
        per_chunk, remainder = divmod(ticks, chunks)
        pause = max(0.0, duration_ms) / 1000.0 / max(1, chunks)
        for index in range(chunks):
            count = per_chunk + (1 if index < remainder else 0)
            if not count:
                continue
            result = await wheel(step * count)
            if not result.ok:
                return False
            if pause:
                await asyncio.sleep(pause)
        return True

    async def swipe_direction(self, direction, duration_ms=800) -> bool:
        return False

    async def input_text(self, text, clear_existing=True) -> bool:
        result = await self._relative_sink().input_text(text)
        return result.ok

    async def erase_text(self, nb_chars: int | None = None) -> bool:
        result = await self._relative_sink().clear_text()
        return result.ok

    async def press_key(self, key) -> bool:
        # BACK is a *gesture* on a target without a Back key: it must bypass the HID
        # keyboard (which deliberately refuses the name) and reach the sink's own route.
        # Every other key still belongs to the keyboard.
        sink = self._relative_sink()
        if str(key).strip().lower() == "back":
            go_back = getattr(sink, "go_back", None)
            if callable(go_back):
                return (await go_back()).ok
        result = await sink.press_key(key)
        return result.ok

    # -- platform semantics -----------------------------------------------------

    def _extension(self):
        return extension_from_session(self.session)

    async def launch_app(self, package_name) -> bool:
        extension = self._extension()
        lifecycle = getattr(extension, "app_lifecycle", None) if extension else None
        if lifecycle is None:
            logger.info(
                "launch_app is unsupported for this target: no platform extension is"
                " installed (ADR-010)"
            )
            return False
        result = await asyncio.to_thread(lifecycle.launch, str(package_name))
        return bool(getattr(result, "accepted", False))

    async def stop_app(self, package_name) -> bool:
        extension = self._extension()
        lifecycle = getattr(extension, "app_lifecycle", None) if extension else None
        if lifecycle is None:
            return False
        result = await asyncio.to_thread(lifecycle.stop, str(package_name))
        return bool(getattr(result, "accepted", False))

    async def get_current_package(self):
        return None

    async def execute_shell(self, command, timeout_seconds=15.0) -> str:
        # No shell on a target reached only through a capture card and a HID board.
        return ""

    async def start_video_recording(self, output_dir=None) -> None:
        return None

    async def stop_video_recording(self):
        return None
