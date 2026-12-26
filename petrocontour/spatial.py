"""Scene-space broad phase. Bounds only nominate candidates, never decide a hit."""

from __future__ import annotations

from collections import defaultdict
from math import floor, log2


class SpatialIndex:
    """Mutable uniform grid with a stable draw order and a large-object list."""

    cell = 192
    max_cells = 128

    def __init__(self, paths):
        self._cells = defaultdict(set)
        self._large = set()
        self._sizes = defaultdict(set)
        self.rank = {}
        for i, (key, grain) in enumerate(paths.items()):
            self.rank[key] = i
            self._insert(key, grain.bounds)

    @classmethod
    def _box(cls, rect):
        return (floor(rect.left() / cls.cell), floor(rect.top() / cls.cell),
                floor(rect.right() / cls.cell), floor(rect.bottom() / cls.cell))

    def _keys(self, bounds):
        x0, y0, x1, y1 = self._box(bounds)
        if (x1 - x0 + 1) * (y1 - y0 + 1) > self.max_cells:
            yield None
        else:
            for row in range(y0, y1+1):
                for col in range(x0, x1+1):
                    yield col, row

    @staticmethod
    def _level(bounds):
        return floor(log2(max(1., min(bounds.width(), bounds.height()))))

    def _insert(self, key, bounds):
        for bucket in self._keys(bounds):
            (self._large if bucket is None else self._cells[bucket]).add(key)
        self._sizes[self._level(bounds)].add(key)

    def replace(self, key, before, after):
        if before == after:
            return
        self.drop(key, before)
        self._insert(key, after)

    def drop(self, key, before):
        for bucket in self._keys(before):
            if bucket is None:
                self._large.remove(key)
            else:
                self._cells[bucket].remove(key)
                if not self._cells[bucket]:
                    del self._cells[bucket]
        self._sizes[self._level(before)].remove(key)

    def reindex(self, rank, additions):
        self.rank = rank
        for key, bounds in additions:
            self._insert(key, bounds)

    def query(self, rect, *, minimum=0., include=None):
        """Return draw-ordered IDs. A size bucket also prunes invisible labels at fit."""
        x0, y0, x1, y1 = self._box(rect)
        cells = (x1-x0+1) * (y1-y0+1)
        if minimum >= 2:
            threshold = floor(log2(minimum))
            groups = [items for level, items in self._sizes.items() if level >= threshold]
            if cells > 30 or sum(map(len, groups)) < 256:
                found = set().union(*groups)
                if include in self.rank:
                    found.add(include)
                return sorted(found, key=self.rank.__getitem__)
        if cells >= max(256, len(self._cells)):
            return self.rank.keys()
        found = self._large.copy()
        for row in range(y0, y1+1):
            for col in range(x0, x1+1):
                found.update(self._cells.get((col, row), ()))
        return sorted(found, key=self.rank.__getitem__)
