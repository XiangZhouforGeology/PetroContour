"""Pixel-exact editing of reviewed grain outlines."""

from __future__ import annotations

from collections import deque
import math
from operator import index
from typing import Iterable

import numpy as np

from .core import Point, Polygon, _component_spans, _mask, _trace_spans


def _dimensions(width: int, height: int) -> None:
    if width <= 0 or height <= 0:
        raise ValueError("图像尺寸须为正数。")


def _translate(polygon: Polygon, x: int, y: int) -> Polygon:
    def shifted(ring):
        return [(px + x, py + y) for px, py in ring]

    return Polygon(shifted(polygon.points), [shifted(hole) for hole in polygon.holes])


def _polygons(mask: np.ndarray, x: int, y: int) -> tuple[Polygon, ...]:
    return tuple(_translate(_trace_spans(spans, 1.0, 1.0), x, y)
                 for _, spans in _component_spans(mask))


def pixel_area(polygon: Polygon, width: int, height: int) -> int:
    """Count source pixel centers in an outline, excluding holes."""
    _dimensions(width, height)
    return int(np.count_nonzero(_mask(polygon, width, height)[2]))


def _union_window(polygons: Iterable[Polygon], width: int, height: int):
    rasters = [_mask(polygon, width, height) for polygon in polygons]
    if len(rasters) < 2:
        raise ValueError("至少选择两个颗粒才能合并。")
    if any(not mask.any() for _, _, mask in rasters):
        raise ValueError("所选颗粒之一在当前图像内没有可用像素。")
    x = min(left for left, _, _ in rasters)
    y = min(top for _, top, _ in rasters)
    right = max(left + mask.shape[1] for left, _, mask in rasters)
    bottom = max(top + mask.shape[0] for _, top, mask in rasters)
    merged = np.zeros((bottom - y, right - x), dtype=np.bool_)
    for left, top, mask in rasters:
        merged[top - y:top - y + mask.shape[0], left - x:left - x + mask.shape[1]] |= mask
    return x, y, merged


def _allowed_window(roi: Polygon, x: int, y: int, shape: tuple[int, int], width: int, height: int):
    roi_x, roi_y, raster = _mask(roi, width, height)
    allowed = np.zeros(shape, dtype=np.bool_)
    left, top = max(x, roi_x), max(y, roi_y)
    right = min(x + shape[1], roi_x + raster.shape[1])
    bottom = min(y + shape[0], roi_y + raster.shape[0])
    if left < right and top < bottom:
        allowed[top - y:bottom - y, left - x:right - x] = raster[
            top - roi_y:bottom - roi_y, left - roi_x:right - roi_x,
        ]
    return allowed


def _pad_window(x, y, mask, padding, width, height):
    left, top = max(x - padding, 0), max(y - padding, 0)
    right = min(x + mask.shape[1] + padding, width)
    bottom = min(y + mask.shape[0] + padding, height)
    return left, top, np.pad(mask, ((y - top, bottom - y - mask.shape[0]),
                                   (x - left, right - x - mask.shape[1])))


def _nearest_bridge(mask, allowed, components, maximum):
    """Return missing pixel indices on the shortest permitted four-connected bridge."""
    height, width = mask.shape
    owners = np.zeros(mask.shape, dtype=np.int32)
    for label, (_, spans) in enumerate(components, 1):
        for y, left, right in spans:
            owners[y, left:right] = label

    free = allowed & ~mask
    frontier = np.zeros_like(mask)
    frontier[1:] |= free[:-1]
    frontier[:-1] |= free[1:]
    frontier[:, 1:] |= free[:, :-1]
    frontier[:, :-1] |= free[:, 1:]
    pending = deque(np.flatnonzero(frontier & mask).tolist())
    allowed = allowed.ravel()
    owners = owners.ravel()
    distances = np.zeros_like(owners)
    parents = np.full_like(owners, -1)
    best = None
    best_distance = maximum + 1
    while pending:
        current = pending.popleft()
        y, x = divmod(current, width)
        distance = int(distances[current])
        if distance >= best_distance:
            break
        neighbors = ((current - 1, x > 0), (current + 1, x + 1 < width),
                     (current - width, y > 0), (current + width, y + 1 < height))
        for neighbor, in_frame in neighbors:
            if not in_frame or not allowed[neighbor]:
                continue
            if owners[neighbor]:
                total = distance + int(distances[neighbor])
                if owners[neighbor] != owners[current] and total < best_distance:
                    best_distance = total
                    best = current, neighbor
            elif distance < maximum:
                owners[neighbor] = owners[current]
                distances[neighbor] = distance + 1
                parents[neighbor] = current
                pending.append(neighbor)
    if best is None:
        return ()
    bridge = []
    for position in best:
        while parents[position] >= 0:
            bridge.append(position)
            position = parents[position]
    return bridge


