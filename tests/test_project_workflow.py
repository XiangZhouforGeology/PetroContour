import csv
from dataclasses import replace
import json
import os
from pathlib import Path
import shutil

import numpy as np
from PIL import Image, ImageDraw
import pytest

from petrocontour.analysis_session import compute_results, scoped_grains
from petrocontour.core import Calibration, Polygon, open_image
from petrocontour.csd_segmentation import SegmentationConfig
from petrocontour.csd_workflow import run_csd_job
from petrocontour.gray_sampling import recognize_grays
from petrocontour.project import Project, ResultOptions, load_project, photo_sha256, save_project
from petrocontour.project_output import default_directory, save_results
from petrocontour.review_geometry import pixel_area
from petrocontour.segmentation import apply_segmentation, segment_maps, segment_photo, segment_samples


def box(x, y, a, b):
    return Polygon(((x, y), (a, y), (a, b), (x, b)))


@pytest.fixture
def specimen(tmp_path):
    path = tmp_path / "样本.01.tif"
    im = Image.new("L", (100, 70), 10)
    draw = ImageDraw.Draw(im)
    draw.rectangle((0, 5, 9, 14), fill=100)
    draw.rectangle((15, 5, 24, 14), fill=100)
    draw.rectangle((25, 5, 34, 14), fill=140)
    draw.rectangle((40, 27, 69, 46), fill=140)
    im.save(path)
    result = recognize_grays(np.asarray(im), (100, 140), 2)
    p = Project(path, photo_sha256(path), im.size, im.size, calibration=Calibration(1, 1, "µm"))
    return apply_segmentation(p, *segment_samples(result, [(3, 5), (28, 6)], 5)), open_image(path).image


def test_touching_grays_become_distinct_editable_contours(specimen):
    p, im = specimen
    assert [g.category for g in p.grains] == ["灰度 100"] * 2 + ["灰度 140"] * 2
    assert not any(g.confirmed for g in p.grains)
    results = compute_results(p, im.size)
    assert results.analysis.summary.complete_count == 3
    assert results.analysis.summary.edge_count == 1
    assert results.metadata["pending_in_scope"] == 4
    assert results.metadata["included_count"] == 3
    assert results.metadata["area_fraction"] == pytest.approx(900 / 7000)
    assert results.metadata["volume_minus_area_pp"] == pytest.approx(
        100 * (results.metadata["total_modeled_volume_fraction"] - 900 / 7000))
    assert results.metadata["effective_area_mm2"] == pytest.approx(0.007)
    assert not p.grains[0].confirmed


def test_calibration_and_selection_do_not_modify_denominator_or_unselected_grains(specimen):
    p, im = specimen
    p.options = ResultOptions(("灰度 140",), False, (1, 1.5, 2))
    result = compute_results(p, im.size)
    assert len(result.grains) == 2 and len(p.grains) == 4
    assert result.analysis.summary.roi_area == 7000
    assert result.analysis.summary.target_area == 700
    assert result.metadata["model"]["shape"] == (0.5, 0.75, 1)
    p.grains[-1] = replace(p.grains[-1], confirmed=True, polygon=box(40, 27, 50, 47))
    p.options = replace(p.options, confirmed_only=True)
    final = compute_results(p, im.size)
    assert final.analysis.summary.target_area == 200
    assert final.metadata["included_count"] == 1 and final.metadata["pending_in_scope"] == 0
    assert not result.project.grains[-1].confirmed
    assert result.metadata["included_count"] == 2


def test_unscaled_sections_still_show_shape_and_never_create_physical_csd(specimen):
    p, im = specimen
    p.calibration = None
    result = compute_results(p, im.size)
    assert result.analysis.summary.unit == "px" and result.metadata["shape_report"]["n"] == 3
    assert not result.rows and "标定" in result.note
    destination = save_results(result, im)
    assert not (destination / "csd_curve.svg").exists()
    assert (destination / "axis_ratios.csv").exists()


def test_empty_range_and_edge_only_are_distinct(specimen):
    p, im = specimen
    p.options = ResultOptions(confirmed_only=True)
    with pytest.raises(ValueError, match="没有颗粒"):
        compute_results(p, im.size)
    p.grains[0] = replace(p.grains[0], confirmed=True)
    result = compute_results(p, im.size)
    assert not result.rows and "触边" in result.note and not result.metadata["shape_report"]
    assert result.analysis.summary.target_area == 100


