"""Partition the foreground into oriented rectangular cells in calibrated space."""

import math

import numpy as np

from .core import _mask
from .review_geometry import _polygons


class SingleCell(ValueError):
    """The first grid choice needs more than one division along the long side."""


def rectangular_split(polygon, width, height, *, ratio=3.0, angle=0.0, columns=1, calibration=None):
    """Fit the long direction, center the grid and clip edge cells to the source pixels.

    Angles turn clockwise from +x. Each pixel center belongs to exactly one cell.
    Disconnected remnants of a cell are kept separate for geological review.
    """
    if (not math.isfinite(ratio) or not 1 <= ratio <= 100 or not math.isfinite(angle)
            or type(columns) is not int or not 1 <= columns <= 100):
        raise ValueError("请检查长宽比、角度和沿长边的分段数。")
    if polygon.islands:
        raise ValueError("请先将分离片段拆回独立颗粒，再选取一个片段按规则细分。")
    sx, sy = (calibration.x_per_pixel, calibration.y_per_pixel) if calibration else (1., 1.)
    c, s = (round(f(math.radians(angle % 180)), 14) for f in (math.cos, math.sin))
    vertices = np.asarray(polygon.points) * (sx, sy)
    u, v = (vertices @ np.array([[c, -s], [s, c]])).T
    length = float(np.ptp(u)) / columns
    breadth = length / ratio
    if not 0 < breadth or not math.isfinite(breadth):
        raise ValueError("选中轮廓没有可划分的尺寸。")
    rows = max(1, math.ceil(float(np.ptp(v)) / breadth - 1e-9))
    if columns * rows > 512:
        raise ValueError("一次最多划分 512 个网格。请降低长宽比或分段数。")
    if rows * columns < 2:
        raise SingleCell("当前网格只覆盖一格。请增加分段数或调整方向、长宽比。")
    u0 = u.min()
    v0 = (v.min() + v.max() - rows * breadth) / 2
    x, y, mask = _mask(polygon, width, height)
    original = int(mask.sum())
    if not original:
        raise ValueError("轮廓未覆盖图内像素。")
    pieces, allocated = [], 0
    for row in range(rows):
        for column in range(columns):
            # Only materialize the cell's bounding box, in short strips for large images.
            corners = [(u0 + i * length, v0 + j * breadth)
                       for i in (column, column+1) for j in (row, row+1)]
            xx, yy = zip(*[((a*c-b*s)/sx, (a*s+b*c)/sy) for a, b in corners])
            left, right = max(x, math.floor(min(xx))), min(x + mask.shape[1], math.ceil(max(xx)))
            top, bottom = max(y, math.floor(min(yy))), min(y + mask.shape[0], math.ceil(max(yy)))
            if left >= right or top >= bottom:
                continue
            patch = mask[top-y:bottom-y, left-x:right-x].copy()
            col = (np.arange(left, right) + .5) * sx
            for start in range(top, bottom, 128):
                stop = min(start + 128, bottom)
                line = (np.arange(start, stop)[:, None] + .5) * sy
                region = patch[start-top:stop-top]
                for coords, k, n in (((c * col + s * line - u0) / length, column, columns),
                                     ((c * line - s * col - v0) / breadth, row, rows)):
                    if k:
                        region &= coords >= k
                    if k + 1 < n:
                        region &= coords < k + 1
            if patch.any():
                allocated += int(patch.sum())
                pieces.extend(_polygons(patch, left, top))
                if len(pieces) > 2048:
                    raise ValueError("产生过多孤立碎片，请调整方向或减少网格。")
    if allocated != original or len(pieces) < 2:
        raise ValueError("未能完整分成两颗以上，请检查网格与原轮廓。")
    return tuple(pieces)
