"""Fixtures: the demo-style home snapshot (invented names only)."""
import json
from pathlib import Path

import pytest

from custom_components.domosenso_knob.model import snapshot_from_dict

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture
def raw_home() -> dict:
    return json.loads((FIXTURES / "home.json").read_text())


@pytest.fixture
def home(raw_home):
    return snapshot_from_dict(raw_home)