def test_frequency_and_sampling_report_normalize_and_reproduce(specimen):
    p, im = specimen
    r = compute_results(p, im.size)
    report = r.metadata["shape_report"]
    assert len(report["candidates"]) == 5
    assert len(report["observed"]) == 25
    assert sum(report["observed"]) == pytest.approx(1)
    assert sum(c["wins"] for c in report["stability"]) == 256
    assert sum(c["fraction"] for c in report["stability"]) == pytest.approx(1)
    assert sum(c["n"] for c in r.metadata["size_groups"]) == 3
    for candidate in report["candidates"]:
        assert sum(candidate["frequency"]) == pytest.approx(1)
        s, i, long = candidate["axes"]
        assert 1 == s <= i <= long
        assert s / i == pytest.approx(candidate["s_i"])
        assert i / long == pytest.approx(candidate["i_l"])
    assert report == compute_results(p, im.size).metadata["shape_report"]


def test_fixed_edges_fit_only_the_observations_in_the_paper_table(specimen):
    p, im = specimen
    p.options = ResultOptions(edges=(0.001, 0.01, 0.02))
    result = compute_results(p, im.size)
    assert result.metadata["included_count"] == result.metadata["shape_report"]["n"] == 2
    assert result.metadata["excluded_above"] == 1
    assert result.metadata["area_fraction"] == pytest.approx(900 / 7000)


def test_saved_scope_and_edges_roundtrip_with_cli_table(specimen, tmp_path):
    p, im = specimen
    p.options = ResultOptions(("灰度 140",), False, (1, 2, 3), edges=(0.001, 0.015, 0.045))
    first = save_results(compute_results(p, im.size), im)
    assert first == default_directory(p.image_path)
    project_file = first / "project.pcproj"
    assert p == load_project(project_file)
    assert (first / "shape_stability.csv").is_file()
    assert (first / "axis_ratios.csv").is_file()
    paths = run_csd_job(project_file, tmp_path / "second")
    assert paths["table"].read_bytes() == (first / "csd_table.csv").read_bytes()
    with Image.open(first / "segmentation.png") as mask:
        assert mask.size == im.size
        assert mask.getpixel((16, 7)) == 0 and mask.getpixel((27, 7)) != 0
        assert np.count_nonzero(np.asarray(mask)) == 700
    with (first / "categories.csv").open(encoding="utf-8-sig") as stream:
        records = list(csv.DictReader(stream))
    assert len(records) == 2 and records[0]["review_confirmed"] == "False"


def test_relative_photo_remains_linked_when_the_working_directory_changes(specimen, tmp_path, monkeypatch):
    original, im = specimen
    monkeypatch.chdir(tmp_path)
    project = replace(original, image_path=Path(original.image_path.name))
    monkeypatch.chdir(tmp_path.parent)
    folder = save_results(compute_results(project, im.size), im)
    assert folder == default_directory(original.image_path)
    assert load_project(folder / "project.pcproj") == project


@pytest.mark.skipif(os.name != "nt", reason="Windows short paths")
def test_windows_short_directory_roundtrip_and_relocation(specimen, tmp_path):
    import ctypes

    original, im = specimen
    root = tmp_path / "Very long microscopy session name"
    root.mkdir()
    image = root / original.image_path.name
    shutil.copyfile(original.image_path, image)
    short = ctypes.create_unicode_buffer(32768)
    length = ctypes.windll.kernel32.GetShortPathNameW(str(root), short, len(short))
    assert 0 < length < len(short)
    alias = Path(short.value)
    if alias == root.resolve():
        pytest.skip("This volume has no short filename aliases.")
    project = replace(original, image_path=alias / image.name)
    baseline = compute_results(project, im.size)
    folder = save_results(baseline, im, alias / "results")
    record = folder / "project.pcproj"
    assert load_project(record) == project
    assert Path(json.loads(record.read_text(encoding="utf-8"))["image"]["path"]) == Path("..") / image.name
    assert default_directory(alias / image.name) == default_directory(image)
    relocated = tmp_path / "移动后"
    shutil.copytree(root, relocated)
    restored = load_project(relocated / "results" / record.name)
    assert restored.image_path == (relocated / image.name).resolve()
    assert photo_sha256(restored.image_path) == project.sha256
    assert compute_results(restored, im.size).rows == baseline.rows


