"""L1 composition injects observation independently of action dispatch."""

from __future__ import annotations

from types import SimpleNamespace

from artemis.interfaces.action_bootstrap import attach_action_service
from artemis.perception.observation import (
    ControllerObservationPort,
    SessionObservationPort,
)


class _Session:
    def __init__(self):
        self.owners = []

    def register_cleanup_owner(self, name, closer):
        self.owners.append((name, closer))


class _Action:
    async def close(self):
        return None


def test_session_composition_injects_observation_without_a_controller():
    session = _Session()
    ctx = SimpleNamespace(device_session=session, action_service=_Action())

    attach_action_service(ctx)

    assert getattr(ctx, "controller", None) is None
    assert isinstance(ctx.observation_port, SessionObservationPort)
    assert session.owners == [("action_service", ctx.action_service.close)]


def test_controller_construction_creating_a_session_selects_the_session_port(monkeypatch):
    """get_driver() may create the Session inside the Controller constructor."""

    from artemis.controllers import unified_controller as controller_module

    class CreatingController:
        def __init__(self, ctx):
            ctx.device_session = _Session()

    monkeypatch.setattr(controller_module, "UnifiedMobileController", CreatingController)
    ctx = SimpleNamespace(device_session=None, action_service=_Action())

    attach_action_service(ctx)

    assert isinstance(ctx.controller, CreatingController)
    assert isinstance(ctx.device_session, _Session)
    assert isinstance(ctx.observation_port, SessionObservationPort)
    assert ctx.device_session.owners == [("action_service", ctx.action_service.close)]


def test_controller_without_a_session_keeps_the_compatibility_port(monkeypatch):
    """The legacy path remains available when construction creates no Session."""

    from artemis.controllers import unified_controller as controller_module

    class PlainController:
        def __init__(self, ctx):
            pass

    monkeypatch.setattr(controller_module, "UnifiedMobileController", PlainController)
    ctx = SimpleNamespace(device_session=None, action_service=_Action())

    attach_action_service(ctx)

    assert isinstance(ctx.controller, PlainController)
    assert ctx.device_session is None
    assert isinstance(ctx.observation_port, ControllerObservationPort)
