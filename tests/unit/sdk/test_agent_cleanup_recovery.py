"""Host Agent owns a bounded Session cleanup recovery pass."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from artemis.runtime.session_cleanup import (
    PendingCleanupError,
    SessionCleanupRegistry,
)
from third_party.mobile_use.sdk.agent import AgentBase


@pytest.mark.asyncio
async def test_host_agent_runs_pending_cleanup_recovery():
    registry = SimpleNamespace(retry_pending=AsyncMock(return_value=[]))
    agent = object.__new__(AgentBase)
    agent._cleanup_registry = registry

    await agent._recover_pending_sessions()

    registry.retry_pending.assert_awaited_once_with(max_attempts=1, timeout_s=5.0)


@pytest.mark.asyncio
async def test_host_agent_recovers_a_real_session_after_a_cleanup_failure():
    from artemis.core.capabilities import CapabilitySet
    from artemis.devices.geometry import ScreenGeometry
    from artemis.devices.session import DeviceSession
    from artemis.runtime.session_cleanup import (
        PendingCleanupError,
        SessionCleanupRegistry,
    )

    class Sink:
        capabilities = CapabilitySet(supports_absolute_tap=True)

        def __init__(self):
            self.fail = True

        def close(self):
            if self.fail:
                raise ValueError("adapter still open")

    sink = Sink()
    session = DeviceSession([], [sink], ScreenGeometry((10, 20), (10, 20)))
    report = await session.close()
    assert report.cleanup_complete is False
    registry = SessionCleanupRegistry()
    registry.register(session)

    sink.fail = False
    agent = object.__new__(AgentBase)
    agent._cleanup_registry = registry
    await agent._recover_pending_sessions()

    assert session.cleanup_state.value == "complete"
    assert registry.pending() == []


@pytest.mark.asyncio
async def test_agent_clean_to_init_keeps_the_registry_and_refuses_stale_resources(
    tmp_path, monkeypatch
):
    """The critical lifecycle: clean() must not drop a Session that still owns a lease."""

    from artemis.context import ArtemisContext, DeviceContext, DevicePlatform
    from artemis.core.capabilities import CapabilitySet
    from artemis.devices.geometry import ScreenGeometry
    from artemis.devices.session import DeviceSession
    from artemis.runtime import lease_primitives
    from artemis.runtime.resource_lease import LeaseSet, ResourceBusyError
    from artemis.sdk.agent import Agent

    class Sink:
        capabilities = CapabilitySet(supports_absolute_tap=True)

        def close(self):
            return None

    leases = LeaseSet(host_id="host", session_id="old-session", lease_dir=tmp_path)
    leases.acquire(["uvc:host:one/capture"])
    session = DeviceSession(
        [],
        [Sink()],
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

    assert registry.pending()
    runtime_id = session.runtime_id

    agent = object.__new__(Agent)
    agent._initialized = True
    agent._ui_adb_client = None
    agent._cleanup_registry = registry
    agent._config = SimpleNamespace(
        device_platform=DevicePlatform.IOS,
        device_id="ios-contract",
    )
    agent._session_id = None
    agent._adb_client = None

    first_summary = await agent.clean()
    assert first_summary.manual_required
    assert first_summary.is_clean is False
    assert first_summary.as_dict()["pending"] == [runtime_id]
    assert agent._initialized is False
    assert registry.pending()
    assert registry.get_report(runtime_id).cleanup_state.value == "manual_required"
    assert agent.cleanup_registry is registry

    # Re-init must not replace the registry or silently start a new lifecycle.
    with pytest.raises(PendingCleanupError) as refused:
        await agent.init()
    assert refused.value.summary.pending
    assert agent._cleanup_registry is registry
    assert registry.pending()

    blocked = LeaseSet(host_id="host", session_id="blocked-session", lease_dir=tmp_path)
    with pytest.raises(ResourceBusyError):
        blocked.acquire(["uvc:host:one/capture"], blocking=False)

    # The operator fixes the physical cause and explicitly recovers the old Session.
    monkeypatch.setattr(lease_primitives, "safe_unlink", original)
    recovered = await agent.manual_recover_cleanup(runtime_id)
    assert recovered.cleanup_complete is True
    assert not registry.pending()

    contender = LeaseSet(host_id="host", session_id="new-session", lease_dir=tmp_path)
    contender.acquire(["uvc:host:one/capture"], blocking=False)
    contender.release()

    # Only now can init() enter a new run lifecycle, and the registry is unchanged.
    async def _prewarm(_api_key=None):
        return None

    async def _device_context(*args, **kwargs):
        return SimpleNamespace(to_str=lambda: "ios-contract")

    agent._prewarm_llm_connections = _prewarm
    agent._get_device_context = _device_context
    assert await agent.init() is True
    await asyncio.sleep(0)
    assert agent._initialized is True
    assert agent._cleanup_registry is registry
    assert agent.cleanup_registry.summary().is_clean


@pytest.mark.asyncio
async def test_agent_clean_cancellation_does_not_drop_its_registry():
    """Cancelling Host shutdown leaves the owner on the Agent for a later retry."""

    class Registry:
        def __init__(self):
            self.calls = 0

        async def retry_pending(self, **_kwargs):
            self.calls += 1
            raise asyncio.CancelledError()

    from artemis.sdk.agent import Agent

    registry = Registry()
    agent = object.__new__(Agent)
    agent._initialized = True
    agent._ui_adb_client = None
    agent._cleanup_registry = registry

    with pytest.raises(asyncio.CancelledError):
        await agent.clean()

    assert registry.calls == 1
    assert agent._cleanup_registry is registry
    assert agent._initialized is True
    assert agent.cleanup_registry is registry


@pytest.mark.asyncio
async def test_new_task_is_refused_while_previous_cleanup_is_pending():
    report = SimpleNamespace(
        cleanup_complete=False,
        cleanup_state=SimpleNamespace(value="manual_required"),
        session_id="previous-task-session",
        retained=("uvc:host:one/capture",),
    )
    registry = SimpleNamespace(retry_pending=AsyncMock(return_value=[report]))
    agent = object.__new__(AgentBase)
    agent._initialized = True
    agent._cleanup_registry = registry

    with pytest.raises(PendingCleanupError):
        await agent._run_task(SimpleNamespace())
