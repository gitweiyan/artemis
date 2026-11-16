"""Minimal macOS UVC + ESP32 HID smoke using the existing iOS composition.

This intentionally does not add a macOS Profile or a second DeviceSession. It
composes the same ``build_ios_uvc_session`` path used by the iOS rig, with two
explicit differences:

* the UVC frame is not cropped to the iPhone letterbox;
* the pointer session does not press the iOS Home shortcut (Cmd+H).

The target must be a visible, disposable UI (e.g. a blank TextEdit document).
Exit code 0 means the firmware/HID/observation commands completed; the printed
``changed`` field and the saved frames are the UI-effect evidence, not just OK.
"""

from __future__ import annotations

import argparse
import asyncio
import os
from pathlib import Path
import time

from artemis.adapters.esp32_control import Esp32BridgeControl
from artemis.adapters.uvc import UvcCapture
from artemis.devices.ios_uvc import build_ios_uvc_session
from artemis.perception.pointer_detection import changed


async def _run(args: argparse.Namespace) -> int:
    port = args.esp32_port or os.environ.get("ARTEMIS_ESP32_PORT")
    if not port:
        raise SystemExit("set --esp32-port or ARTEMIS_ESP32_PORT")
    device = args.uvc_device or os.environ.get("ARTEMIS_UVC_DEVICE", "USB Video")
    frame_size = (args.width, args.height)
    screen_size = (args.screen_width or args.width, args.screen_height or args.height)

    # The absolute pointer path does not need the iOS ring locator or the
    # LocateAnything service. Keep the existing builder's optional pieces off.
    os.environ.setdefault("ARTEMIS_IOS_LOCATE_URL", "off")

    capture = UvcCapture(
        device,
        size=frame_size,
        framerate=30,
        crop=None,
        timeout_s=args.capture_timeout,
    )
    control = Esp32BridgeControl(port, ack_timeout_s=args.ack_timeout)
    session = build_ios_uvc_session(
        capture,
        control,
        frame_size=frame_size,
        screen_size=screen_size,
        pointer_gain=(1.0, 1.0),
        home_screen=False,
    )

    try:
        state = control.preflight()
        print(f"firmware: {state}")

        before = await session.snapshot()
        print(f"frame: {before.width}x{before.height} health={before.health}")

        sink = session.control_for(absolute=False)
        tap = await sink.tap_abs(args.x, args.y)
        print(f"tap: ok={tap.ok} incident={tap.incident} detail={tap.detail}")

        if args.text:
            text = await sink.input_text(args.text)
            print(f"text: ok={text.ok} incident={text.incident} detail={text.detail}")

        # Let the target repaint before comparing. This is evidence, not a
        # substitute for a real Checker task.
        await asyncio.sleep(args.settle)
        after = await session.snapshot()
        effect = changed(before.image, after.image)
        print(f"ui_changed: {effect}")

        if args.save_frames:
            Path("/tmp/macos-uvc-hid-before.png").write_bytes(before.image)
            Path("/tmp/macos-uvc-hid-after.png").write_bytes(after.image)
            print("saved: /tmp/macos-uvc-hid-before.png /tmp/macos-uvc-hid-after.png")
        return 0 if tap.ok and effect else 1
    finally:
        report = await session.close()
        print(
            "cleanup: "
            f"complete={report.cleanup_complete} "
            f"state={report.cleanup_state.value} "
            f"retained={list(report.retained)}"
        )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--esp32-port", help="ESP32 UART port; default ARTEMIS_ESP32_PORT")
    parser.add_argument("--uvc-device", default=os.environ.get("ARTEMIS_UVC_DEVICE", "USB Video"))
    parser.add_argument("--x", type=int, default=325, help="target x in capture/screen pixels")
    parser.add_argument("--y", type=int, default=315, help="target y in capture/screen pixels")
    parser.add_argument("--text", default="hello", help="text to type after tapping; empty to skip")
    parser.add_argument("--width", type=int, default=1920)
    parser.add_argument("--height", type=int, default=1080)
    parser.add_argument("--screen-width", type=int, default=None)
    parser.add_argument("--screen-height", type=int, default=None)
    parser.add_argument("--capture-timeout", type=float, default=15.0)
    parser.add_argument("--ack-timeout", type=float, default=3.0)
    parser.add_argument("--settle", type=float, default=0.8)
    parser.add_argument("--save-frames", action="store_true")
    args = parser.parse_args()
    started = time.monotonic()
    rc = asyncio.run(_run(args))
    print(f"elapsed_s: {time.monotonic() - started:.2f}")
    raise SystemExit(rc)


if __name__ == "__main__":
    main()
