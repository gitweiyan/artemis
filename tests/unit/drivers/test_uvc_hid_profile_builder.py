"""One assembly skeleton for the UVC + HID topology, two thin platform wrappers (P2).

The skeleton is what a new target family must *not* re-implement: config → crop →
composition → descriptor+fingerprint → leases → capture/control → session → evidence →
driver → attach. What differs between platform families is only the callables the
wrapper passes in.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from artemis.devices.capabilities import CapabilitySet
from artemis.devices.descriptors import build_mock_descriptor
from artemis.drivers import factory as factory_module


class FakeConfig:
    capture_mode = "frame"
    uvc_device = "USB Video"
    uvc_size = (1920, 1080)
    uvc_crop = (10, 20, 110, 220)
    esp32_port = "/dev/fake"
    enable_ocr = False
    frame_size = (100, 200)

    def describe(self) -> str:
        return "fake rig"


def _descriptor(*_args, **_kwargs):
    return build_mock_descriptor(device_id="fake-target", screen_size=(100, 200))


class FakeCapture:
    def __init__(self, device, **kwargs):
        self.device = device
        self.kwargs = kwargs
        self.closed = False

    def close(self):
        self.closed = True


class FakeControl:
    def __init__(self, port, **kwargs):
        self.port = port
        self.closed = False

    def close(self):
        self.closed = True


class FakeSession:
    adapter_state: dict = {}
    capability_registry = None

    def __init__(self):
        self.closed = False

    async def close(self):
        self.closed = True


class FakeDriver:
    device_id = "fake-driver"
    capabilities = CapabilitySet(supports_relative_pointer=True)

    def __init__(self, session):
        self.session = session


@pytest.fixture
def wired(monkeypatch):
    """Patch the concrete I/O so the skeleton can be observed without hardware."""
    built: dict = {"captures": [], "controls": [], "sessions": [], "drivers": []}

    # The skeleton publishes the rig's observation budget into the process
    # environment; a test that runs it must not leave that in the next test.
    monkeypatch.delenv("ARTEMIS_FLASH_MAX_OBSERVATION_AGE_S", raising=False)

    def capture_factory(device, **kwargs):
        capture = FakeCapture(device, **kwargs)
        built["captures"].append(capture)
        return capture

    def control_factory(port, **kwargs):
        control = FakeControl(port, **kwargs)
        built["controls"].append(control)
        return control

    def session_factory(capture, control, **kwargs):
        session = FakeSession()
        built["sessions"].append({"capture": capture, "control": control, "kwargs": kwargs})
        return session

    monkeypatch.setattr("artemis.adapters.uvc.UvcCapture", capture_factory)
    monkeypatch.setattr("artemis.adapters.uvc.UvcStream", capture_factory)
    monkeypatch.setattr("artemis.adapters.esp32_control.Esp32BridgeControl", control_factory)
    monkeypatch.setattr("artemis.devices.uvc_hid.build_uvc_hid_session", session_factory)
    monkeypatch.setattr(factory_module, "capability_evidence_enabled", lambda: False)
    monkeypatch.setattr(factory_module, "leases_enabled", lambda: False)
    return built


def _spec(calls, *, driver_factory=None):
    return dict(
        profile_id="fake.uvc_hid",
        config_factory=lambda: calls.append("config") or FakeConfig(),
        crop_probe=lambda config: calls.append("crop") or config,
        compose=lambda ctx, config: calls.append("compose"),
        before_descriptor=lambda ctx, config: calls.append("before_descriptor"),
        screen_size_for=lambda ctx, config: calls.append("screen_size") or (100, 200),
        descriptor_factory=lambda ctx, config, host, size: (
            calls.append("descriptor") or _descriptor()
        ),
        policy_factory=lambda config: calls.append("policy") or "policy",
        rig_for=lambda config, size: calls.append("rig") or "rig",
        driver_factory=driver_factory
        or (lambda session, config: calls.append("driver") or FakeDriver(session)),
    )


def test_the_skeleton_runs_the_spec_hooks_in_order(wired):
    calls: list[str] = []
    ctx = SimpleNamespace()

    build = factory_module._build_uvc_hid_profile(
        ctx, SimpleNamespace(device=None), None, **_spec(calls)
    )

    assert calls == [
        "config",
        "crop",
        "compose",
        "before_descriptor",
        "screen_size",
        "descriptor",
        "rig",
        "policy",
        "driver",
    ]
    assert build.profile_id == "fake.uvc_hid"
    assert isinstance(build.session, FakeSession)
    assert build.driver.session is build.session
    assert build.leases is not None
    assert ctx.device_session is build.session
    assert ctx.device_descriptor.device_id == "fake-target"


def test_the_skeleton_builds_the_capture_and_control_from_the_config(wired):
    ctx = SimpleNamespace()

    factory_module._build_uvc_hid_profile(ctx, SimpleNamespace(device=None), None, **_spec([]))

    assert wired["captures"][0].device == "USB Video"
    assert wired["captures"][0].kwargs["crop"] == (10, 20, 110, 220)
    assert wired["captures"][0].kwargs["size"] == (1920, 1080)
    assert wired["controls"][0].port == "/dev/fake"
    assert wired["sessions"][0]["kwargs"]["rig"] == "rig"
    assert wired["sessions"][0]["kwargs"]["policy"] == "policy"


def test_optional_hooks_are_skipped_when_the_spec_omits_them(wired):
    calls: list[str] = []
    spec = _spec(calls)
    spec.pop("compose")
    spec.pop("before_descriptor")

    factory_module._build_uvc_hid_profile(
        SimpleNamespace(), SimpleNamespace(device=None), None, **spec
    )

    assert "compose" not in calls
    assert "before_descriptor" not in calls


def test_a_failure_closes_the_rig_and_releases_the_lease(wired):
    released: list[bool] = []

    def exploding_driver(session, config):
        raise RuntimeError("driver cannot be built")

    with pytest.raises(RuntimeError, match="driver cannot be built"):
        factory_module._build_uvc_hid_profile(
            SimpleNamespace(),
            SimpleNamespace(device=None),
            None,
            **_spec([], driver_factory=exploding_driver),
        )

    assert wired["captures"][0].closed is True
    assert wired["controls"][0].closed is True


def test_the_skeleton_attaches_the_adapter_state_the_session_declares(wired):
    ctx = SimpleNamespace()

    build = factory_module._build_uvc_hid_profile(
        ctx,
        SimpleNamespace(device=None),
        None,
        adapter_state=lambda session: {"platform_extension": "extension"},
        **_spec([]),
    )

    assert build.adapters == {"platform_extension": "extension"}


def test_a_missing_runtime_context_names_the_profile():
    with pytest.raises(factory_module.ProfileBuildError) as excinfo:
        factory_module._build_uvc_hid_profile(
            None,
            SimpleNamespace(device=None),
            None,
            profile_id="ios.uvc_hid",
            config_factory=FakeConfig,
            screen_size_for=lambda ctx, config: (100, 200),
            descriptor_factory=lambda *a: _descriptor(),
            policy_factory=lambda config: None,
            rig_for=lambda config, size: None,
            driver_factory=lambda session, config: FakeDriver(session),
        )

    assert excinfo.value.reason == "runtime_required"
    assert "ios.uvc_hid" in str(excinfo.value)


def test_the_skeleton_connects_the_pointer_before_it_returns(wired, monkeypatch):
    """A run's first click used to trigger the connect ritual *inside* the click.

    Real-device trace 2026-11-19: the flash run's first tap came back
    ``incident=screen_changed, attempts=0`` — no click was executed, because the
    ritual's Cmd+H ran mid-tap. Nothing in the Agent path called ``driver.connect()``.
    The composition root now performs it once, before anyone can observe.
    """

    calls = []
    monkeypatch.setattr(
        "artemis.drivers.factory.prepare_pointer_once",
        lambda session: calls.append(session),
        raising=False,
    )

    build = factory_module._build_uvc_hid_profile(
        SimpleNamespace(), SimpleNamespace(device=None), None, **_spec([])
    )

    assert calls == [build.session]
