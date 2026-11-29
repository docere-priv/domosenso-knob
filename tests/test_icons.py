"""knob_icons.json is a copy of the catalog's components/knob/icons.yaml (the MDI subset the
firmware draws): the same names and codepoints. The catalog tree is found by DOMOSENSO_CATALOG, else
a `domosenso` checkout next to this repository; without it the comparison is skipped."""
import json
import os
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
ICONS = ROOT / "custom_components" / "domosenso_knob" / "knob_icons.json"


def _catalog_icons() -> dict[str, str] | None:
    base = Path(os.environ.get("DOMOSENSO_CATALOG") or ROOT.parent / "domosenso")
    path = base / "components" / "knob" / "icons.yaml"
    if not path.is_file():
        return None
    pairs = re.findall(r"^(mdi:[a-z0-9-]+):\s*([0-9A-Fa-f]+)\s*$", path.read_text(encoding="utf-8"), re.M)
    return {name: code.upper() for name, code in pairs}


def test_icons_file_shape():
    data = json.loads(ICONS.read_text(encoding="utf-8"))
    icons = data["icons"]
    assert next(iter(icons)) == "mdi:gesture-tap"
    assert all(re.fullmatch(r"mdi:[a-z0-9-]+", n) and re.fullmatch(r"F[0-9A-F]{4}", c) for n, c in icons.items())


def test_icons_match_the_catalog():
    catalog = _catalog_icons()
    if catalog is None:
        pytest.skip("no catalog tree with components/knob/icons.yaml (set DOMOSENSO_CATALOG)")
    ours = json.loads(ICONS.read_text(encoding="utf-8"))["icons"]
    assert set(ours.values()) == set(catalog.values())
    assert ours == catalog
