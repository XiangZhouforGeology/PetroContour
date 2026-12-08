import csv
import math

from PIL import Image
import pytest

from petrocontour.core import Calibration, Grain, Polygon, analyze
from scripts.validate_pl29 import _largest, axial_difference, export_shared_masks, pair_measurements, SCALE_LINES


def rectangle(left, top, right, bottom):
    return Polygon(((left, top), (right, top), (right, bottom), (left, bottom)))


def test_same_tick_center_scale_on_both_original_bars():
    upper = Calibration.from_segment(*SCALE_LINES["upper"], 1.0, "mm")
    lower = Calibration.from_segment(*SCALE_LINES["lower"], 1.0, "mm")
    assert upper == lower
    assert lower.x_per_pixel == pytest.approx(1 / 267.5)
    assert lower.y_per_pixel == lower.x_per_pixel


def test_independent_mask_interchange_handles_hole_clipping_and_union(tmp_path):
    roi = Polygon(rectangle(2, 2, 10, 10).points, (rectangle(5, 5, 7, 7).points,))
    grains = [
        Grain("inside", rectangle(3, 3, 5, 5)),
        Grain("hole-adjacent", rectangle(3, 4, 5, 6)),
        Grain("image-clipped", rectangle(-2, 2, 4, 5)),
        Grain("outside", rectangle(10, 10, 12, 12)),
        Grain("subpixel-empty", rectangle(8.05, 8.05, 8.25, 8.25)),
        Grain("unconfirmed", rectangle(7, 7, 9, 9), confirmed=False),
    ]
    manifest, statuses, bounds = export_shared_masks(tmp_path, 12, 12, roi, grains)
    assert bounds == (2, 2, 10, 10)
    assert statuses == {
        "inside": "complete", "hole-adjacent": "edge", "image-clipped": "edge",
        "outside": "outside", "subpixel-empty": "empty", "unconfirmed": "pending",
    }
    with manifest.open(encoding="utf-8-sig", newline="") as file:
        rows = {row["grain_id"]: row for row in csv.DictReader(file)}
    assert rows["inside"]["fit_ellipse"] == "true"
    assert rows["hole-adjacent"]["fit_ellipse"] == rows["image-clipped"]["fit_ellipse"] == "false"
    assert set(rows) == {"inside", "hole-adjacent", "image-clipped", "__roi__", "__union__"}
    for key, expected in [("__roi__", 60), ("__union__", 10), ("image-clipped", 6)]:
        with Image.open(tmp_path / rows[key]["mask_path"]) as image:
            assert image.histogram()[255] == expected
    assert [m.status for m in analyze(12, 12, grains, roi).measurements] == list(statuses.values())


def test_pixel_center_raster_handles_subpixel_translated_roi(tmp_path):
    roi = rectangle(1.6, 2.4, 7.6, 6.4)
    grain = Grain("one", rectangle(2.49, 3.49, 3.49, 4.49))
    manifest, statuses, _ = export_shared_masks(tmp_path, 10, 9, roi, [grain])
    analysis = analyze(10, 9, [grain], roi)
    assert manifest.exists()
    assert statuses["one"] == "edge"
    assert analysis.summary.roi_area == 24
    assert analysis.summary.target_area == 1
    assert analysis.measurements[0].centroid_x_px == 2.5
    assert analysis.measurements[0].centroid_y_px == 3.5


def row(key, area, cx=None, cy=None, major=None, minor=None, angle=None):
    return {"grain_id": key, "area_px2": area, "centroid_x_px": cx, "centroid_y_px": cy,
            "major_px": major, "minor_px": minor, "angle_imagej_deg": angle}


def test_pair_conversion_compares_clockwise_axis_ignores_round_angle():
    scale = 0.25
    roi = rectangle(0, 0, 12, 12)
    oblique = Grain("oblique", Polygon(((2, 2), (3, 2), (3, 3), (4, 3), (4, 4), (2, 4))))
    roundish = Grain("circle", rectangle(7, 7, 8, 8))
    result = analyze(12, 12, [oblique, roundish], roi, Calibration(scale, scale))
    m, circle = result.measurements
    imagej = [
        row("oblique", m.area / scale ** 2, m.centroid_x_px, m.centroid_y_px, m.major / scale, m.minor / scale,
            (180 - m.angle_deg) % 180),
        row("circle", 1, 7.5, 7.5, circle.major / scale, circle.minor / scale, 180),
        row("__roi__", 144), row("__union__", 4),
    ]
    paired, metrics = pair_measurements(result, imagej, {"oblique": "complete", "circle": "complete"}, scale)
    assert m.angle_deg is not None and not math.isclose(m.angle_deg, imagej[0]["angle_imagej_deg"])
    assert paired[0]["axial_angle_difference_deg"] == pytest.approx(0)
    assert paired[0]["imagej_area_mm2"] == m.area
    assert paired[1]["imagej_angle_counterclockwise_deg"] == 180
    assert paired[1]["imagej_angle_clockwise_deg"] is None
    assert paired[1]["axial_angle_difference_deg"] is None
    assert metrics["roi_area_mm2"] == 9
    assert metrics["area_fraction"] == 4 / 144


def test_compare_rejects_a_rectangular_denominator_or_wrong_inclusion():
    roi = Polygon(((1, 1), (8, 1), (4, 8)))
    analysis = analyze(10, 10, [], roi)
    with pytest.raises(ValueError, match="ROI area"):
        pair_measurements(analysis, [row("__roi__", 49)], {}, 1)
    assert axial_difference(179.9, 0.1) == pytest.approx(0.2)


def test_paper_size_comparison_uses_four_longest_major_axes():
    stats = _largest([None, 0.01, 0.3, 0.5, 0.7, 0.9])
    assert stats["top_four_mm"] == [0.9, 0.7, 0.5, 0.3]
    assert stats["mean_mm"] == pytest.approx(0.6)
    assert stats["sample_sd_mm"] == pytest.approx(math.sqrt(0.2 / 3))
