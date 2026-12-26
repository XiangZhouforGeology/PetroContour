"""Update a single reviewed grain without remeasuring unrelated contours.

The union difference is the change in coverage exclusive to the edited grain.
Subtract other masks locally, once for all grains and once for confirmed ones.
If a required footprint is unavailable, leave the cache untouched and request a
full recomputation. Persistent exports continue to use the full analysis path.
"""

from dataclasses import replace
import math

from .core import (
    Calibration, Measurement, _Footprint, _fill, _mask, _measure, _touches_image_boundary,
    _touches_roi_boundary,
)


def _local_footprint(grain, size, roi, spacing):
    import numpy as np

    x, y, mask = _mask(grain.polygon, *size)
    h, w = mask.shape
    total = count = int(np.count_nonzero(mask))
    if not count:
        return None
    if roi is None:
        edge = _touches_image_boundary(mask, x, y, *size)
    else:
        # A one-pixel halo suffices for the four-neighbour ROI edge rule.
        valid = np.zeros((h + 2, w + 2), dtype=bool)
        for part in roi.parts:
            inside = _fill(part.points, x-1, y-1, w+2, h+2)
            for hole in part.holes:
                inside &= ~_fill(hole, x-1, y-1, w+2, h+2)
            valid |= inside
        mask &= valid[1:-1, 1:-1]
        count = int(np.count_nonzero(mask))
        if not count:
            return None
        edge = (count < total or _touches_image_boundary(mask, x, y, *size)
                or _touches_roi_boundary(mask, 1, 1, valid))
    measured = _measure(grain.id, mask, x, y, count, spacing.x_per_pixel, spacing.y_per_pixel, edge)
    return _Footprint(grain.polygon, measured, np.s_[y:y+h, x:x+w], mask.copy(),
                      Measurement(grain.id, "pending"), replace(measured, status="pending"))


def _exclusive(entry, neighbors, entries):
    import numpy as np

    sy, sx = entry.cropped
    all_mask = entry.mask.copy()
    confirmed = entry.mask.copy()
    for g in neighbors(sx.start, sy.start, sx.stop, sy.stop):
        if g.id == entry.measurement.grain_id:
            continue
        other = entries.get(g.id)
        if other is None or other.polygon is not g.polygon:
            return None
        oy, ox = other.cropped
        left, right = max(sx.start, ox.start), min(sx.stop, ox.stop)
        top, bottom = max(sy.start, oy.start), min(sy.stop, oy.stop)
        if left >= right or top >= bottom:
            continue
        part = np.s_[top-sy.start:bottom-sy.start, left-sx.start:right-sx.start]
        uncovered = ~other.mask[top-oy.start:bottom-oy.start, left-ox.start:right-ox.start]
        all_mask[part] &= uncovered
        if g.confirmed:
            confirmed[part] &= uncovered
    return int(np.count_nonzero(all_mask)), int(np.count_nonzero(confirmed))


def _patch(analysis, position, row, delta, pixel_area):
    old = analysis.measurements[position]
    if old == row and delta == 0:
        return analysis
    summary = analysis.summary
    target = round(summary.target_area / pixel_area) + delta
    valid = round(summary.roi_area / pixel_area)
    counts = {}
    if row.status != old.status:
        for key, change in ((old.status, -1), (row.status, 1)):
            name = key + "_count"
            counts[name] = getattr(summary, name) + change
    rows = analysis.measurements.copy()
    rows[position] = row
    return replace(analysis, measurements=rows, summary=replace(
        summary, target_area=target * pixel_area, area_fraction=target / valid, **counts))


