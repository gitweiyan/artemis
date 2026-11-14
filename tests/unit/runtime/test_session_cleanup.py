"""Session cleanup registry retains incomplete sessions until retry."""

from __future__ import annotations

import pytest

from artemis.runtime.session_cleanup import SessionCleanupRegistry


class _Session:
    session_id = "session-1"

    def __init__(self):
        self.retries = 0
        self.cleanup_complete = False

    async def retry_cleanup(self):
        self.retries += 1
        self.cleanup_complete = True
        return type(
            "Report",
            (),
            {"cleanup_complete": True},
        )()


@pytest.mark.asyncio
async def test_registry_retains_and_retries_a_session():
    session = _Session()
    registry = SessionCleanupRegistry()
    registry.register(session)

    report = await registry.retry("session-1")

    assert report.cleanup_complete is True
    assert session.retries == 1
    assert registry.get_report("session-1") is report


@pytest.mark.asyncio
async def test_retry_pending_completes_and_removes_a_recovered_session():
    class Report:
        cleanup_complete = True
        cleanup_state = type("State", (), {"value": "complete"})()
        session_id = "runtime-1"
        retained = ()

    class Session:
        runtime_id = "runtime-1"
        last_close_report = type(
            "Report",
            (),
            {
                "cleanup_complete": False,
                "cleanup_state": type("State", (), {"value": "retryable"})(),
            },
        )()

        async def retry_cleanup(self):
            return Report()

    registry = SessionCleanupRegistry()
    registry.register(Session())

    reports = await registry.retry_pending(max_attempts=1)

    assert len(reports) == 1
    assert reports[0].cleanup_complete is True
    assert registry.pending() == []


@pytest.mark.asyncio
async def test_retry_pending_marks_an_unrecoverable_session_manual_required():
    class Report:
        cleanup_complete = False
        cleanup_state = type("State", (), {"value": "retryable"})()
        session_id = "runtime-2"
        retained = ("uvc:host:one/capture",)

    class Session:
        runtime_id = "runtime-2"
        last_close_report = Report()

        async def retry_cleanup(self):
            return Report()

        def mark_manual_required(self, reason):
            report = Report()
            report.cleanup_state = type("State", (), {"value": "manual_required"})()
            return report

    registry = SessionCleanupRegistry()
    registry.register(Session())

    reports = await registry.retry_pending(max_attempts=1)

    assert reports[0].cleanup_state.value == "manual_required"


@pytest.mark.asyncio
async def test_real_context_session_and_lease_retry_closure(tmp_path, monkeypatch):
    from artemis.context import ArtemisContext, DeviceContext
    from artemis.core.capabilities import CapabilitySet
    from artemis.devices.geometry import ScreenGeometry
    from artemis.devices.session import DeviceSession
    from artemis.runtime import lease_primitives
    from artemis.runtime.resource_lease import LeaseSet, ResourceBusyError

    class Sink:
        capabilities = CapabilitySet(supports_absolute_tap=True)

        def __init__(self):
            self.closes = 0

        def close(self):
            self.closes += 1

    leases = LeaseSet(host_id="host", session_id="lease-session", lease_dir=tmp_path)
    leases.acquire(["uvc:host:one/capture"])
    sink = Sink()
    session = DeviceSession(
        [],
        [sink],
        ScreenGeometry((10, 20), (10, 20)),
        leases=leases,
    )
    registry = SessionCleanupRegistry()
    context = ArtemisContext(
        device=DeviceContext(device_id="dummy"),
        device_session=session,
        cleanup_registry=registry,
    )
    original = lease_primitives.safe_unlink
    monkeypatch.setattr(lease_primitives, "safe_unlink", lambda _path: False)

    await context.__aexit__(None, None, None)

    assert context.device_session is None
    assert registry.pending()
    first_report = registry.pending()[0]
    assert first_report.cleanup_complete is False
    assert first_report.released_now == ()
    assert first_report.released_total == ()
    assert leases.resource_ids == ("uvc:host:one/capture",)
    assert sink.closes == 1

    contender = LeaseSet(host_id="host", session_id="new-session", lease_dir=tmp_path)
    with pytest.raises(ResourceBusyError):
        contender.acquire(["uvc:host:one/capture"], blocking=False)

    monkeypatch.setattr(lease_primitives, "safe_unlink", original)
    reports = await registry.retry_pending(max_attempts=2)

    assert reports[-1].cleanup_complete is True
    assert reports[-1].released_now == ("uvc:host:one/capture",)
    assert reports[-1].released_total == ("uvc:host:one/capture",)
    assert leases.resource_ids == ()
    assert session.leases is None
    assert sink.closes == 1, "successful adapters must not be closed twice"

    contender.acquire(["uvc:host:one/capture"], blocking=False)
    contender.release()

    await session.close()
    assert sink.closes == 1


