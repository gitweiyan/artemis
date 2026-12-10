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

"""Repository-wide pytest fixtures and classification helpers.

The default test paths contain only deterministic tests.  Tests under the
integration and end-to-end trees remain directly runnable, and receive stable
markers here so callers can select them without relying on filename patterns.
"""

import os
from pathlib import Path

import pytest

from artemis.drivers.mock.mock_driver import MockDeviceDriver


@pytest.fixture(autouse=True)
def _isolate_host_resource_leases(monkeypatch):
    """Keep unit tests from opening real UVC/serial leases.

    Tests that exercise the lease wiring opt back in with
    ``ARTEMIS_RESOURCE_LEASE=1`` and a tmp lease directory.
    """

    monkeypatch.setenv("ARTEMIS_RESOURCE_LEASE", "0")
    monkeypatch.delenv("ARTEMIS_RESOURCE_LEASE_DIR", raising=False)
    monkeypatch.setenv("ARTEMIS_CAPABILITY_EVIDENCE", "0")
    monkeypatch.delenv("ARTEMIS_CAPABILITY_DB", raising=False)
    monkeypatch.delenv("ARTEMIS_CAPABILITY_ARTIFACTS", raising=False)
    # A developer machine may have the real grounding service listening on 7861/7863.
    # Unit tests must not depend on that: a session built in a test would otherwise query
    # it and change behaviour (measured 2026-11-17: three `ios-smoke` tests failed only
    # while the service was up). Tests that need a URL set it themselves.
    monkeypatch.setenv("ARTEMIS_IOS_LOCATE_URL", "off")
    monkeypatch.setenv("ARTEMIS_LOCATE_URL", "off")
    # A rig profile builder publishes this process-global knob when it is unset
    # (iOS/macOS: one frame costs ~1 s). Left behind, it silently relaxes the
    # freshness gate every later test reads.
    monkeypatch.delenv("ARTEMIS_FLASH_MAX_OBSERVATION_AGE_S", raising=False)


@pytest.fixture
def mock_driver():
    """Provide an isolated mock mobile driver."""
    return MockDeviceDriver(device_id="fixture-mock-device", width=1080, height=2400)


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    """Attach test-layer markers according to the owning test directory."""
    for item in items:
        parts = Path(str(item.path)).parts
        if "integration" in parts:
            item.add_marker(pytest.mark.integration)
        if "e2e" in parts:
            item.add_marker(pytest.mark.e2e)


# --- Provider credentials -----------------------------------------------------------------
# ``AgentConfigBuilder.build()`` and ``Agent()`` validate the process-level provider key, so a
# test that only exercises configuration wiring still needs one. Tests ask for it by name;
# nothing here reads a developer's .env or a real key.
SYNTHETIC_GOOGLE_KEY = "synthetic-unit-test-google-key-9d41c7e2-not-real"
CREDENTIAL_FIELDS = (
    "OPENAI_API_KEY",
    "GOOGLE_API_KEY",
    "GEMINI_API_KEY",
    "GCP_API_KEY",
    "ANTHROPIC_API_KEY",
    "XAI_API_KEY",
    "OPEN_ROUTER_API_KEY",
)


@pytest.fixture
def synthetic_llm_credentials(monkeypatch):
    """Synthetic provider credential for tests whose path validates provider keys."""
    from pydantic import SecretStr

    from artemis.config import settings

    monkeypatch.setattr(settings, "GOOGLE_API_KEY", SecretStr(SYNTHETIC_GOOGLE_KEY))
    return SYNTHETIC_GOOGLE_KEY


@pytest.fixture
def restore_credentials(request):
    """Put the process credentials back as they were after a test that changes them."""
    from artemis.config import settings

    saved_env = {name: os.environ.get(name) for name in CREDENTIAL_FIELDS}
    saved_settings = {name: getattr(settings, name) for name in CREDENTIAL_FIELDS}

    def _restore():
        for name, value in saved_env.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value
        for name, value in saved_settings.items():
            setattr(settings, name, value)

    request.addfinalizer(_restore)