def split_grain(
    polygon: Polygon, start: Point, end: Point, width: int, height: int, gap: float = 0,
) -> tuple[Polygon, ...]:
    """Partition a grain by the straight line through two image-edge coordinates.

    Foreground ownership is assigned by pixel centers. Gap is the width of the
    half-open discarded band in source pixels. At zero gap, exact line centers
    are assigned to the nonnegative side. Components retain raster order.
    """
    _dimensions(width, height)
    if not math.isfinite(gap) or gap < 0:
        raise ValueError("拆分间隙须为非负有限像素宽度。")
    if not all(map(math.isfinite, (*start, *end))):
        raise ValueError("请为拆分线选择两个不同的有限坐标。")
    x, y, raster = _mask(polygon, width, height)
    if not raster.any():
        raise ValueError("颗粒在当前图像内没有可拆分像素。")
    start_x, start_y = start
    dx, dy = end[0] - start_x, end[1] - start_y
    length = math.hypot(dx, dy)
    if not math.isfinite(length) or length <= 0:
        raise ValueError("请为拆分线选择两个不同的有限坐标。")
    normal_y = dx / length * (np.arange(y, y + raster.shape[0], dtype=float) + 0.5 - start_y)
    normal_x = dy / length * (np.arange(x, x + raster.shape[1], dtype=float) + 0.5 - start_x)
    first = raster & (normal_y[:, None] < normal_x[None, :] - gap / 2)
    second = raster & (normal_y[:, None] >= normal_x[None, :] + gap / 2)
    if not first.any() or not second.any():
        raise ValueError("拆分线须穿过颗粒并在两侧留下像素。")
    return (*_polygons(first, x, y), *_polygons(second, x, y))


def merge_grains(
    polygons: Iterable[Polygon], width: int, height: int, max_gap: int = 0,
    roi: Polygon | None = None, *, exclude: Iterable[Polygon] = (),
) -> Polygon:
    """Merge exact union pixels, adding only explicitly permitted nearest bridges.

    Max gap is the maximum number of missing pixels per bridge. A positive
    setting permits four-connected shortest paths through the allowed ROI only.
    Excluded outlines block new bridge pixels while retaining the selected union.
    """
    _dimensions(width, height)
    try:
        maximum = index(max_gap)
    except TypeError:
        raise ValueError("合并间隙须为非负整数像素数。") from None
    if maximum < 0 or isinstance(max_gap, bool):
        raise ValueError("合并间隙须为非负整数像素数。")
    x, y, union = _union_window(polygons, width, height)
    if maximum:
        x, y, union = _pad_window(x, y, union, maximum, width, height)
    allowed = np.ones_like(union) if roi is None else _allowed_window(roi, x, y, union.shape, width, height)
    if np.any(union & ~allowed):
        raise ValueError("所选颗粒包含有效分析区外的像素。")
    for barrier in exclude:
        allowed &= union | ~_allowed_window(barrier, x, y, union.shape, width, height)
    components = _component_spans(union)
    while len(components) > 1:
        if not maximum:
            raise ValueError("所选像素并集不相连。请选择相接或重叠的颗粒。")
        bridge = _nearest_bridge(union, allowed, components, maximum)
        if not bridge:
            raise ValueError("所选颗粒在允许的间隙内无法连接，请检查有效分析区和间隙。")
        union.ravel()[bridge] = True
        components = _component_spans(union)
    return _translate(_trace_spans(components[0][1], 1.0, 1.0), x, y)


