from copy import deepcopy
import json
import math
import os
from pathlib import Path

import pytest

from petrocontour.core import Calibration, Grain, Polygon, analyze
from petrocontour.csd import calculate_csd
from petrocontour.csd_inputs import CSDInput, SizeRecord, from_analysis
from petrocontour.project import ResultOptions, load_project
from petrocontour.analysis_session import compute_results
from petrocontour.review_geometry import split_grain
from scripts.imagej_measure import measure_masks
from scripts.review_pl29 import apply_review, compare_runs
from scripts.validate_pl29 import export_shared_masks, pair_measurements


def rectangle(l, t, r, b):
    return {"points": [[l, t], [r, t], [r, b], [l, b]], "holes": []}


def grain(key, polygon):
    return {"id": key, "polygon": polygon, "confirmed": True}


def evidence(text, bounds):
    return {"evidence": text, "review_bounds": bounds, "confidence": "synthetic verification"}


def test_reviewed_pl29_project_recomputes_after_an_area_preserving_test_split():
    root = os.environ.get("PETROCONTOUR_PL29_REVIEW")
    if not root or not (Path(root) / "after/PL29-full.pcproj").exists():
        pytest.skip("Requires the private PL29 reviewed project.")
    from dataclasses import replace

    project = load_project(Path(root) / "after/PL29-full.pcproj")
    project.options = ResultOptions(axes=(0.5, 0.6, 1))
    baseline = compute_results(project, project.image_size)
    assert [r["observed_count"] for r in baseline.rows] == [28, 34, 23, 261, 253, 147, 12, 1]
    pos = next(i for i, g in enumerate(project.grains) if g.id == "P0063")
    grain = project.grains[pos]
    xs, ys = zip(*grain.polygon.points)
    x = int((min(xs) + max(xs))/2)
    a, b = split_grain(grain.polygon, (x, min(ys)-5), (x, max(ys)+5), *project.image_size)
    project.grains[pos] = replace(grain, polygon=a, confirmed=False)
    project.add_grain(b, confirmed=False)
    updated = compute_results(project, project.image_size)
    assert [r["observed_count"] for r in updated.rows] == [28, 34, 23, 261, 253, 148, 12, 1]
    assert updated.analysis.summary.target_area == baseline.analysis.summary.target_area
    assert updated.metadata["pending_in_scope"] == 2
    assert compute_results(baseline.project, project.image_size).rows == baseline.rows


@pytest.fixture
def review_inputs():
    bridge = {"points": [[3, 4], [7, 4], [7, 6], [10, 6], [10, 4], [14, 4],
                         [14, 10], [10, 10], [10, 8], [7, 8], [7, 10], [3, 10]], "holes": []}
    parent = grain("parent", bridge)
    boundary = grain("edge", rectangle(1, 11, 5, 14))
    original = {"roi": rectangle(1, 1, 23, 17), "width": 24, "height": 18,
                "source_sha256": "same", "scale_mm_per_pixel": 0.5, "grains": [parent, boundary]}
    children = [grain("parent-A", rectangle(3, 4, 7, 10)), grain("parent-B", rectangle(10, 4, 14, 10))]
    split = {"splits": [{"original_id": "parent", "replacements": children,
                         **evidence("Matrix gap removes the narrow bridge.", [3, 4, 14, 10])}]}
    missing = {**grain("N0001", rectangle(17, 8, 19, 10)),
               **evidence("Separate compact footprint.", [16, 7, 20, 11])}
    return original, split, [{"accepted_count": 1, "additions": [missing]}]


def measure(record):
    grains = [Grain(g["id"], Polygon(**g["polygon"]), g["confirmed"]) for g in record["grains"]]
    roi = Polygon(**record["roi"])
    spacing = record["scale_mm_per_pixel"]
    return grains, roi, analyze(record["width"], record["height"], grains, roi, Calibration(spacing, spacing))


def test_split_removes_only_matrix_bridge_then_adds_distinct_small_grain(review_inputs):
    original, split, additions = review_inputs
    revised = apply_review(original, split, additions)
    _, _, before = measure(original)
    _, _, after = measure(revised)
    assert original["roi"] == revised["roi"]
    assert original["scale_mm_per_pixel"] == revised["scale_mm_per_pixel"]
    assert [g["id"] for g in original["grains"]] == ["parent", "edge"]
    assert [g["id"] for g in revised["grains"]] == ["parent-A", "parent-B", "edge", "N0001"]
    assert before.summary.complete_count == 1
    assert after.summary.complete_count == 3
    assert after.summary.edge_count == before.summary.edge_count == 1
    assert after.summary.target_area - before.summary.target_area == (-6 + 4) * 0.5 ** 2
    assert after.summary.roi_area == before.summary.roi_area
    assert [record["pixel_delta_in_roi"] for record in revised["review"]["edits"]] == [-6, 4]
    assert max(m.major for m in after.measurements if m.major) < before.measurements[0].major


