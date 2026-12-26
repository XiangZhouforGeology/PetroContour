"""Plan a grayscale candidate queue update without mutating the project."""

from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Iterable

import numpy as np

from .core import Grain, Polygon, _mask
from .progress import report


@dataclass(frozen=True)
class CandidateSkip:
    """A proposal that was omitted, indexed in the original candidate order."""

    index: int
    reason: str
    coverage: float | None = None


@dataclass(frozen=True)
class CandidatePlan:
    retained: tuple[Grain, ...]
    additions: tuple[Polygon, ...]
    skips: tuple[CandidateSkip, ...]
    removed_pending: int

    @property
    def changed(self) -> bool:
        return bool(self.additions or self.removed_pending)

    @property
    def duplicate_count(self) -> int:
        return sum(skip.reason == "duplicate" for skip in self.skips)

    @property
    def empty_count(self) -> int:
        return sum(skip.reason == "empty" for skip in self.skips)


@dataclass(frozen=True)
class _Footprint:
    x: int
    y: int
    pixels: np.ndarray
    area: int

    @property
    def right(self) -> int:
        return self.x + self.pixels.shape[1]

    @property
    def bottom(self) -> int:
        return self.y + self.pixels.shape[0]


def _footprint(polygon: Polygon, width: int, height: int) -> _Footprint:
    from .raster import accelerator

    if accelerator is not None and not polygon.holes and not polygon.islands:
        local = accelerator.orthogonal(polygon.points, width, height, 1048576)
        if local is not None:
            x, y, w, data = local
            pixels = np.frombuffer(data, dtype=bool).reshape(-1, w)
            return _Footprint(x, y, pixels, int(np.count_nonzero(pixels)))
    x, y, pixels = _mask(polygon, width, height)
    return _Footprint(x, y, pixels, int(np.count_nonzero(pixels)))


class _SpatialIndex:
    _TILE_SIZE = 128
    _MAX_BUCKETS = 64

    def __init__(self):
        self.items: list[_Footprint] = []
        self.buckets: dict[tuple[int, int], list[int]] = {}
        self.broad: list[int] = []

    def _tiles(self, footprint: _Footprint):
        size = self._TILE_SIZE
        left, top = footprint.x // size, footprint.y // size
        right, bottom = (footprint.right - 1) // size, (footprint.bottom - 1) // size
        if (right - left + 1) * (bottom - top + 1) > self._MAX_BUCKETS:
            return None
        return ((x, y) for y in range(top, bottom + 1) for x in range(left, right + 1))

    def add(self, footprint: _Footprint) -> None:
        item_id = len(self.items)
        self.items.append(footprint)
        tiles = self._tiles(footprint)
        if tiles is None:
            self.broad.append(item_id)
        else:
            for tile in tiles:
                self.buckets.setdefault(tile, []).append(item_id)

    def near(self, footprint: _Footprint) -> Iterable[_Footprint]:
        tiles = self._tiles(footprint)
        if tiles is None:
            return iter(self.items)
        indexes = set(self.broad)
        for tile in tiles:
            indexes.update(self.buckets.get(tile, ()))
        return (self.items[item_id] for item_id in sorted(indexes))


def _duplicate_coverage(candidate: _Footprint, references: Iterable[_Footprint], threshold: float) -> float | None:
    for reference in references:
        left, top = max(candidate.x, reference.x), max(candidate.y, reference.y)
        right, bottom = min(candidate.right, reference.right), min(candidate.bottom, reference.bottom)
        if right <= left or bottom <= top:
            continue
        overlap_upper_bound = min(reference.area, (right - left) * (bottom - top))
        if overlap_upper_bound / candidate.area < threshold:
            continue
        proposal = candidate.pixels[top - candidate.y:bottom - candidate.y, left - candidate.x:right - candidate.x]
        accepted = reference.pixels[top - reference.y:bottom - reference.y, left - reference.x:right - reference.x]
        coverage = np.count_nonzero(proposal & accepted) / candidate.area
        if coverage >= threshold:
            return coverage
    return None


def plan_candidates(
    existing: Iterable[Grain],
    candidates: Iterable[Polygon],
    width: int,
    height: int,
    *,
    keep_pending: bool = True,
    duplicate_coverage: float = 0.9,
) -> CandidatePlan:
    """Filter grayscale candidates before a single queue edit.

    A duplicate has at least the given fraction of its own raster pixels
    covered by one retained annotation or an earlier accepted candidate.
    Below that threshold, the full candidate is retained, including shared
    pixels. In replacement mode, previously pending outlines are removed
    and excluded from the duplicate references.
    """
    if width <= 0 or height <= 0:
        raise ValueError("图像尺寸须为正数。")
    if not math.isfinite(duplicate_coverage) or not 0 < duplicate_coverage <= 1:
        raise ValueError("候选去重覆盖率须大于 0 且不超过 1。")
    current = tuple(existing)
    retained = tuple(grain for grain in current if keep_pending or grain.confirmed)
    locations = _SpatialIndex()
    for i, grain in enumerate(retained):
        if i % 512 == 0:
            report("索引现有轮廓", i, len(retained))
        footprint = _footprint(grain.polygon, width, height)
        if footprint.area:
            locations.add(footprint)

    additions = []
    skips = []
    for index, candidate in enumerate(candidates):
        if index % 512 == 0:
            report("核对重复范围", index, len(candidates) if hasattr(candidates, "__len__") else 0)
        footprint = _footprint(candidate, width, height)
        if not footprint.area:
            skips.append(CandidateSkip(index, "empty"))
            continue
        coverage = _duplicate_coverage(footprint, locations.near(footprint), duplicate_coverage)
        if coverage is not None:
            skips.append(CandidateSkip(index, "duplicate", coverage))
            continue
        additions.append(candidate)
        locations.add(footprint)
    return CandidatePlan(retained, tuple(additions), tuple(skips), len(current) - len(retained))


def candidates_in_group(polygons, state):
    """Classify whole proposals by the same centre and precedence as reviewed grains."""
    if state.active is None:
        return polygons
    centers = {}
    for i, polygon in enumerate(polygons):
        if i % 1024 == 0:
            report("核对复核区", i, len(polygons))
        xs, ys = zip(*polygon.exterior_points)
        centers[i] = ((min(xs)+max(xs))/2, (min(ys)+max(ys))/2)
    return [polygons[i] for i in state.partition(centers)[state.active]]
