"""ImageJ 1.54g cross-tool checks using program-generated masks."""

import math
import os
from pathlib import Path

import pytest

from petrocontour.core import Calibration, Grain, Polygon, analyze
from scripts.imagej_measure import measure_masks
from scripts.validate_pl29 import export_shared_masks, pair_measurements


def polygon(*vertices):
    return Polygon(vertices)


def rectangle(left, top, right, bottom):
    return polygon((left, top), (right, top), (right, bottom), (left, bottom))


@pytest.fixture
def imagej_runtime():
    java = os.environ.get("PETROCONTOUR_IMAGEJ_JAVA")
    jar = os.environ.get("PETROCONTOUR_IMAGEJ_JAR")
    if not java and not jar:
        pytest.skip("Configure PETROCONTOUR_IMAGEJ_JAVA and PETROCONTOUR_IMAGEJ_JAR.")
    if not java or not jar:
        pytest.fail("The ImageJ integration test requires both environment variables.")
    return Path(java), Path(jar)


def test_native_imagej_on_ordinary_and_pathological_pl29_cases(tmp_path, imagej_runtime):
    # This T shape is horizontally symmetric and has a fractional y centroid.
    # ImageJ 1.54g's trigonometric path can amplify a round-off covariance there.
    symmetric = polygon((67, 10), (73, 10), (73, 26), (130, 26), (130, 42),
                        (10, 42), (10, 26), (67, 26))
    # Reflection about the diagonal ties the two diagonal variances but leaves a nonzero covariance.
    diagonal = polygon((157, 10), (205, 10), (217, 22), (217, 70), (169, 70), (157, 58))
    hole = Polygon(rectangle(27, 62, 47, 80).points, (rectangle(30, 65, 34, 68).points,))
    fixture = [
        Grain("symmetric", symmetric),
        Grain("diagonal", diagonal),
        Grain("one-pixel", rectangle(12, 59, 13, 60)),
        Grain("ordinary-hole", hole),
        Grain("roi-edge", rectangle(220, 78, 226, 90)),
        Grain("pending", rectangle(55, 74, 60, 79), confirmed=False),
    ]
    roi = rectangle(5, 5, 224, 86)
    scale = 1 / 267.5
    analysis = analyze(235, 95, fixture, roi, Calibration(scale, scale))
    manifest, statuses, _ = export_shared_masks(tmp_path, 235, 95, roi, fixture)
    observations = measure_masks(manifest, *imagej_runtime)
    joined, summary = pair_measurements(analysis, observations, statuses, scale)
    by_id = {row["grain_id"]: row for row in joined}
    assert summary["roi_area_px2"] == 219 * 81
    assert summary["complete_count"] == 4 and summary["edge_count"] == 1
    assert summary["target_union_px2"] == (16 * 6 + 16 * 120) + (60 * 60 - 12 * 12) + 1 + (20 * 18 - 4 * 3) + 4 * 8
    for item in joined[:-1]:
        assert item["area_delta_px2"] == pytest.approx(0, abs=1e-8)
        assert item["centroid_x_delta_px"] == pytest.approx(0, abs=1e-8)
        assert item["centroid_y_delta_px"] == pytest.approx(0, abs=1e-8)
    assert by_id["roi-edge"]["imagej_major_mm"] is None
    assert by_id["one-pixel"]["axial_angle_difference_deg"] is None
    assert by_id["ordinary-hole"]["major_delta_px"] == pytest.approx(0, abs=1e-6)

    t = by_id["symmetric"]
    assert t["pc_angle_clockwise_deg"] == pytest.approx(0, abs=1e-9)
    assert t["pc_major_mm"] / scale == pytest.approx(122.9617598925)
    for tool in ("pc", "imagej"):
        length, width = t[f"{tool}_major_mm"], t[f"{tool}_minor_mm"]
        assert math.pi * length * width / 4 == pytest.approx(t[f"{tool}_area_mm2"])
    if observations[0]["imagej_version"] == "1.54g":
        assert abs(t["major_delta_px"]) > 10
        assert by_id["diagonal"]["pc_angle_clockwise_deg"] == pytest.approx(45.0)
        assert 0 <= by_id["diagonal"]["axial_angle_difference_deg"] < 1

    offset = 8
    shifted = Grain("shifted", Polygon([(x + offset, y + offset) for x, y in symmetric.points]))
    original_shape, translated_shape = analyze(235, 95, [fixture[0], shifted]).measurements
    assert translated_shape.centroid_x_px - original_shape.centroid_x_px == pytest.approx(offset)
    assert translated_shape.centroid_y_px - original_shape.centroid_y_px == pytest.approx(offset)
    assert translated_shape.major == pytest.approx(original_shape.major, abs=1e-10)
    assert translated_shape.minor == pytest.approx(original_shape.minor, abs=1e-10)