@pytest.mark.asyncio
async def test_manual_recover_is_the_explicit_manual_required_path():
    class Report:
        cleanup_complete = True
        cleanup_state = type("State", (), {"value": "complete"})()
        session_id = "runtime-manual"

    class Session:
        runtime_id = "runtime-manual"
        last_close_report = type(
            "State",
            (),
            {
                "cleanup_complete": False,
                "cleanup_state": type("State", (), {"value": "manual_required"})(),
            },
        )()

        async def retry_cleanup(self):
            return Report()

    registry = SessionCleanupRegistry()
    registry.register(Session())

    report = await registry.manual_recover("runtime-manual")

    assert report.cleanup_complete is True
    assert registry.pending() == []


@pytest.mark.asyncio
async def test_cancelled_context_exit_retains_the_session_in_the_registry():
    """A cancelled Host shutdown must register before it releases the active reference."""

    import asyncio
    from types import SimpleNamespace

    from artemis.context import ArtemisContext, DeviceContext

    class Session:
        runtime_id = "runtime-cancelled"
        session_id = "cancelled"
        last_close_report = SimpleNamespace(
            cleanup_complete=False,
            cleanup_state=SimpleNamespace(value="retryable"),
            retained=("uvc:host:one/capture",),
            session_id="runtime-cancelled",
        )

        async def close(self):
            raise asyncio.CancelledError()

    session = Session()
    registry = SessionCleanupRegistry()
    context = ArtemisContext(
        device=DeviceContext(device_id="dummy"),
        device_session=session,
        cleanup_registry=registry,
    )

    with pytest.raises(asyncio.CancelledError):
        await context.__aexit__(None, None, None)

    assert context.device_session is None
    assert registry.pending() == [session.last_close_report]


@pytest.mark.asyncio
async def test_consecutive_tasks_cannot_reuse_a_lease_before_old_cleanup(tmp_path, monkeypatch):
    """Task 2 must see the old owner's lease until Task 1 cleanup is recovered."""

    from artemis.context import ArtemisContext, DeviceContext
    from artemis.core.capabilities import CapabilitySet
    from artemis.devices.geometry import ScreenGeometry
    from artemis.devices.session import DeviceSession
    from artemis.runtime import lease_primitives
    from artemis.runtime.resource_lease import LeaseSet, ResourceBusyError

    class Sink:
        capabilities = CapabilitySet(supports_absolute_tap=True)

        def close(self):
            return None

    task1_leases = LeaseSet(host_id="host", session_id="task-1", lease_dir=tmp_path)
    task1_leases.acquire(["uvc:host:one/capture"])
    task1 = DeviceSession(
        [],
        [Sink()],
        ScreenGeometry((10, 20), (10, 20)),
        leases=task1_leases,
    )
    registry = SessionCleanupRegistry()
    context = ArtemisContext(
        device=DeviceContext(device_id="dummy"),
        device_session=task1,
        cleanup_registry=registry,
    )
    original = lease_primitives.safe_unlink
    monkeypatch.setattr(lease_primitives, "safe_unlink", lambda _path: False)

    await context.__aexit__(None, None, None)

    assert registry.pending()
    task2_leases = LeaseSet(host_id="host", session_id="task-2", lease_dir=tmp_path)
    with pytest.raises(ResourceBusyError):
        task2_leases.acquire(["uvc:host:one/capture"], blocking=False)

    monkeypatch.setattr(lease_primitives, "safe_unlink", original)
    reports = await registry.retry_pending(max_attempts=1)
    assert reports[-1].cleanup_complete is True

    task2_leases.acquire(["uvc:host:one/capture"], blocking=False)
    task2_leases.release()
