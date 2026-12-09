"""Pixel-exact editing of reviewed grain outlines."""

from __future__ import annotations

import math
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


def split_grain(
    polygon: Polygon, start: Point, end: Point, width: int, height: int, gap: float = 0,
) -> tuple[Polygon, ...]:
    """Partition a grain by the straight line through two image-edge coordinates.

    Foreground ownership is assigned by pixel centers. Exact line centers are
    assigned to the nonnegative side, so a zero-gap split preserves every pixel.
    Separate four-connected components are emitted in deterministic raster order.
    """
    _dimensions(width, height)
    if gap != 0:
        raise ValueError("当前拆分方式只支持零间隙。")
    if not all(map(math.isfinite, (*start, *end))) or start == end:
        raise ValueError("请为拆分线选择两个不同的有限坐标。")
    x, y, raster = _mask(polygon, width, height)
    if not raster.any():
        raise ValueError("颗粒在当前图像内没有可拆分像素。")
    start_x, start_y = start
    dx, dy = end[0] - start_x, end[1] - start_y
    dy_cells = np.arange(y, y + raster.shape[0], dtype=float) + 0.5 - start_y
    dx_cells = np.arange(x, x + raster.shape[1], dtype=float) + 0.5 - start_x
    positive = dx * dy_cells[:, None] >= dy * dx_cells[None, :]
    first = raster & ~positive
    second = raster & positive
    if not first.any() or not second.any():
        raise ValueError("拆分线须穿过颗粒并在两侧留下像素。")
    return (*_polygons(first, x, y), *_polygons(second, x, y))


def merge_grains(
    polygons: Iterable[Polygon], width: int, height: int, max_gap: int = 0,
    roi: Polygon | None = None,
) -> Polygon:
    """Return the exact pixel union of grains that are already four-connected."""
    _dimensions(width, height)
    if max_gap != 0:
        raise ValueError("当前合并方式只支持已经相连的颗粒。")
    x, y, union = _union_window(polygons, width, height)
    if roi is not None and np.any(union & ~_allowed_window(roi, x, y, union.shape, width, height)):
        raise ValueError("所选颗粒包含有效分析区外的像素。")
    components = _polygons(union, x, y)
    if len(components) != 1:
        raise ValueError("所选像素并集不相连。请选择相接或重叠的颗粒。")
    return components[0]