def _edges(ring):
    return tuple(zip(ring, (*ring[1:], ring[0])))


def _side(a, b, p):
    return (b[0] - a[0]) * (p[1] - a[1]) - (b[1] - a[1]) * (p[0] - a[0])


def _on_segment(a, b, p):
    return (_side(a, b, p) == 0 and min(a[0], b[0]) <= p[0] <= max(a[0], b[0])
            and min(a[1], b[1]) <= p[1] <= max(a[1], b[1]))


def _segments_meet(a, b, c, d):
    if any(_on_segment(start, end, point) for start, end, point in (
        (a, b, c), (a, b, d), (c, d, a), (c, d, b),
    )):
        return True
    ab_c, ab_d = _side(a, b, c), _side(a, b, d)
    cd_a, cd_b = _side(c, d, a), _side(c, d, b)
    return (ab_c * ab_d < 0) and (cd_a * cd_b < 0)


def _contains_point(ring, point):
    x, y = point
    inside = False
    for a, b in _edges(ring):
        if _on_segment(a, b, point):
            return False
        if (a[1] > y) != (b[1] > y):
            intersection = a[0] + (y - a[1]) * (b[0] - a[0]) / (b[1] - a[1])
            inside ^= x < intersection
    return inside


def _boundary_contact(left, right):
    right_edges = _edges(right)
    return any(_segments_meet(a, b, c, d) for a, b in _edges(left) for c, d in right_edges)


def add_hole(
    polygon: Polygon, ring: Iterable[Point] | Polygon, width: int, height: int,
) -> Polygon:
    """Add a strictly enclosed, simple hole while preserving all other rings."""
    _dimensions(width, height)
    if isinstance(ring, Polygon) and ring.holes:
        raise ValueError("单个孔洞轮廓不能包含其他环。")
    contour = Polygon(ring.points if isinstance(ring, Polygon) else tuple(ring)).points
    if contour[0] == contour[-1]:
        contour = contour[:-1]
    segments = _edges(contour)
    if len(contour) != len(set(contour)) or any(
        _segments_meet(a, b, c, d)
        for second, (c, d) in enumerate(segments)
        for first, (a, b) in enumerate(segments[:second - 1] if second > 1 else ())
        if (first, second) != (0, len(segments) - 1)
    ):
        raise ValueError("孔洞轮廓不能自交或包含重复顶点。")
    if not _contains_point(polygon.points, contour[0]) or _boundary_contact(polygon.points, contour):
        raise ValueError("孔洞须完全位于颗粒外轮廓内部。")
    if any(_boundary_contact(hole, contour) or _contains_point(hole, contour[0]) or
           _contains_point(contour, hole[0]) for hole in polygon.holes):
        raise ValueError("新孔洞不能与已有孔洞重叠、接触或互相包含。")

    x, y, removed = _mask(Polygon(contour), width, height)
    if not removed.any():
        raise ValueError("孔洞在当前图像内没有可移除像素。")
    h, w = removed.shape
    original = _allowed_window(polygon, x - 1, y - 1, (h + 2, w + 2), width, height)
    interior = (original[1:-1, 1:-1] & original[:-2, 1:-1] & original[2:, 1:-1] &
                original[1:-1, :-2] & original[1:-1, 2:])
    if np.any(removed & ~interior):
        raise ValueError("孔洞像素须与已有孔洞和边界留出完整的像素间隔。")
    return Polygon(polygon.points, (*polygon.holes, contour))


def remove_hole(polygon: Polygon, hole_index: int) -> Polygon:
    """Remove one hole by zero-based index while preserving the outer ring."""
    try:
        selected = index(hole_index)
    except TypeError:
        raise ValueError("请选择要去除的孔洞。") from None
    if isinstance(hole_index, bool) or not 0 <= selected < len(polygon.holes):
        raise ValueError("请选择要去除的有效孔洞。")
    return Polygon(polygon.points, polygon.holes[:selected] + polygon.holes[selected + 1:])