def test_touching_children_keep_unique_measurements_without_double_counting(review_inputs):
    original, split, _ = review_inputs
    # Assign the old bridge completely while keeping the common cut boundary.
    children = [
        {"points": [[3, 4], [7, 4], [7, 6], [8, 6], [8, 8], [7, 8], [7, 10], [3, 10]], "holes": []},
        {"points": [[8, 6], [10, 6], [10, 4], [14, 4], [14, 10], [10, 10], [10, 8], [8, 8]], "holes": []},
    ]
    for child, polygon in zip(split["splits"][0]["replacements"], children):
        child["polygon"] = polygon
    revised = apply_review(original, split, [])
    assert revised["review"]["edits"][0]["pixel_delta_in_roi"] == 0
    _, _, measured = measure(revised)
    assert measured.summary.complete_count == 2
    assert measured.summary.target_area == measure(original)[2].summary.target_area


@pytest.mark.parametrize("rect", [(4, 5, 6, 7), (2, 11, 4, 13), (1, 0, 3, 2)])
def test_rejects_small_annotations_that_duplicate_particles_or_leave_roi(review_inputs, rect):
    original, split, additions = review_inputs
    additions[0]["additions"][0]["polygon"] = rectangle(*rect)
    with pytest.raises(ValueError, match="duplicates|crosses"):
        apply_review(original, split, additions)


def test_guards_against_overlapping_split_children_and_pixel_expansion(review_inputs):
    original, split, additions = review_inputs
    split["splits"][0]["replacements"][1]["polygon"] = rectangle(4, 4, 7, 10)
    with pytest.raises(ValueError, match="overlaps"):
        apply_review(original, split, additions)
    split["splits"][0]["replacements"][1]["polygon"] = rectangle(10, 3, 14, 10)
    with pytest.raises(ValueError, match="outside"):
        apply_review(original, split, additions)


def test_reports_shrinking_count_gap_and_growing_fraction_gap_separately():
    summary = {"source_sha256": "same", "source_dimensions": [25, 18], "calibration": {"mm_per_px": 0.5},
               "original_crop_bounds": [1, 1, 23, 17], "roi_polygon_sha256": "same-roi", "mask_interchange": "same",
               "paper_reference": {"grain_count": 10, "roi_area_mm2": 88, "area_fraction": 0.13,
                                   "four_largest_mean_mm": 1.1}, "imagej": {"roi_area_px2": 352},
               "petrocontour": {"complete_count": 6, "edge_count": 1, "roi_area": 88, "area_fraction": 0.16},
               "petrocontour_largest": {"mean_mm": 1.8}}
    after = deepcopy(summary)
    after["petrocontour"].update(complete_count=8, area_fraction=0.17)
    after["petrocontour_largest"]["mean_mm"] = 1.4
    rows = {r["metric"]: r for r in compare_runs(summary, after)}
    assert rows["complete_count"]["gap_reduction"] == 2
    assert rows["complete_count"]["gap_reduction_pct"] == 50
    assert rows["area_fraction"]["gap_reduction"] == pytest.approx(-1)
    assert rows["four_largest_mean"]["gap_reduction"] == pytest.approx(0.4)
    after["roi_polygon_sha256"] = "different shape, same area"
    with pytest.raises(ValueError, match="roi_polygon"):
        compare_runs(summary, after)


def test_reviewed_split_and_small_particle_pair_match_real_imagej(tmp_path, review_inputs):
    java = os.environ.get("PETROCONTOUR_IMAGEJ_JAVA")
    jar = os.environ.get("PETROCONTOUR_IMAGEJ_JAR")
    if not java and not jar:
        pytest.skip("Configure PETROCONTOUR_IMAGEJ_JAVA and PETROCONTOUR_IMAGEJ_JAR.")
    if not java or not jar:
        pytest.fail("The ImageJ integration test requires both environment variables.")
    revised = apply_review(*review_inputs)
    grains, roi, analysis = measure(revised)
    manifest, statuses, _ = export_shared_masks(tmp_path, revised["width"], revised["height"], roi, grains)
    imagej = measure_masks(manifest, Path(java), Path(jar))
    rows, summary = pair_measurements(analysis, imagej, statuses, 0.5)
    pairs = {r["grain_id"]: r for r in rows}
    assert summary["complete_count"] == 3 and summary["edge_count"] == 1
    assert summary["area_fraction"] == pytest.approx(64 / 352)
    assert pairs["N0001"]["imagej_area_mm2"] == 1.0
    assert pairs["N0001"]["axial_angle_difference_deg"] is None
    assert pairs["edge"]["imagej_major_mm"] is None
    for key in ("parent-A", "parent-B"):
        assert math.isclose(pairs[key]["pc_major_mm"], pairs[key]["imagej_major_mm"], rel_tol=1e-8)