def test_overwrite_keeps_notes_drops_stale_csd_and_preserves_raw(specimen):
    p, im = specimen
    first = save_results(compute_results(p, im.size), im)
    notes = first / "实验笔记.txt"
    notes.write_text("keep")
    p.calibration = None
    p.grains.pop()
    second = save_results(compute_results(p, im.size), im)
    assert first == second and notes.read_text() == "keep"
    assert not list(first.glob("csd_*")) and not (first / "observed_grains.csv").exists()
    assert len(load_project(first / "project.pcproj").grains) == 3
    assert photo_sha256(p.image_path) == p.sha256


def test_do_not_overwrite_foreign_artifacts_or_changed_original(specimen):
    p, im = specimen
    folder = default_directory(p.image_path)
    folder.mkdir()
    other = folder / "project.pcproj"
    other.write_text("foreign")
    with pytest.raises(ValueError, match="非本工程"):
        save_results(compute_results(p, im.size), im)
    assert other.read_text() == "foreign"
    p.image_path.write_bytes(b"changed")
    with pytest.raises(ValueError, match="已变化"):
        save_results(compute_results(p, im.size), im)


def test_failed_file_replacement_restores_entire_previous_set(specimen, monkeypatch):
    p, im = specimen
    folder = save_results(compute_results(p, im.size), im)
    before = {f.name: f.read_bytes() for f in folder.iterdir()}
    original = Path.replace

    def locked(path, dest):
        if path.name == "segmentation.png" and path.parent.name.startswith(".new-"):
            raise PermissionError("locked")
        return original(path, dest)

    monkeypatch.setattr(Path, "replace", locked)
    p.grains.pop()
    with pytest.raises(PermissionError):
        save_results(compute_results(p, im.size), im)
    assert before == {f.name: f.read_bytes() for f in folder.iterdir()}


def test_legacy_projects_do_not_silently_include_pending(specimen, tmp_path):
    p, im = specimen
    file = tmp_path / "legacy.pcproj"
    save_project(file, p)
    data = json.loads(file.read_text(encoding="utf8"))
    data["schema_version"] = 1
    del data["options"], data["segmentation"]
    for g in data["grains"]:
        del g["category"]
    file.write_text(json.dumps(data), encoding="utf8")
    restored = load_project(file)
    assert restored.options.confirmed_only and scoped_grains(restored) == ()
    assert restored.grains[0].category == "未分类"


@pytest.mark.parametrize("options", [
    {"axes": (1, 3, 2)}, {"axes": (1, 2, float("inf"))}, {"axes": (0, 1, 1)},
    {"categories": "wrong"}, {"bins": True}, {"confirmed_only": "no"}, {"edges": (0, 1, 1)},
])
def test_invalid_persisted_parameters_are_rejected(options):
    with pytest.raises(ValueError):
        ResultOptions(**options)


def test_element_masks_require_alignment_and_preserve_adjacent_labels(tmp_path):
    path = tmp_path / "Fe.png"
    image = Image.new("L", (50, 50))
    image.paste(3, (10, 10, 15, 25))
    image.paste(8, (15, 10, 20, 25))
    image.save(path)
    outlines, info = segment_maps([path], image.size, None, 1, by_value=True)
    assert info["files"][0]["sha256"] == photo_sha256(path)
    assert [k for k, _ in outlines] == ["Fe · 3", "Fe · 8"]
    assert [pixel_area(p, 50, 50) for _, p in outlines] == [75, 75]
    with pytest.raises(ValueError, match="同尺寸"):
        segment_maps([path], (30, 30), None, 1)
    with pytest.raises(ValueError, match="重叠"):
        segment_maps([path, path], image.size, None, 1)


