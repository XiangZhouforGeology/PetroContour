"""Capacity, numerical equivalence and overlap regressions for the large-image pipeline."""

from dataclasses import replace

import numpy as np
import pytest

from petrocontour import raster
from petrocontour.core import (
    Calibration, Grain, Polygon, ReviewCache, _component_spans, _mask, _trace_spans, analyze,
)
from petrocontour.progress import Cancelled, listening
from petrocontour.review_delta import update_one
from petrocontour.segmentation import trace_categories


def box(left, top, right, bottom):
    return ((left, top), (right, top), (right, bottom), (left, bottom))


def test_over_twenty_thousand_equal_grains_keep_every_tie():
    data = np.zeros((290, 290), dtype=bool)
    data[::2, ::2] = True
    outlines = trace_categories([("pl", data)])
    assert len(outlines) == 145**2 > 20_000
    assert len(outlines.pixels) == len(outlines)
    assert outlines[-1][1].points == box(288, 288, 289, 289)
    with pytest.raises(ValueError, match="容量"):
        trace_categories([("pl", data)], grain_limit=500)


def test_large_editable_svg_survives_old_count_boundary():
    from petrocontour.outline_export import contour_svg
    from petrocontour.vector_input import read_vectors

    size = 330, 330
    grains = [Grain(str(i), Polygon(box(2*(i%160), 2*(i//160), 2*(i%160)+1, 2*(i//160)+1)))
              for i in range(20001)]
    vectors = read_vectors(contour_svg(grains, size))
    assert vectors.items == tuple((g.category, g.polygon) for g in grains)


@pytest.mark.parametrize("fallback", [True, False])
def test_order_holes_footprint_and_limits_match_reference(monkeypatch, fallback):
    if fallback:
        monkeypatch.setattr(raster, "accelerator", None)
    elif raster.accelerator is None:
        pytest.skip("Optional C++ extension not built")
    rng = np.random.default_rng(81034)
    bits = 1 << np.arange(9).reshape(3, 3)
    cases = [i & bits != 0 for i in range(512)]
    cases += [rng.random((18, 23)) > t for t in np.linspace(.01, .99, 25)]
    for pixels in cases:
        outlines = raster.Contours()
        outlines.add_layer("opx", pixels, 1)
        reference = _component_spans(pixels)
        assert len(reference) == len(outlines)
        for (n, runs), (_, shape) in zip(reference, outlines):
            assert _trace_spans(runs, 1., 1.) == shape
            x, y, mask = _mask(shape, *pixels.shape[::-1])
            owner, rx, ry, saved = outlines.pixels[id(shape)]
            assert owner is shape and (x, y) == (rx, ry)
            assert not saved.flags.writeable
            assert n == saved.sum() and np.array_equal(mask, saved)


def test_memory_budget_limits_reuse_only(monkeypatch):
    monkeypatch.setattr(raster.Contours, "limit", 5)
    data = np.ones((33, 33), dtype=bool)
    data[2::3, :] = data[:, 2::3] = False
    outlines = trace_categories([("phase", data)], minimum=2, maximum=4)
    assert len(outlines) == 121 and len(outlines.pixels) == 1
    cache = ReviewCache()
    cache.seed(outlines)
    grains = [Grain(str(i), poly, False) for i, (_, poly) in enumerate(outlines)]
    assert cache.measure_all(grains, (33, 33), None, None) == analyze(33, 33, grains, include_pending=True)
    assert not cache._source


@pytest.mark.parametrize("scale", [None, Calibration(.113, .857, "µm")])
def test_batched_and_restored_measurements_equal_independent_per_polygon_fill(scale):
    data = np.zeros((246, 246), dtype=bool)
    for i in range(24):
        for j in range(24):
            x, y = 1+10*i, 1+10*j
            data[y:y+7, x:x+8] = True
            data[y:y+2+i%3, x:x+2+j%3] = False
            if i % 4 == 0:
                data[y+5, x+5] = False
    outlines = trace_categories([("cpx", data)])
    grains = [Grain(str(i), p, False) for i, (_, p) in enumerate(outlines)]
    assert len(grains) == 576
    size = data.shape[::-1]
    expected = analyze(*size, grains, calibration=scale, include_pending=True)
    cache = ReviewCache()
    cache.seed(outlines)
    assert cache.measure_all(grains, size, None, scale) == expected
    assert ReviewCache().measure_all(grains, size, None, scale) == expected
    assert cache.fork().measure_all(grains[:5], size, None, scale) == analyze(
        *size, grains[:5], calibration=scale, include_pending=True)
    assert cache.measure_all(grains, size, None, scale) is cache._all[1]
    assert len(cache._entries) == 576


def test_native_reload_rejects_nonorthogonal_fractional_or_oversized_input():
    native = pytest.importorskip("petrocontour._raster")
    assert native.orthogonal(box(2, 4, 9, 12), 20, 20, 56) == (2, 4, 7, bytes([1])*56)
    assert native.orthogonal(box(2, 4, 9, 12), 20, 20, 55) is None
    assert native.orthogonal(box(2.25, 4, 9, 12), 20, 20, 56) is None
    assert native.orthogonal(((1, 2), (2, 5), (3, 2)), 20, 20, 56) is None
    assert native.orthogonal(box(-1, 2, 5, 8), 20, 20, 56) is None
    assert native.orthogonal(((2, 4), (3, 5), (4,)), 20, 20, 56) is None


def test_progress_can_cancel_and_does_not_leak_to_next_job():
    def cancel(*_):
        raise Cancelled

    with pytest.raises(Cancelled), listening(cancel):
        trace_categories([("phase", np.eye(100, dtype=bool))])
    assert len(trace_categories([("phase", np.eye(4, dtype=bool))])) == 4


def test_translate_preserves_diagonal_pixel_contact_but_new_crossings_are_invalid():
    from petrocontour.review_geometry import edit_ring

    data = np.array([[1, 1, 1], [1, 0, 1], [1, 1, 0]], dtype=bool)
    shape = trace_categories([("phase", data)])[0][1]
    assert len(set(shape.points)) < len(shape.points)
    moved = edit_ring(shape, 0, [(x+1, y+1) for x, y in shape.points], 7, 7)
    assert np.array_equal(_mask(moved, 7, 7)[2], data)
    with pytest.raises(ValueError, match="自交"):
        edit_ring(Polygon(box(0, 0, 4, 4)), 0, [(0, 0), (4, 4), (4, 0), (0, 4)], 7, 7)


@pytest.mark.parametrize("roi", [None, Polygon(((1, 1), (31, 3), (38, 25), (3, 27)), [box(9, 7, 11, 12)])])
@pytest.mark.parametrize("scale", [None, Calibration(.39, .173, "mm")])
def test_incremental_union_matches_full_analysis_including_overlapping_neighbors(roi, scale):
    size = 40, 30
    grains = [
        Grain("1", Polygon(box(3, 4, 13, 13)), False),
        Grain("2", Polygon(box(8, 6, 20, 16), [box(13, 8, 16, 12)])),
        Grain("3", Polygon(box(10, 9, 22, 20)), False),
        Grain("4", Polygon(box(14, 3, 24, 13), islands=(Polygon(box(3, 6, 5, 9)),))),
    ]
    cache = ReviewCache()
    measured = cache.measure_all(grains, size, roi, scale)
    confirmed = analyze(*size, grains, roi, scale, cache=cache)
    saved = list(measured.measurements)
    original = measured
    for i, shift in enumerate([0, 5, -3, 1, 0, 8, 0, 0, 2, 0] * 4):
        i %= len(grains)
        before = grains[i]
        updated = Polygon(box(4+shift, 2+i, 17+shift, 10+i)) if shift else before.polygon
        grains[i] = replace(before, confirmed=not before.confirmed, polygon=updated)
        measured, confirmed = update_one(cache, grains, i, before, size, roi, scale,
                                         measured, confirmed, lambda *_: grains)
        assert measured == analyze(*size, grains, roi, scale, include_pending=True)
        assert confirmed == analyze(*size, grains, roi, scale)
        assert cache.measure_all(grains, size, roi, scale) == measured
    assert original.measurements == saved
    # Missing neighbours must trigger a safe rebuild without partially mutating the cache.
    cache._entries.pop("2")
    previous = cache._all
    assert update_one(cache, grains, 0, grains[0], size, roi, scale, measured, confirmed, lambda *_: grains) is None
    assert cache._all is previous
