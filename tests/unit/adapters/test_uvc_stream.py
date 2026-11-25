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

"""The persistent UVC stream: no duplicated frames, and no leaked ffmpeg (2026-11-24).

Measured on the iOS rig: without ``-fps_mode passthrough`` ffmpeg pads the stream by
repeating the last frame (3778 MJPEG frames, **1 unique**), so a live screen looked
frozen; with it the same card delivered 95 frames / 95 unique in 10 s (~9.4 fps).
Separately, four ad-hoc probes that never called ``close()`` left ffmpeg children
holding "USB Video" at ~460% CPU each, which froze every later capture.
"""

from __future__ import annotations

import gc

from artemis.adapters.uvc import UvcStream


def _command(**kwargs) -> list[str]:
    return UvcStream("/dev/video-test", **kwargs)._command()


def test_the_stream_tells_ffmpeg_not_to_duplicate_frames():
    cmd = _command()

    assert "-fps_mode" in cmd
    assert cmd[cmd.index("-fps_mode") + 1] == "passthrough"


def test_duplication_can_be_restored_for_diagnostics():
    cmd = _command(fps_mode=None)

    assert "-fps_mode" not in cmd


class _FakeProcess:
    """Stands in for ``subprocess.Popen``: records kill/wait/terminate."""

    def __init__(self, cmd):
        self.cmd = cmd
        self.killed = False
        self.waited = False
        self.stdout = None

    def poll(self):
        return None if not self.killed else 0

    def kill(self):
        self.killed = True

    def wait(self, timeout=None):
        self.waited = True
        return 0

    def terminate(self):
        self.killed = True


def test_a_dropped_stream_reaps_its_ffmpeg():
    created: list[_FakeProcess] = []

    def factory(cmd):
        process = _FakeProcess(cmd)
        created.append(process)
        return process

    stream = UvcStream("/dev/video-test", process_factory=factory)
    stream._start()
    assert created and not created[0].killed

    del stream
    gc.collect()

    assert created[0].killed, "a dropped stream must not keep the capture device"
    assert created[0].waited


def test_close_reaps_exactly_once():
    created: list[_FakeProcess] = []

    def factory(cmd):
        process = _FakeProcess(cmd)
        created.append(process)
        return process

    stream = UvcStream("/dev/video-test", process_factory=factory)
    stream._start()
    stream.close()

    assert created[0].killed
    assert stream._process is None
    assert stream._finalizer is None
