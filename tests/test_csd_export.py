import codecs
import csv
import json
import math
from xml.etree import ElementTree as ET

import pytest

from petrocontour import csd_export


def _case():
    rows = [
        {"lower_mm": 0.1, "upper_mm": 0.2, "midpoint_mm": 0.15, "observed_count": 3,
         "population_density_per_mm4": 12, "lower95_per_mm4": 0, "upper95_per_mm4": 17,
         "status": "ok"},
        {"lower_mm": 0.2, "upper_mm": 0.3, "midpoint_mm": 0.25, "observed_count": 0,
         "population_density_per_mm4": 0, "ln_population_density": float("-inf"), "status": "empty"},
        {"lower_mm": 0.3, "upper_mm": 0.4, "midpoint_mm": 0.35, "observed_count": 4,
         "population_density_per_mm4": 3, "lower95_per_mm4": 2, "upper95_per_mm4": 5,
         "status": "ok"},
    ]
    metadata = {"name": "玄武岩", "method": "Synthetic check", "fit": {
        "slope": -6.0, "intercept": 3.0, "size_range_mm": [0.15, 0.35],
    }, "unavailable": float("nan")}
    return rows, metadata


def test_writes_paper_table_and_vector_plot(tmp_path):
    rows, metadata = _case()
    files = csd_export.write_csd_outputs(tmp_path, rows, metadata)
    assert set(files) == {"table", "curve", "metadata"}
    assert files["table"].read_bytes().startswith(codecs.BOM_UTF8)
    with files["table"].open(encoding="utf-8-sig", newline="") as source:
        reader = csv.DictReader(source)
        assert tuple(reader.fieldnames) == csd_export.COLUMNS
        results = list(reader)
    assert float(results[0]["ln_population_density"]) == math.log(12)
    assert results[1]["ln_population_density"] == ""
    assert results[1]["status"] == "empty"
    assert results[1]["observed_count"] == "0"
    record = json.loads(files["metadata"].read_text(encoding="utf-8"))
    assert record["name"] == "玄武岩"
    assert record["unavailable"] is None

    original_svg = files["curve"].read_bytes()
    plot = ET.fromstring(original_svg)
    text = " ".join(plot.itertext())
    assert "Crystal size (mm)" in text
    assert "mm⁻⁴" in text
    assert "95% interval" in text
    assert "No finite log density" in text
    assert "Linear fit" in text
    files = csd_export.write_csd_outputs(tmp_path, rows, metadata)
    assert files["curve"].read_bytes() == original_svg


def test_fallback_leaves_gap_and_omits_absent_fit(tmp_path, monkeypatch):
    def unavailable(*_args):
        raise ImportError("Matplotlib unavailable")

    monkeypatch.setattr(csd_export, "_write_matplotlib", unavailable)
    rows, metadata = _case()
    metadata["fit"] = None
    files = csd_export.write_csd_outputs(tmp_path, rows, metadata)
    plot = ET.parse(files["curve"]).getroot()
    assert sum(node.tag.endswith("circle") for node in plot.iter()) == 2
    assert not any(node.attrib.get("stroke") == csd_export.CURVE_COLOR for node in plot.iter())
    assert not any(node.attrib.get("stroke") == csd_export.FIT_COLOR for node in plot.iter())
    assert "No finite log density" in " ".join(plot.itertext())


def test_empty_curve_and_failed_reexport_preserve_artifacts(tmp_path):
    files = csd_export.write_csd_outputs(tmp_path, [], {"fit": None})
    svg = ET.parse(files["curve"]).getroot()
    assert "No plottable density estimates" in " ".join(svg.itertext())
    snapshot = {kind: path.read_bytes() for kind, path in files.items()}
    with pytest.raises(TypeError):
        csd_export.write_csd_outputs(tmp_path, _case()[0], {"value": object()})
    assert {kind: path.read_bytes() for kind, path in files.items()} == snapshot
