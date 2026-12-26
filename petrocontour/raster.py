"""Editable pixel contours and a bounded transfer of their original footprints."""

from __future__ import annotations

import os

import numpy as np

from .core import Polygon, _completed_components, _trace_spans
from .progress import report

try:
    from . import _raster as accelerator
except ImportError:
    accelerator = None


def _check_memory(count, *, runs=False):
    # A homogeneous noisy mask can yield millions of single-pixel components.
    # Check workspace headroom before materialising Python and Qt objects.
    # A failure must never cause a change of the requested area limits.
    if os.name != "nt" or count < 10_000:
        return
    import ctypes
    state = (ctypes.c_uint64 * 8)()
    state[0] = ctypes.sizeof(state)
    if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(state)):
        available = min(state[2], state[4])
        if runs and count * 32 > available * .75:
            raise MemoryError("前景过于零散，当前可用内存不足。已保留原工程与分割条件，请释放内存或缩小分析区。")
        if not runs and count * 3072 > available * .75:
            raise MemoryError(f"预计 {count:,} 个候选所需内存超过当前可用空间。"
                              "已保留原工程和面积条件，请释放内存或缩小分析区。")


def _progress(stage, done, total):
    if stage == "准备连通区域":
        _check_memory(total, runs=True)
    if stage == "追踪颗粒轮廓" and done == 0:
        _check_memory(total)
    report(stage, done, total)


def restored_pixels(grains, size, budget):
    """Prime the same small-mask path when reopening integer pixel contours."""
    if accelerator is None:
        return {}
    pixels = {}
    for i, grain in enumerate(grains):
        if i % 1024 == 0:
            report("恢复轮廓像素", i, len(grains))
        shape = grain.polygon
        if shape.holes or shape.islands or id(shape) in pixels:
            continue
        row = accelerator.orthogonal(shape.points, *size, budget)
        if row is not None:
            x, y, width, raw = row
            pixels[id(shape)] = shape, x, y, np.frombuffer(raw, dtype=bool).reshape(-1, width)
            budget -= len(raw)
            if not budget:
                break
    return pixels


class Contours(list):
    """List API for callers, plus optional, immutable data for the next measurement."""

    limit = 32 * 1024 * 1024

    def __init__(self):
        super().__init__()
        self.pixels = {}
        self.remaining = self.limit
        self.spans = 0

    def _store(self, polygon, x, y, mask):
        if mask.nbytes <= self.remaining:
            if mask.flags.writeable:
                mask = mask.copy()
                mask.flags.writeable = False
            self.pixels[id(polygon)] = (polygon, x, y, mask)
            self.remaining -= mask.nbytes

    def add_layer(self, category, pixels, minimum, maximum=None, *, max_spans=None, max_grains=None):
        if accelerator is not None and max_spans is None and max_grains is None:
            rows = accelerator.extract(np.ascontiguousarray(pixels, dtype=np.bool_), int(minimum),
                                       int(maximum or 0), self.remaining, _progress)
            for i, (outer, holes, x, y, width, raw) in enumerate(rows):
                if i % 1024 == 0:
                    report("整理轮廓", i, len(rows))
                # Only the internal tracer has already guaranteed closed,
                # finite, integer pixel rings. User polygons still use _ring.
                polygon = Polygon._from_pixel_edges(outer, holes)
                self.append((category, polygon))
                if raw is not None:
                    self._store(polygon, x, y, np.frombuffer(raw, dtype=bool).reshape(-1, width))
            return

        # Portable path, also used for explicit caller-supplied resource guards.
        keep = []
        for i, runs in enumerate(_completed_components(pixels, max_spans)):
            if i % 2048 == 0:
                report("标记连通区域", runs[0][0], pixels.shape[0])
            area = sum(end - start for _, start, end in runs)
            if area < minimum or (maximum is not None and area > maximum):
                continue
            self.spans += len(runs)
            if ((max_grains is not None and len(self) + len(keep) >= max_grains) or
                    (max_spans is not None and self.spans > max_spans)):
                raise ValueError("超出指定分割容量。未更改手动参数或最小面积，原有轮廓已保留。")
            runs.sort()
            keep.append(runs)
            if len(keep) % 16384 == 0:
                _check_memory(len(self)+len(keep))
        keep.sort(key=lambda group: group[0], reverse=True)
        grid = tuple(map(float, range(max(pixels.shape)+1))) if max(pixels.shape) <= 65536 else None
        total = len(keep)
        while keep:
            if len(keep) % 128 == 0:
                report("追踪颗粒轮廓", total-len(keep), total)
            poly = _trace_spans(keep.pop(), 1., 1., grid=grid, capture=self._store)
            self.append((category, poly))
