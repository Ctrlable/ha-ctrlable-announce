"""Real Home Assistant for these tests (pytest-homeassistant-custom-component).

Skipped where Home Assistant is not installed -- the rest of tests/ runs on
stand-in modules and needs nothing. To run these:

    pip install homeassistant==2026.12.2 pytest-homeassistant-custom-component
    pytest tests/ha -p pytest_homeassistant_custom_component -q
"""
import sys
from pathlib import Path

import pytest

# This repository's custom_components is the one Ctrlable Pro should load.
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

pytest.importorskip("homeassistant")
pytest.importorskip("pytest_homeassistant_custom_component")

# The harness brings its own (empty) custom_components package; this
# repository's integrations join it, so Home Assistant's loader finds them.
import custom_components  # noqa: E402

_OURS = str(Path(__file__).resolve().parents[2] / "custom_components")
if _OURS not in list(custom_components.__path__):
    custom_components.__path__.append(_OURS)


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    yield