def test_automatic_contrast_handles_dark_grains_and_holes():
    image = Image.new("L", (80, 80), 240)
    image.paste(10, (6, 6, 25, 30))
    image.paste(20, (40, 40, 60, 60))
    roi = Polygon(box(0, 0, 80, 80).points, (box(35, 35, 70, 70).points,))
    outlines, info = segment_photo(image, roi)
    assert info["method"] == "dark" and len(outlines) == 1
    with pytest.raises(ValueError):
        segment_photo(image, roi, SegmentationConfig("bright", 255))
    with pytest.raises(ValueError):
        segment_photo(Image.new("L", image.size), roi)


def test_auto_is_not_limited_to_preview_candidates():
    image = Image.new("L", (200, 200))
    for y in range(10, 170, 20):
        for x in range(10, 170, 20):
            image.paste(255, (x, y, x + 10, y + 10))
    outlines, _ = segment_photo(image, None)
    assert len(outlines) == 64


def test_streamed_components_match_four_connected_pixel_flood_fill():
    from petrocontour.core import _component_spans

    rng = np.random.default_rng(29569)
    for density in (0.0, 0.1, 0.4, 0.6, 0.8, 1.0):
        pixels = rng.random((61, 117)) < density
        expected = []
        remaining = set(zip(*np.nonzero(pixels)))
        while remaining:
            stack = [remaining.pop()]
            region = set()
            while stack:
                y, x = stack.pop()
                region.add((y, x))
                for point in ((y - 1, x), (y + 1, x), (y, x - 1), (y, x + 1)):
                    if point in remaining:
                        stack.append(point)
                        remaining.remove(point)
            expected.append(region)
        expected.sort(key=min)
        actual = _component_spans(pixels)
        assert [count for count, runs in actual] == list(map(len, expected))
        for region, (_, runs) in zip(expected, actual):
            assert runs == sorted(runs)
            assert region == {(y, x) for y, left, right in runs for x in range(left, right)}


def test_no_implicit_area_change_and_legacy_report_replays(tmp_path, monkeypatch):
    from petrocontour import segmentation

    image = Image.new("L", (60, 42))
    for x, y, size in [(2, 3, 8), (15, 3, 5), (31, 3, 5), (3, 22, 12)]:
        image.paste(220, (x, y, x + size, y + size))
    config = SegmentationConfig("bright", 100, 20, max_grains=3)
    outlines, settings = segment_photo(image, None)
    assert len(outlines) == 4 and settings["min_area_px"] == 20
    assert "excluded_by_capacity" not in settings
    monkeypatch.setattr(segmentation, "automatic_config", lambda *_: config)
    with pytest.raises(ValueError, match="未更改"):
        segment_photo(image, None)
    # Old projects must retain the recorded effective threshold and warning.
    outlines, settings = segment_photo(image, None, replace(config, min_area_px=26))
    settings.update(source="otsu", excluded_by_capacity=2, initial_min_area_px=20)
    del settings["retained_count"]
    assert [pixel_area(poly, *image.size) for _, poly in outlines] == [64, 144]
    assert settings["excluded_by_capacity"] == 2 and settings["initial_min_area_px"] == 20
    assert settings["min_area_px"] == 26
    photo = tmp_path / "dense.png"
    image.save(photo)
    p = apply_segmentation(Project(photo, image_size=image.size), outlines, settings)
    save_project(photo.with_suffix(".pcproj"), p)
    restored = load_project(photo.with_suffix(".pcproj"))
    result = compute_results(restored, image.size)
    assert "20 调至 26" in result.metadata["warnings"][0]
    assert result.metadata["input"]["segmentation"] == settings
    assert segment_photo(image, None, replace(config, min_area_px=26))[0] == outlines
    with pytest.raises(ValueError, match="未更改手动参数"):
        segment_photo(image, None, config)


def test_manual_area_is_applied_before_aggregate_span_limit():
    image = Image.new("L", (48, 300))
    for y in range(1, 230, 3):
        image.putpixel((10, y), 225)
    image.paste(225, (18, 249, 28, 265))
    config = SegmentationConfig("bright", 128, 20, max_spans=20)
    outlines, info = segment_photo(image, None, config)
    assert info["raw_spans"] > config.max_spans and len(outlines) == 1
    assert info["min_area_px"] == 20 and "excluded_by_capacity" not in info
    assert pixel_area(outlines[0][1], *image.size) == 160
    with pytest.raises(ValueError, match="相连"):
        segment_photo(image, None, replace(config, max_spans=4))
