"""Guard startup and image memory costs without machine-specific timing limits."""

import os
from pathlib import Path
import subprocess
import sys

import numpy as np
from PIL import Image
import pytest

from petrocontour.core import Calibration, Polygon, open_image
from petrocontour.gray_sampling import open_gray, recognize_grays


def test_fresh_desktop_defers_analysis_and_preserves_explicit_thread_setting(tmp_path):
    # The pytest process has already imported the numerical stack.
    path = tmp_path / "启动测试.tif"
    Image.new("RGB", (80, 50), (9, 78, 5)).save(path)
    script = """
import os, sys
from pathlib import Path
from petrocontour.cli import _configure_desktop
_configure_desktop()
assert os.environ["OPENBLAS_NUM_THREADS"] == "1"
os.environ["OPENBLAS_NUM_THREADS"] = "2"
_configure_desktop()
assert os.environ["OPENBLAS_NUM_THREADS"] == "2"
from PySide6.QtWidgets import QApplication
from petrocontour.ui import MainWindow
app = QApplication([])
w = MainWindow()
w.show()
app.processEvents()
assert w.sidebar.count() == 1 and w.target.isEnabled()
assert not {"numpy", "PIL.Image", "matplotlib", "openpyxl", "fontTools"} & sys.modules.keys()
assert w._open_photo(Path(sys.argv[1]))
assert w.sidebar.count() == 2 and w.analysis.summary.roi_area == 4000
assert "numpy" not in sys.modules
assert w._open_photo(Path(sys.argv[1]))
assert w.sidebar.count() == 2
w.close()
"""
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen")
    env.pop("OPENBLAS_NUM_THREADS", None)
    subprocess.run([sys.executable, "-c", script, str(path)], timeout=30, check=True,
                   env=env, cwd=Path(__file__).resolve().parents[1])


def test_installation_check_is_headless_and_exits(tmp_path):
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen")
    root = Path(__file__).resolve().parents[1]
    subprocess.run([sys.executable, str(root / "run_petrocontour.py"), "--check-install"],
                   timeout=30, check=True, env=env, cwd=tmp_path)
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("method,threshold", [
    ("dark", 0), ("bright", 255), ("warm", 67), ("dark", 90), ("bright", 99),
])
def test_binary_median_matches_original_at_edges_and_strip_seams(method, threshold):
    from PIL import ImageFilter
    from petrocontour.csd_segmentation import SegmentationConfig, _score, _threshold_roi

    rng = np.random.default_rng(357)
    image = Image.fromarray(rng.integers(0, 256, (521, 83, 3), dtype=np.uint8))
    reference = np.asarray(_score(image, method).filter(ImageFilter.MedianFilter(3)))
    expected = reference <= threshold if method == "dark" else reference >= threshold
    for x, y, w, h in [(0, 0, *image.size), (11, 2, 71, 518), (82, 520, 1, 1)]:
        valid = rng.random((h, w)) < 0.8
        masked = expected[y:y+h, x:x+w] & valid
        _threshold_roi(image, x, y, valid, SegmentationConfig(method, threshold, median_kernel=3))
        assert np.array_equal(valid, masked)


def test_review_cache_exact_unions_after_edit_status_scale_roi_and_undo(monkeypatch):
    from dataclasses import replace
    from petrocontour import core

    def box(left, right):
        return ((left, 1), (right, 1), (right, 11), (left, 11))

    a = core.Grain("A", Polygon(box(1, 11), [((2, 2), (4, 2), (4, 4), (2, 4))]), False)
    b = core.Grain("B", Polygon(box(7, 15)))
    moved = replace(b, polygon=Polygon.from_parts([Polygon(box(5, 8)), Polygon(box(12, 16))]))
    cache = core.ReviewCache()
    old = cache.measure_all([a, b], (20, 16), None, None)
    assert old.summary.target_area == 136
    calls = []
    original = core._measure

    def counted(key, *args):
        calls.append(key)
        return original(key, *args)

    with monkeypatch.context() as patch:
        patch.setattr(core, "_measure", counted)
        assert cache.measure_all([replace(a, confirmed=True), b], (20, 16), None, None) is old
        changed = cache.measure_all([a, moved], (20, 16), None, None)
        assert calls == ["B"] and changed.summary.target_area == 136
    for grains, roi, calibration in [
        ([a, moved], None, None), ([a, b], None, None), ([b, a], None, None),
        ([b, replace(a, confirmed=True)], None, None), ([a, b], Polygon(box(4, 13)), None),
        ([a, b], Polygon(box(4, 13)), Calibration(2, 3)), ([moved], None, None), ([], None, None),
    ]:
        expected = core.analyze(20, 16, grains, roi, calibration)
        assert core.analyze(20, 16, grains, roi, calibration, cache=cache) == expected
        all_grains = [replace(g, confirmed=True) for g in grains]
        assert cache.measure_all(grains, (20, 16), roi, calibration) == core.analyze(20, 16, all_grains, roi, calibration)
    assert cache._bytes == 0 and not cache._entries


