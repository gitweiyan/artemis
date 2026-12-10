"""Every Port must name a real implementation and a test that exercises it (ADR-017 / G2).

A Port with no binding test is how the Validator kept calling ``session.call`` on an
object that no longer had it: the Protocol existed, the fake implemented the old shape,
and nothing tied either to the real class. This matrix is that tie.
"""

from __future__ import annotations

import ast
import importlib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]

#: Protocol -> (real implementation "module:Class", test file that exercises it).
#: Adding a Port without adding a row fails; deleting a row for a live Port fails too.
BINDINGS: dict[str, tuple[str, str]] = {
    "ActionDispatchPort": (
        "artemis.mcp.action_port:McpActionPort",
        "tests/unit/contracts/test_action_binding_contract.py",
    ),
    "ActionExecutionPort": (
        "artemis.actions.service:ActionService",
        "tests/unit/contracts/test_action_binding_contract.py",
    ),
    "CapabilityEvidenceStore": (
        "artemis.data_engine.capability_evidence:SqliteCapabilityEvidenceStore",
        "tests/unit/data_engine/test_capability_evidence_store.py",
    ),
    "AppLifecyclePort": (
        "artemis.drivers.ios.extension:IOSAppLifecycle",
        "tests/unit/drivers/test_ios_extension.py",
    ),
    "NavigationPolicy": (
        "artemis.drivers.ios.extension:IOSNavigation",
        "tests/unit/drivers/test_ios_extension.py",
    ),
    "TextInputPolicy": (
        "artemis.drivers.ios.extension:IOSTextInput",
        "tests/unit/drivers/test_ios_extension.py",
    ),
    "TargetAdjuster": (
        "artemis.drivers.ios.extension:IOSTargetAdjuster",
        "tests/unit/drivers/test_ios_extension.py",
    ),
    "TargetLocator": (
        "artemis.perception.locate_anything:LocateAnythingDetector",
        "tests/unit/reflex/test_locate_anything.py",
    ),
    "PermissionChecks": (
        "artemis.drivers.ios.extension:IOSPlatformExtension",
        "tests/unit/devices/test_platform_extension.py",
    ),
    "WindowInspectPort": (
        "artemis.drivers.macos.window_inspect:MacosWindowInspect",
        "tests/unit/drivers/test_macos_window_inspect.py",
    ),
    # reflex Protocol contracts are exercised by their own adapter suites
    "Capture": ("artemis.reflex.capture:UvcCapture", "tests/unit/reflex/test_capture_uvc.py"),
    "Control": (
        "artemis.adapters.legacy_control:Esp32HidControl",
        "tests/unit/reflex/test_control_esp32.py",
    ),
}


def _declared_protocols() -> set[str]:
    names: set[str] = set()
    for path in sorted((ROOT / "artemis" / "core").glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in tree.body:
            if not isinstance(node, ast.ClassDef):
                continue
            bases = {getattr(base, "id", getattr(base, "attr", "")) for base in node.bases}
            if "Protocol" in bases:
                names.add(node.name)
    return names


def test_every_declared_port_has_a_registered_binding():
    declared = _declared_protocols()
    missing = sorted(declared - set(BINDINGS))
    stale = sorted(set(BINDINGS) - declared)

    assert not missing, f"Port with no binding: {missing} — add a real implementation + test"
    assert not stale, f"Binding for a Port that no longer exists: {stale}"


@pytest.mark.parametrize("port", sorted(BINDINGS))
def test_the_binding_resolves_to_a_real_class_and_a_test(port):
    target, test_path = BINDINGS[port]
    module_name, _, class_name = target.partition(":")

    module = importlib.import_module(module_name)
    assert hasattr(module, class_name), f"{target} does not exist"
    assert (ROOT / test_path).is_file(), f"{test_path} is missing"


def test_the_action_port_binding_is_the_object_the_validator_uses():
    """The concrete class behind the Port is the one the Validator is wired to."""

    from artemis.actions.service import ActionService
    from artemis.agents.validator import action_execution

    source = Path(action_execution.__file__).read_text(encoding="utf-8")

    assert "from artemis.actions.service import ActionService" in source
    assert hasattr(ActionService, "execute")
    assert not hasattr(ActionService, "call")
