"""A UVC-observed, HID-actuated target with no platform semantics of its own.

The iOS rig and the macOS rig differ in *policy* (pointer form, home chord, extension),
not in shape: one capture card feeds frames, one ESP32 board moves a pointer and types.
This driver is the shape. Platform behaviour arrives through the session's
``platform_extension`` (ADR-016 §4.4), so ``launch_app`` works where an extension exists
and honestly reports "unsupported" where it does not.
"""

from __future__ import annotations

import asyncio
import base64
import time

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
from third_party.mobile_use.utils.logger import get_logger

logger = get_logger(__name__)

__all__ = ["UvcHidDriver"]


def _health_from_message(message: str) -> str | None:
    marker = "frame health="
    index = message.find(marker)
    if index < 0:
        return None
    tail = message[index + len(marker) :].lstrip("=\"'")
    return tail.split("'")[0].split('"')[0].split(";")[0].strip() or None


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
        self.detector = detector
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
        prober = getattr(self.session, "probe_capabilities", None)
        if callable(prober):
            try:
                await prober()
            except (OSError, RuntimeError, ValueError, AttributeError) as exc:
                logger.warning(f"Capability probes failed after connect: {exc}")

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
        """The one frame this driver may act on, or a named failure."""

        snapshot = getattr(self.session, "snapshot", None)
        if callable(snapshot):
            try:
                return await snapshot()
            except DeviceSessionError as exc:
                health = _health_from_message(str(exc))
                incident = incident_for_health(health) if health else incident_for_error(exc)
                raise UnhealthyFrame(incident, str(exc)) from exc
            except UnhealthyFrame:
                raise
            # DeviceSession already classifies source failures (DeviceFault, capture
            # health, processing errors); anything else escaping it is a bug we want to
            # see, not an incident we invent.
        frame = await self.session.perception[0].snapshot()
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
        result = await self._relative_sink().press_key(key)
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
