"""Batched variant of core._measure for small, interior, unmodified raster components."""

from collections import defaultdict
import math

import numpy as np

from .core import Measurement
from .progress import report


def measure_interior(grains, pixels, size, scale_x, scale_y):
    """Use the same NumPy operations for a stack of identically-sized local masks."""
    groups = defaultdict(list)
    for g in grains:
        data = pixels.get(id(g.polygon))
        if not data or data[0] is not g.polygon:
            continue
        _, x, y, mask = data
        h, w = mask.shape
        if not x or not y or x + w >= size[0] or y + h >= size[1] or mask.size > 1024:
            continue
        groups[h, w].append((g.id, x, y, mask))
    results = {}
    for (h, w), group in groups.items():
        if len(group) < 8:
            continue
        for k in range(0, len(group), 1024):
            report("批量测量颗粒", len(results), len(grains))
            ids, xs, ys, masks = zip(*group[k:k+1024])
            mask = np.stack(masks)
            columns, rows = mask.sum(axis=1), mask.sum(axis=2)
            count = columns.sum(axis=1)
            centers_x = np.arange(w, dtype=float) + np.asarray(xs)[:, None] + 0.5
            centers_y = np.arange(h, dtype=float) + np.asarray(ys)[:, None] + 0.5

            def dot(a, b):
                return (a[:, None, :] @ b[:, :, None]).ravel() / count

            cx = dot(columns, centers_x)
            cy = dot(rows, centers_y)
            area = count * scale_x * scale_y
            dx = (centers_x - cx[:, None]) * scale_x
            dy = (centers_y - cy[:, None]) * scale_y
            vx = dot(columns, dx ** 2) + scale_x ** 2 / 12
            vy = dot(rows, dy ** 2) + scale_y ** 2 / 12
            cov = np.einsum("bi,bij,bj->b", dy, mask, dx, optimize=False) / count
            values, vectors = np.linalg.eigh(np.array(((vx, cov), (cov, vy))).transpose(2, 0, 1))
            ratios = np.sqrt(values[:, 1] / values[:, 0]).tolist()
            for grain_id, x, y, a, ratio, u, v in zip(ids, cx.tolist(), cy.tolist(), area.tolist(),
                                                        ratios, vectors[:, 0, 1].tolist(), vectors[:, 1, 1].tolist()):
                angle = None
                if not math.isclose(ratio, 1.0, rel_tol=1e-9):
                    angle = math.degrees(math.atan2(v, u)) % 180
                results[grain_id] = Measurement(
                    grain_id, "complete", a, x*scale_x, y*scale_y,
                    2 * math.sqrt(a * ratio / math.pi), 2 * math.sqrt(a / (math.pi * ratio)), ratio,
                    angle, 2 * math.sqrt(a / math.pi), x, y,
                )
    return results
