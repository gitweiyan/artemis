"""Declarative access-means catalog (ADR-016).

Observation and actuation are two axes. A means is one channel on one axis; a backend
is a concrete implementation of that channel with a narrower scope and its own
preconditions. These tests lock the *declaration* rules, not any device behavior.
"""

from __future__ import annotations

import pytest

from artemis.core.capabilities import CapabilityId
from artemis.core.identity import PlatformFamily
from artemis.devices.access_means import (
    ACTUATION_MEANS,
    OBSERVATION_MEANS,
    AccessMeans,
    Backend,
    MeansError,
    all_means,
    backends_for,
    means,
    target_family,
)


def test_every_declared_id_is_unique_across_both_axes():
    ids = [item.means_id for item in all_means()]
    assert len(ids) == len(set(ids))

    backend_ids = [backend.backend_id for item in all_means() for backend in item.backends]
    assert len(backend_ids) == len(set(backend_ids))


def test_each_means_belongs_to_exactly_one_axis_and_names_a_token():
    for item in all_means():
        assert item.axis in ("observation", "actuation")
        assert item.token and item.token == item.token.strip()
        assert item.provides, f"{item.means_id} must provide at least one capability"


def test_provided_capabilities_come_from_the_closed_catalog():
    # ``spec`` raises for an id outside the catalog; this test proves the datasheet
    # cannot invent capability strings of its own (ADR-001 §5.3).
    for item in all_means():
        for capability_id in item.provides:
            assert CapabilityId(capability_id) in CapabilityId


def test_a_backend_cannot_widen_its_channel_scope_or_provide_unknown_capabilities():
    with pytest.raises(MeansError):
        AccessMeans(
            means_id="ui.tree",
            axis="observation",
            token="app",
            scope=frozenset({PlatformFamily.ANDROID}),
            provides=frozenset({CapabilityId.UI_TREE_READ}),
            backends=(
                Backend(
                    backend_id="macos.ax",
                    means_id="ui.tree",
                    scope=frozenset({PlatformFamily.MACOS}),
                    provides=frozenset({CapabilityId.UI_TREE_READ}),
                ),
            ),
        )

    with pytest.raises(MeansError):
        AccessMeans(
            means_id="ui.tree",
            axis="observation",
            token="app",
            scope=frozenset({PlatformFamily.ANDROID}),
            provides=frozenset({CapabilityId.UI_TREE_READ}),
            backends=(
                Backend(
                    backend_id="android.helper",
                    means_id="ui.tree",
                    scope=frozenset({PlatformFamily.ANDROID}),
                    provides=frozenset({"made.up.capability"}),
                ),
            ),
        )


def test_a_backend_must_implement_the_channel_that_owns_it():
    with pytest.raises(MeansError):
        AccessMeans(
            means_id="uvc.frame",
            axis="observation",
            token="uvc",
            scope=frozenset(PlatformFamily),
            provides=frozenset({CapabilityId.FRAME_CAPTURE}),
            backends=(
                Backend(
                    backend_id="android.helper",
                    means_id="ui.tree",
                    scope=frozenset({PlatformFamily.ANDROID}),
                    provides=frozenset({CapabilityId.FRAME_CAPTURE}),
                ),
            ),
        )


def test_the_android_backends_are_scoped_to_android_only():
    # The user-facing rule: helper/uiautomator/screencap work on Android only.
    for backend in backends_for("ui.tree"):
        assert backend.scope == frozenset({PlatformFamily.ANDROID}), backend.backend_id
        assert "adb.authorized" in backend.requires


def test_uvc_and_hid_are_not_bound_to_any_single_target_family():
    assert means("uvc.frame").scope == frozenset(PlatformFamily)
    assert means("hid.pointer").scope == frozenset(PlatformFamily)


def test_a_relative_pointer_sink_declares_its_precheck_requirement():
    # ADR-016 §4.2 compatibility rule: relative pointer is only safe behind a precheck.
    for item in ACTUATION_MEANS:
        if CapabilityId.POINTER_RELATIVE in item.provides:
            assert item.requires_pointer_precheck is True, item.means_id


def test_observation_and_actuation_catalogs_are_disjoint_axes():
    assert all(item.axis == "observation" for item in OBSERVATION_MEANS)
    assert all(item.axis == "actuation" for item in ACTUATION_MEANS)


def test_unknown_means_and_unmapped_platforms_are_explicit():
    with pytest.raises(MeansError):
        means("does.not.exist")

    assert target_family("ios") is PlatformFamily.IOS
    assert target_family("IOS") is PlatformFamily.IOS
    assert target_family("maços") is None
    assert target_family("") is None