def update_one(cache, grains, position, before, size, roi, calibration, measured, confirmed, neighbors):
    """Return two independent immutable snapshots, or None to request full analysis."""
    after = grains[position]
    if (measured is None or confirmed is None or len(measured.measurements) != len(grains)
            or len(confirmed.measurements) != len(grains) or before.id != after.id
            or cache._context != (*size, roi, calibration)):
        return None
    old = cache._entries.get(before.id)
    if (old is None or old.polygon is not before.polygon or old.measurement != measured.measurements[position]
            or (old.measurement if before.confirmed else old.pending) != confirmed.measurements[position]):
        return None
    spacing = calibration or Calibration(1., 1., "px")
    area = spacing.x_per_pixel * spacing.y_per_pixel
    if not (0 < area and math.isfinite(measured.summary.roi_area) and measured.summary.roi_area > 0):
        return None
    new = old if before.polygon is after.polygon else _local_footprint(after, size, roi, spacing)
    if new is None or cache._bytes - old.mask.nbytes + new.mask.nbytes > cache.limit:
        return None
    left = _exclusive(old, neighbors, cache._entries)
    right = left if new is old else _exclusive(new, neighbors, cache._entries)
    if left is None or right is None:
        return None
    measured = _patch(measured, position, new.measurement, right[0] - left[0], area)
    delta = (right[1] if after.confirmed else 0) - (left[1] if before.confirmed else 0)
    confirmed = _patch(confirmed, position, new.measurement if after.confirmed else new.pending, delta, area)
    cache._bytes += new.mask.nbytes - old.mask.nbytes
    cache._entries[before.id] = new
    cache._all = tuple(grains), measured
    return measured, confirmed


def _contribution(changed, entries, neighbors, affected):
    """Union of this cohort minus unchanged neighbours in two inclusion modes.

    Count each changed mask against the unchanged scene and the previously
    visited changed masks, so even mutually overlapping fragments count once.
    """
    seen = []
    target = confirmed = 0

    def candidates(*rect):
        yield from (g for g in neighbors(*rect) if g.id not in affected)
        yield from seen

    for grain in changed.values():
        entry = entries.get(grain.id)
        if not entry or entry.polygon is not grain.polygon:
            return None
        counts = _exclusive(entry, candidates, entries)
        if counts is None:
            return None
        target += counts[0]
        if grain.confirmed:
            confirmed += counts[1]
        seen.append(grain)
    return target, confirmed


def _patch_collection(analysis, rank, updated, old, new, added, difference, pixel_area, *, include_pending):
    changes = {}

    def count(row, change):
        name = row.status + "_count"
        changes[name] = changes.get(name, getattr(analysis.summary, name)) + change

    rows = analysis.measurements.copy()
    for i in sorted((rank[key] for key in old), reverse=True):
        count(rows.pop(i), -1)
    for key, g in new.items():  # ordered by destination position
        entry = added[key]
        row = entry.measurement if include_pending or g.confirmed else entry.pending
        rows.insert(updated[key], row)
        count(row, 1)
    s = analysis.summary
    total = round(s.target_area/pixel_area) + difference
    summary = replace(s, target_area=total*pixel_area, area_fraction=total/round(s.roi_area/pixel_area), **changes)
    return replace(analysis, measurements=rows, summary=summary)


def update_collection(cache, grains, rank, updated, old, new, size, roi, calibration, measured, confirmed, neighbors):
    """Recompute a split, merge, redraw or deletion in the existing coordinate system."""
    from collections import ChainMap

    spacing = calibration or Calibration(1., 1., "px")
    area = spacing.x_per_pixel * spacing.y_per_pixel
    if (cache._context != (*size, roi, calibration) or len(measured.measurements) != len(rank)
            or len(confirmed.measurements) != len(rank) or area <= 0 or not math.isfinite(measured.summary.roi_area)
            or measured.summary.roi_area <= 0):
        return None
    affected = old.keys() | new.keys()
    left = _contribution(old, cache._entries, neighbors, affected)
    if left is None:
        return None
    used = cache._bytes - sum(cache._entries[k].mask.nbytes for k in old)
    added = {}
    for key, grain in new.items():
        entry = cache._entries.get(key)
        if entry is None or grain.polygon is not entry.polygon:
            entry = _local_footprint(grain, size, roi, spacing)
        if entry is None:
            return None
        added[key] = entry
        used += entry.mask.nbytes
        if used > cache.limit:
            return None
    right = _contribution(new, ChainMap(added, cache._entries), neighbors, affected)
    if right is None:
        return None
    both = tuple(_patch_collection(snapshot, rank, updated, old, new, added, delta, area, include_pending=include)
                 for snapshot, include, delta in ((measured, True, right[0]-left[0]),
                                                  (confirmed, False, right[1]-left[1])))
    for key in old:
        del cache._entries[key]
    cache._entries.update(added)
    cache._bytes = used
    cache._all = tuple(grains), both[0]
    return both