def test_local_pl29_review_replays_measured_typical_cases():
    path = os.environ.get("PETROCONTOUR_PL29_REVIEW")
    if not path:
        pytest.skip("Configure PETROCONTOUR_PL29_REVIEW with the private PL29 review geometry folder.")
    root = Path(path)

    def load(name):
        return json.loads((root / name).read_text(encoding="utf-8-sig"))

    baseline = load("baseline-figure9.json")
    revised = apply_review(baseline, load("large_edits.json"), [load("north_edits.json"), load("south_edits.json")])
    _, _, analysis = measure(revised)
    scale_area = revised["scale_mm_per_pixel"] ** 2
    summary = analysis.summary
    results = {m.grain_id: m for m in analysis.measurements}
    assert revised["roi"] == baseline["roi"]
    assert summary.complete_count == 759
    assert summary.edge_count == 2
    assert summary.roi_area / scale_area == pytest.approx(27_319_651)
    assert summary.target_area / scale_area == pytest.approx(5_426_523)
    assert "P0530" not in results
    expected_pixels = {"P0530-A": 62_607, "P0530-B": 40_916, "P0530-C": 17_829, "N0252": 118, "S0001": 164}
    for key, count in expected_pixels.items():
        assert results[key].status == "complete"
        assert results[key].area / scale_area == pytest.approx(count)
    major = sorted((m.major for m in results.values() if m.major), reverse=True)
    assert sum(major[:4]) / 4 == pytest.approx(1.4828201675834807)
    provenance = baseline["provenance"]
    (a, b, _), (c, d, _) = provenance["mapping_matrix_panel_crop_to_panorama_px"]
    equivalent = math.ceil(provenance["grain_method"]["min_area_source_px"] * abs(a * d - b * c))
    assert equivalent == 577
    assert sum(
        m.status == "complete" and round(m.area / scale_area) >= equivalent
        for m in results.values()
    ) == 696


def test_local_pl29_csd_matches_imagej_on_fixed_shape_and_bins(tmp_path):
    path = os.environ.get("PETROCONTOUR_PL29_REVIEW")
    java = os.environ.get("PETROCONTOUR_IMAGEJ_JAVA")
    jar = os.environ.get("PETROCONTOUR_IMAGEJ_JAR")
    if not all((path, java, jar)):
        pytest.skip("Configure the private PL29 fixture and ImageJ paths.")
    root = Path(path)
    baseline, large, north, south = (
        json.loads((root / name).read_text(encoding="utf-8-sig"))
        for name in ("baseline-figure9.json", "large_edits.json", "north_edits.json", "south_edits.json")
    )
    revised = apply_review(baseline, large, [north, south])
    grains, roi, analysis = measure(revised)
    scale = revised["scale_mm_per_pixel"]
    manifest, statuses, _ = export_shared_masks(tmp_path, revised["width"], revised["height"], roi, grains)
    paired, summary = pair_measurements(analysis, measure_masks(manifest, Path(java), Path(jar)), statuses, scale)
    imagej = CSDInput(tuple(SizeRecord(row["grain_id"], row["imagej_major_mm"], row["imagej_minor_mm"])
                           for row in paired if row["status"] == "complete"),
                     summary["roi_area_px2"] * scale ** 2, "PL29", "ImageJ")
    native = from_analysis(analysis)
    edges = [10 ** (n / 4) for n in range(-6, 3)]
    settings = {"shape": (0.5, 0.6, 1.0), "edges": edges, "bootstrap": 0}
    expected, expected_metadata = calculate_csd(native, **settings)
    actual, actual_metadata = calculate_csd(imagej, **settings)
    assert [row["observed_count"] for row in actual] == [28, 34, 23, 261, 253, 147, 12, 1]
    assert [row["observed_count"] for row in actual] == [row["observed_count"] for row in expected]
    assert [row["population_density_per_mm4"] for row in actual] == pytest.approx(
        [row["population_density_per_mm4"] for row in expected]
    )
    assert actual_metadata["fit"]["slope"] == pytest.approx(expected_metadata["fit"]["slope"])


def test_pl29_raw_full_frame_automatic_is_separate_from_reviewed_csd():
    from petrocontour.core import open_image
    from petrocontour.project import Project, photo_sha256
    from petrocontour.segmentation import apply_segmentation, segment_photo

    root = os.environ.get("PETROCONTOUR_PL29_REVIEW")
    if not root or not (Path(root) / "after/PL29-full.pcproj").is_file():
        pytest.skip("Requires the private PL29 reference.")
    reference = load_project(Path(root) / "after/PL29-full.pcproj")
    path = Path(os.environ.get("PETROCONTOUR_PL29_PHOTO", reference.image_path))
    if not path.is_file():
        pytest.skip("Set PETROCONTOUR_PL29_PHOTO to the original mosaic.")
    assert photo_sha256(path) == reference.sha256
    image = open_image(path).image
    assert image.size == (5690, 10086)
    outlines, settings = segment_photo(image, None)
    assert settings["raw_spans"] == 1_449_274
    assert (settings["threshold"], settings["min_area_px"]) == (90, 20)
    assert "excluded_by_capacity" not in settings
    assert len(outlines) == settings["retained_count"] == 66_395
    project = apply_segmentation(Project(path, reference.sha256, image.size), outlines, settings)
    result = compute_results(project, image.size)
    assert result.analysis.summary.target_area == 5_336_246
    assert result.metadata["pending_in_scope"] == len(outlines)
    assert "尚未标定" in result.note and not result.rows
    assert len(reference.grains) == 761