def test_review_cache_limit_can_fall_back_without_losing_any_pixels():
    from petrocontour.core import Grain, ReviewCache, analyze

    grains = [Grain(str(i), Polygon(((i, 4), (i + 10, 4), (i + 10, 9), (i, 9)))) for i in range(20)]
    cache = ReviewCache()
    cache.limit = 51
    for width in (60, 20, 12):
        for _ in range(2):
            assert analyze(width, 20, grains, cache=cache) == analyze(width, 20, grains)
            assert cache._bytes <= cache.limit


def test_empty_and_pending_projects_do_not_allocate_frame_masks(monkeypatch):
    from petrocontour.core import Grain, analyze

    def forbidden(*args, **kwargs):
        pytest.fail("Frame-sized masks must not be allocated for an empty full-frame calculation")

    with monkeypatch.context() as patch:
        for name in ("zeros", "ones", "zeros_like", "ones_like"):
            patch.setattr(np, name, forbidden)
        empty = analyze(5690, 10086, [])
        pending = analyze(5690, 10086, [Grain("A", Polygon(((0, 0), (4, 1), (1, 9))), False)])
    assert empty.summary.roi_area == pending.summary.roi_area == 5690 * 10086
    assert pending.summary.pending_count == 1 and pending.summary.target_area == 0


def test_rgb_frame_loads_once_and_releases_source_file(tmp_path, monkeypatch):
    path = tmp_path / "断开原图.tif"
    Image.new("RGB", (37, 21), (117, 52, 0)).save(path)

    def reject_copy(*args, **kwargs):
        pytest.fail("Unexpected full-frame copy")

    monkeypatch.setattr(Image.Image, "copy", reject_copy)
    monkeypatch.setattr(Image.Image, "convert", reject_copy)
    photo = open_image(path)
    path.rename(tmp_path / "moved.tif")
    assert photo.source_mode == "RGB" and photo.image.getpixel((36, 20)) == (117, 52, 0)


@pytest.mark.parametrize("mode", ["L", "RGB", "RGBA"])
@pytest.mark.parametrize("width", [1023, 1024])
def test_qimage_strips_survive_alignment_and_source_release(mode, width):
    from petrocontour.canvas import _pil_to_qimage

    source = Image.new(mode, (width, 1029), 0)
    value = {"L": 61, "RGB": (13, 73, 17), "RGBA": (9, 127, 190, 73)}[mode]
    for y in (0, 127, 128, 1028):
        source.putpixel((width - 1, y), value)
    expected = source.convert("RGBA").getpixel((width - 1, 0))
    result = _pil_to_qimage(source)
    source.close()
    for y in (0, 127, 128, 1028):
        assert result.pixelColor(width - 1, y).getRgb() == expected
        assert result.pixelColor(0, y).red() == 0


def test_8bit_lookup_equals_float_matching_over_blocks_with_holes():
    rng = np.random.default_rng(85)
    pixels = rng.integers(0, 256, (330, 973), dtype=np.uint8)
    roi = Polygon(((5, 1), (962, 2), (951, 325), (1, 321)), [((10, 20), (400, 25), (300, 220))])
    args = ([135, 65, 95, 0.5, 250.5, 65], 15)
    a = recognize_grays(pixels, *args, roi=roi, min_area_px=3)
    b = recognize_grays(pixels.astype(float), *args, roi=roi, min_area_px=3)
    assert a.class_counts == b.class_counts and a.class_counts[-1] == 0
    np.testing.assert_array_equal(a.class_map, b.class_map)
    np.testing.assert_array_equal(a.mask, b.mask)


def test_p02_full_resolution_regression():
    import hashlib

    from petrocontour.analysis_session import compute_results
    from petrocontour.project import Project, photo_sha256
    from petrocontour.segmentation import apply_segmentation, segment_photo

    path = os.getenv("PETROCONTOUR_P02_TIFF")
    if not path:
        pytest.skip("Set PETROCONTOUR_P02_TIFF to the private P02 SEM fixture.")
    source = Path(path)
    assert photo_sha256(source) == "5450b65f488e12be61f5566389dfab6c1a0bf9fd70bbb61471367357de5d0585"
    photo = open_image(source)
    assert photo.image.size == (2048, 1536)
    levels = recognize_grays(open_gray(path), [75, 124, 78], 8)
    assert levels.class_counts == (296008, 226282, 321067)
    roi = Polygon(((0, 0), (2048, 0), (2048, 1393), (0, 1393)))
    scale = Calibration.from_segment((60, 1482), (136, 1482), 100, "µm")
    p = apply_segmentation(Project(source, roi=roi, calibration=scale), *segment_photo(photo.image, roi))
    assert p.segmentation["threshold"] == 99 and len(p.grains) == 2101
    # Pin every ordered exterior and hole from v0.2.5, not just the count.
    assert hashlib.sha256(repr(p.grains).encode()).hexdigest() == (
        "3ff5fd8279fff1a3fb91a623558d689d96deed4ee037e1962c77a3f716ff4919"
    )
    result = compute_results(p, photo.image.size)
    assert result.analysis.summary.complete_count == 1967 and result.analysis.summary.edge_count == 134
    assert [r["observed_count"] for r in result.rows] == [185, 698, 526, 331, 160, 53, 13, 1]
    assert result.analysis.summary.area_fraction == pytest.approx(0.2756629828831658)
