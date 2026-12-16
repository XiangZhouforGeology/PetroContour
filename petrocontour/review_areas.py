"""Spatial review queues in oriented source pixels. Independent of the analysis ROI."""

from dataclasses import dataclass, replace
import math

from .core import Point, Polygon


@dataclass(frozen=True)
class ReviewArea:
    key: int
    name: str
    points: tuple[Point, ...]

    def __post_init__(self):
        if type(self.key) is not int or self.key <= 0:
            raise ValueError("复核区编号无效。")
        if not isinstance(self.name, str) or not 1 <= len(self.name.strip()) <= 32:
            raise ValueError("请为复核区输入 1 到 32 个字符的名称。")
        points = Polygon(self.points).points
        area = sum(x * v - u * y for (x, y), (u, v) in zip(points, (*points[1:], points[0])))
        if not math.isfinite(area) or abs(area) < 1e-8:
            raise ValueError("请沿区域边缘画一个有面积的复核区。")
        object.__setattr__(self, "points", points)


@dataclass(frozen=True)
class ReviewAreas:
    regions: tuple[ReviewArea, ...] = ()
    # None is the full photograph, 0 is the queue outside all regions.
    active: int | None = None
    positions: tuple[tuple[int, str], ...] = ()

    @classmethod
    def from_record(cls, record, size):
        regions = tuple(ReviewArea(**item) for item in record.get("regions", ()))
        keys = {r.key for r in regions}
        active = record.get("active")
        if len(keys) != len(regions) or (active is not None and (
                type(active) is not int or not regions or active not in keys | {0})):
            raise ValueError("工程的复核区编号重复或当前分区不存在。")
        if size and any(not (0 <= x <= size[0] and 0 <= y <= size[1])
                        for r in regions for x, y in r.points):
            raise ValueError("复核区超出了原图范围。")
        positions = tuple((k, v) for k, v in record.get("positions", ())
                          if type(k) is int and k in keys | {0} and isinstance(v, str))
        return cls(regions, active, positions)

    def remember(self, grain_id):
        if self.active is None or dict(self.positions).get(self.active) == grain_id:
            return self
        return replace(self, positions=tuple({**dict(self.positions), self.active: grain_id}.items()))

    def partition(self, centers):
        """Assign each entire grain once, in drawing order. Top/left inclusive, bottom/right exclusive."""
        import numpy as np

        groups = {r.key: [] for r in self.regions}
        groups[0] = []
        if not centers:
            return groups
        x, y = np.asarray(list(centers.values()), dtype=float).T
        owners = np.zeros(len(x), dtype=np.intp)
        for i, region in enumerate(self.regions, 1):
            xs, ys = zip(*region.points)
            ids = np.flatnonzero((owners == 0) & (min(xs) <= x) & (x < max(xs))
                                 & (min(ys) <= y) & (y < max(ys)))
            if not len(ids):
                continue
            px, py = x[ids], y[ids]
            inside = np.zeros(len(ids), dtype=bool)
            x1, y1 = region.points[-1]
            for x2, y2 in region.points:
                if y1 != y2:
                    inside ^= ((y1 > py) != (y2 > py)) & (px < x1 + (py - y1) * (x2 - x1) / (y2 - y1))
                x1, y1 = x2, y2
            owners[ids[inside]] = i
        queues = [groups[0], *(groups[r.key] for r in self.regions)]
        for grain_id, owner in zip(centers, owners.tolist()):
            queues[owner].append(grain_id)
        return groups
