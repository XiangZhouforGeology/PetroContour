"""Image coordinates, calibrated 2D measurements, and export for PetroContour."""

from __future__ import annotations

import csv
import math
from dataclasses import asdict, dataclass, fields, replace
from pathlib import Path
from typing import TYPE_CHECKING, Iterable, Optional, Sequence

if TYPE_CHECKING:
    import numpy as np
    from PIL import Image


Point = tuple[float, float]


class SegmentationLimitError(ValueError):
    """An explicit resource limit was exceeded before completing segmentation."""


@dataclass(frozen=True)
class Photo:
    image: Image.Image
    path: Path
    source_size: tuple[int, int]
    orientation: int
    source_mode: str = ""

    @property
    def width(self) -> int:
        return self.image.width

    @property
    def height(self) -> int:
        return self.image.height

    def source_point(self, x: float, y: float) -> Point:
        """Map oriented-image edge coordinates back to the source raster."""
        width, height = self.source_size
        transforms = {
            1: (x, y),
            2: (width - x, y),
            3: (width - x, height - y),
            4: (x, height - y),
            5: (y, x),
            6: (y, height - x),
            7: (width - y, height - x),
            8: (width - y, x),
        }
        return transforms[self.orientation]


def open_image(path: Path | str) -> Photo:
    from PIL import Image, ImageOps

    source = Path(path)
    with Image.open(source) as image:
        orientation = image.getexif().get(274, 1)
        if orientation not in range(1, 9):
            orientation = 1
        # Both exif_transpose and convert copy even an unchanged RGB image.
        # Fully decode frame zero before closing the file, then share its pixels.
        oriented = image if orientation == 1 else ImageOps.exif_transpose(image)
        if oriented.mode != "RGB":
            oriented = oriented.convert("RGB")
        oriented.load()
        return Photo(oriented, source, image.size, orientation, image.mode)


def _ring(points: Sequence[Point]) -> tuple[Point, ...]:
    ring = tuple((float(x), float(y)) for x, y in points)
    if len(set(ring)) < 3 or any(not math.isfinite(v) for p in ring for v in p):
        raise ValueError("A polygon ring needs at least three distinct, finite vertices.")
    return ring


@dataclass(frozen=True)
class Polygon:
    points: Sequence[Point]
    holes: Sequence[Sequence[Point]] = ()
    # Other disconnected exteriors of this one measured section. Each owns its holes.
    islands: tuple[Polygon, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "points", _ring(self.points))
        object.__setattr__(self, "holes", tuple(_ring(hole) for hole in self.holes))
        object.__setattr__(self, "islands", tuple(self.islands))
        if any(not isinstance(p, Polygon) or p.islands for p in self.islands):
            raise ValueError("分离片段需要独立的外缘和孔洞，不能嵌套分组。")

    @property
    def parts(self):
        if not self.islands:
            return (self,)
        return (Polygon(self.points, self.holes), *self.islands)

    @classmethod
    def from_parts(cls, parts):
        first, *others = parts
        return cls(first.points, first.holes, tuple(others)) if others else first

    @property
    def exterior_points(self):
        if not self.islands:
            return self.points
        return (*self.points, *(point for part in self.islands for point in part.points))

    @property
    def rings(self):
        return (self.points, *self.holes, *(ring for part in self.islands for ring in part.rings))


@dataclass(frozen=True)
class Grain:
    id: str
    polygon: Polygon
    confirmed: bool = True
    review_flagged: bool = False
    review_note: str = ""
    category: str = "未分类"

    def __post_init__(self) -> None:
        if not isinstance(self.id, str) or not self.id.strip():
            raise ValueError("A grain needs a nonempty identifier.")
        if type(self.review_flagged) is not bool or not isinstance(self.review_note, str):
            raise ValueError("Invalid particle review metadata.")
        if not isinstance(self.category, str) or not self.category.strip() or len(self.category) > 80:
            raise ValueError("颗粒类别需要 1 到 80 个字符。")


@dataclass(frozen=True)
class Calibration:
    x_per_pixel: float
    y_per_pixel: float
    unit: str = "mm"

    def __post_init__(self) -> None:
        axes = (self.x_per_pixel, self.y_per_pixel)
        if not all(math.isfinite(value) and value > 0 for value in axes):
            raise ValueError("Pixel spacing must be finite and positive.")
        if not isinstance(self.unit, str) or not self.unit.strip():
            raise ValueError("A calibration needs a length unit.")
        value = self.unit.strip().replace("μ", "µ")
        object.__setattr__(self, "unit", "µm" if value.lower() == "um" else value)

    @classmethod
    def from_segment(
        cls, start: Point, end: Point, distance: float, unit: str = "mm"
    ) -> Calibration:
        pixels = math.dist(start, end)
        if not math.isfinite(pixels) or pixels <= 0:
            raise ValueError("The scale endpoints must have a finite, nonzero separation.")
        return cls(distance / pixels, distance / pixels, unit)


@dataclass(frozen=True)
class Measurement:
    grain_id: str
    status: str
    area: Optional[float] = None
    centroid_x: Optional[float] = None
    centroid_y: Optional[float] = None
    major: Optional[float] = None
    minor: Optional[float] = None
    aspect_ratio: Optional[float] = None
    angle_deg: Optional[float] = None
    equivalent_diameter: Optional[float] = None
    centroid_x_px: Optional[float] = None
    centroid_y_px: Optional[float] = None


@dataclass(frozen=True)
class Summary:
    unit: str
    roi_area: float
    target_area: float
    area_fraction: float
    complete_count: int
    edge_count: int
    pending_count: int
    outside_count: int
    empty_count: int


@dataclass(frozen=True)
class Analysis:
    measurements: list[Measurement]
    summary: Summary
    calibration: Optional[Calibration] = None


def _fill(points: Sequence[Point], x: int, y: int, w: int, h: int) -> np.ndarray:
    """Fill by the even-odd rule, sampling each pixel at its center."""
    import numpy as np

    crossings = np.zeros((h, w + 1), dtype=np.uint8)
    if len(points) >= 16:
        # Batch all vertical runs of pixel-traced polygons. Clipped and
        # repeated crossings must still cancel in the even-odd fill.
        px, py = np.asarray(points).T
        nx, ny = np.roll(px, -1), np.roll(py, -1)
        if np.all((px == nx) | (py == ny)):
            edges = np.ceil(np.clip(py - y - 0.5, 0, h)).astype(np.intp)
            ends = np.roll(edges, -1)
            lengths = np.abs(ends - edges)
            offsets = lengths.cumsum() - lengths
            if lengths.sum() <= 2_000_000:
                rows = np.repeat(np.minimum(edges, ends) - offsets, lengths) + np.arange(lengths.sum())
                columns = np.ceil(np.clip(px - x - 0.5, 0, w)).astype(np.intp)
                np.bitwise_xor.at(crossings, (rows, np.repeat(columns, lengths)), 1)
                values = crossings[:, :-1]
                np.bitwise_xor.accumulate(values, axis=1, out=values)
                return values.view(np.bool_)
    for start, end in zip(points, (*points[1:], points[0])):
        if start[1] == end[1]:
            continue
        low, high = sorted((start[1], end[1]))
        first = max(0, math.ceil(low - y - 0.5))
        stop = min(h, math.ceil(high - y - 0.5))
        if first >= stop:
            continue
        rows = np.arange(first, stop)
        intersection = start[0] + (rows + y + 0.5 - start[1]) * (
            (end[0] - start[0]) / (end[1] - start[1])
        )
        columns = np.ceil(np.clip(intersection - x - 0.5, 0, w)).astype(np.intp)
        crossings[rows, columns] ^= 1
    values = crossings[:, :-1]
    np.bitwise_xor.accumulate(values, axis=1, out=values)
    return values.view(np.bool_)


def _mask(polygon: Polygon, w: int, h: int) -> tuple[int, int, np.ndarray]:
    import numpy as np

    px, py = zip(*polygon.exterior_points)
    x, y = max(0, math.floor(min(px))), max(0, math.floor(min(py)))
    right, bottom = min(w, math.ceil(max(px))), min(h, math.ceil(max(py)))
    if right <= x or bottom <= y:
        return x, y, np.zeros((0, 0), dtype=np.bool_)
    if polygon.islands:
        result = np.zeros((bottom - y, right - x), dtype=np.bool_)
        for part in polygon.parts:
            left, top, covered = _mask(part, w, h)
            if covered.size:
                result[top-y:top-y+covered.shape[0], left-x:left-x+covered.shape[1]] |= covered
        return x, y, result
    result = _fill(polygon.points, x, y, right - x, bottom - y)
    for hole in polygon.holes:
        # A large connected phase can contain thousands of small voids.
        hx, hy = zip(*hole)
        if (len(hole) == 4 and len(set(hole)) == 4 and len(set(hx)) == len(set(hy)) == 2
                and all(a[0] == b[0] or a[1] == b[1] for a, b in zip(hole, (*hole[1:], hole[0])))):
            left, end = max(x, math.ceil(min(hx) - 0.5)), min(right, math.ceil(max(hx) - 0.5))
            top, base = max(y, math.ceil(min(hy) - 0.5)), min(bottom, math.ceil(max(hy) - 0.5))
            if left < end and top < base:
                result[top-y:base-y, left-x:end-x] = False
            continue
        left, top = max(x, math.floor(min(hx))), max(y, math.floor(min(hy)))
        end, base = min(right, math.ceil(max(hx))), min(bottom, math.ceil(max(hy)))
        if left < end and top < base:
            result[top-y:base-y, left-x:end-x] &= ~_fill(hole, left, top, end-left, base-top)
    return x, y, result


def _bounds_overlap(polygon: Polygon, width: int, height: int) -> bool:
    x, y = zip(*polygon.exterior_points)
    return max(x) > 0 and min(x) < width and max(y) > 0 and min(y) < height


def _touches_image_boundary(mask, x, y, image_w, image_h):
    height, width = mask.shape
    if (x == 0 and mask[:, 0].any()) or (x + width == image_w and mask[:, -1].any()):
        return True
    if (y == 0 and mask[0].any()) or (y + height == image_h and mask[-1].any()):
        return True
    return False


def _touches_roi_boundary(mask: np.ndarray, x: int, y: int, roi: np.ndarray) -> bool:
    height, width = mask.shape
    image_h, image_w = roi.shape
    if _touches_image_boundary(mask, x, y, image_w, image_h):
        return True
    for dx, dy in ((-1, 0), (1, 0), (0, -1), (0, 1)):
        left, top = max(0, -x - dx), max(0, -y - dy)
        right = min(width, image_w - x - dx)
        bottom = min(height, image_h - y - dy)
        neighbors = roi[y + top + dy:y + bottom + dy, x + left + dx:x + right + dx]
        if (mask[top:bottom, left:right] & ~neighbors).any():
            return True
    return False


def _measure(
    grain_id: str,
    mask: np.ndarray,
    x: int,
    y: int,
    count: int,
    scale_x: float,
    scale_y: float,
    edge: bool,
) -> Measurement:
    import numpy as np

    columns, rows = mask.sum(axis=0), mask.sum(axis=1)
    centers_x = np.arange(mask.shape[1], dtype=float) + x + 0.5
    centers_y = np.arange(mask.shape[0], dtype=float) + y + 0.5
    cx = float(columns @ centers_x / count)
    cy = float(rows @ centers_y / count)
    area = count * scale_x * scale_y
    common = {
        "grain_id": grain_id, "status": "edge" if edge else "complete", "area": area,
        "centroid_x": cx * scale_x, "centroid_y": cy * scale_y,
        "centroid_x_px": cx, "centroid_y_px": cy,
    }
    if edge:
        return Measurement(**common)
    dx = (centers_x - cx) * scale_x
    dy = (centers_y - cy) * scale_y
    # Integrate rectangular pixels, including the variance within each pixel.
    vx = columns @ (dx ** 2) / count + scale_x ** 2 / 12
    vy = rows @ (dy ** 2) / count + scale_y ** 2 / 12
    cov = np.einsum("i,ij,j->", dy, mask, dx, optimize=False) / count
    values, vectors = np.linalg.eigh(((vx, cov), (cov, vy)))
    ratio = float(math.sqrt(values[1] / values[0]))
    angle = None
    if not math.isclose(ratio, 1.0, rel_tol=1e-9):
        angle = math.degrees(math.atan2(vectors[1, 1], vectors[0, 1])) % 180
    return Measurement(
        **common, major=2 * math.sqrt(area * ratio / math.pi),
        minor=2 * math.sqrt(area / (math.pi * ratio)), aspect_ratio=ratio,
        angle_deg=angle, equivalent_diameter=2 * math.sqrt(area / math.pi),
    )


@dataclass(slots=True)
class _Footprint:
    polygon: Polygon
    measurement: Measurement
    cropped: tuple
    mask: np.ndarray
    pending: Measurement
    row: Measurement


class ReviewCache:
    """Bounded screen-only measurements for one project's immutable polygons.

    Keep small, clipped masks so a changed union can be reconstructed exactly,
    even for overlapping grains. Never retain a full-frame union or ROI here.
    """

    limit = 16 * 1024 * 1024

    def __init__(self):
        self._context = None
        self._entries = {}
        self._bytes = 0
        self._all = None

    def prepare(self, width, height, roi, calibration, grains):
        context = width, height, roi, calibration
        if self._context != context:
            self._context = context
            self._entries.clear()
            self._bytes = 0
            self._all = None
        if self._entries:
            current = {g.id: g.polygon for g in grains}
            removed = [key for key, item in self._entries.items() if current.get(key) is not item.polygon]
            for key in removed:
                self._bytes -= self._entries.pop(key).mask.nbytes
            if removed:
                self._all = None

    def remember(self, grain, measurement, cropped, inside):
        if self._bytes + inside.nbytes <= self.limit:
            # The fill routine can return a view backed by a larger array.
            mask = inside if inside.flags.owndata else inside.copy()
            self._entries[grain.id] = _Footprint(
                grain.polygon, measurement, cropped, mask, Measurement(grain.id, "pending"),
                replace(measurement, status="pending"),
            )
            self._bytes += mask.nbytes

    def pending_row(self, measurement):
        item = self._entries.get(measurement.grain_id)
        if item is not None and item.measurement is measurement:
            return item.row
        return replace(measurement, status="pending")

    def measure_all(self, grains, size, roi, calibration):
        grains = tuple(grains)
        if self._all is not None and self._context == (*size, roi, calibration):
            previous, analysis = self._all
            if len(previous) == len(grains) and all(
                a.id == b.id and a.polygon is b.polygon for a, b in zip(previous, grains)
            ):
                return analysis
        analysis = analyze(*size, grains, roi, calibration, cache=self, include_pending=True)
        self._all = grains, analysis
        return analysis


def analyze(
    width: int,
    height: int,
    grains: Iterable[Grain],
    roi: Optional[Polygon] = None,
    calibration: Optional[Calibration] = None,
    *,
    cache: Optional[ReviewCache] = None,
    include_pending: bool = False,
) -> Analysis:
    """Measure contours on pixel centers. By default only confirmed grains count."""
    if width <= 0 or height <= 0:
        raise ValueError("Image dimensions must be positive.")
    grain_list = list(grains)
    if len({grain.id for grain in grain_list}) != len(grain_list):
        raise ValueError("Grain identifiers must be unique.")
    if cache is not None:
        cache.prepare(width, height, roi, calibration, grain_list)
    spacing = calibration or Calibration(1.0, 1.0, "px")
    pixel_area = spacing.x_per_pixel * spacing.y_per_pixel
    # A new project needs only the image dimensions. Do not allocate
    # full-frame masks or start the numerical runtime until there is work.
    confirmed = len(grain_list) if include_pending else sum(g.confirmed for g in grain_list)
    if roi is not None or confirmed:
        import numpy as np

    valid = None
    valid_count = width * height
    if roi is not None:
        rx, ry, region = _mask(roi, width, height)
        valid_count = int(np.count_nonzero(region))
        if not valid_count:
            raise ValueError("The analysis region contains no image pixels.")
        if confirmed:
            if region.shape == (height, width):
                valid = region
            else:
                valid = np.zeros((height, width), dtype=np.bool_)
                valid[ry:ry + region.shape[0], rx:rx + region.shape[1]] = region
        del region

    union = np.zeros((height, width), dtype=np.bool_) if confirmed > 1 else None
    target = 0
    results = []
    for grain in grain_list:
        entry = cache._entries.get(grain.id) if cache is not None else None
        if not include_pending and not grain.confirmed:
            results.append(entry.pending if entry else Measurement(grain.id, "pending"))
            continue
        if entry is not None:
            if union is not None:
                union[entry.cropped] |= entry.mask
            else:
                target = int(np.count_nonzero(entry.mask))
            results.append(entry.measurement)
            continue
        x, y, footprint = _mask(grain.polygon, width, height)
        if not footprint.size:
            status = "empty" if _bounds_overlap(grain.polygon, width, height) else "outside"
            results.append(Measurement(grain.id, status))
            continue
        total = int(np.count_nonzero(footprint))
        if not total:
            results.append(Measurement(grain.id, "empty"))
            continue
        cropped = np.s_[y:y + footprint.shape[0], x:x + footprint.shape[1]]
        if valid is None:
            inside, count = footprint, total
            edge = _touches_image_boundary(inside, x, y, width, height)
        else:
            inside = footprint & valid[cropped]
            count = int(np.count_nonzero(inside))
            if not count:
                results.append(Measurement(grain.id, "outside"))
                continue
            edge = count < total or _touches_roi_boundary(inside, x, y, valid)
        if union is not None:
            union[cropped] |= inside
        else:
            target = count
        results.append(_measure(
            grain.id, inside, x, y, count, spacing.x_per_pixel, spacing.y_per_pixel, edge,
        ))
        if cache is not None:
            cache.remember(grain, results[-1], cropped, inside)
    if union is not None:
        target = int(np.count_nonzero(union))
    counts = {status: 0 for status in ("complete", "edge", "pending", "outside", "empty")}
    for measurement in results:
        counts[measurement.status] += 1
    return Analysis(results, Summary(
        unit=spacing.unit, roi_area=valid_count * pixel_area,
        target_area=target * pixel_area, area_fraction=target / valid_count,
        **{f"{status}_count": count for status, count in counts.items()},
    ), calibration)


def _completed_components(mask: np.ndarray, span_limit=None):
    """Stream four-connected components once they leave the active scanline.

    Merge only labels from the previous/current row. A finished region can be
    size-filtered immediately without keeping the entire unfiltered run map.
    """
    import numpy as np

    previous = []
    active = {}
    next_label = 0
    padded = np.zeros(mask.shape[1] + 2, dtype=np.bool_)
    for y, row in enumerate(mask):
        padded[1:-1] = row
        boundaries = np.flatnonzero(padded[:-1] != padded[1:]).tolist()
        current = []
        aliases = {}

        def root(label):
            while label in aliases:
                label = aliases[label]
            return label

        lower = 0
        for left, right in zip(boundaries[::2], boundaries[1::2]):
            while lower < len(previous) and previous[lower][1] <= left:
                lower += 1
            overlap = lower
            label = None
            while overlap < len(previous) and previous[overlap][0] < right:
                other = root(previous[overlap][2])
                if label is None:
                    label = other
                elif label != other:
                    if len(active[label]) < len(active[other]):
                        label, other = other, label
                    aliases[other] = label
                    active[label].extend(active.pop(other))
                overlap += 1
            if label is None:
                label = next_label
                next_label += 1
                active[label] = []
            active[label].append((y, left, right))
            current.append((left, right, label))
        previous = [(left, right, root(label)) for left, right, label in current]
        live = {label for _, _, label in previous}
        for label in active.keys() - live:
            yield active.pop(label)
        if span_limit is not None and sum(map(len, active.values())) > span_limit:
            raise ValueError("相连的分割区域过于复杂。请缩小分析区、调整阈值或增加去噪。")
    yield from active.values()


def _component_spans(mask: np.ndarray) -> list[tuple[int, list[tuple[int, int, int]]]]:
    """Return components and their runs in reproducible raster order."""
    components = []
    for runs in _completed_components(mask):
        runs.sort()
        components.append((sum(right - left for _, left, right in runs), runs))
    return sorted(components, key=lambda pair: pair[1][0])


def _trace_spans(spans: list[tuple[int, int, int]], scale_x: float, scale_y: float, *, grid=None) -> Polygon:
    import numpy as np

    top = spans[0][0]
    bottom = spans[-1][0] + 1
    left = min(start for _, start, _ in spans)
    right = max(stop for _, _, stop in spans)
    pad = np.zeros((bottom - top + 2, right - left + 2), dtype=np.bool_)
    local = pad[1:-1, 1:-1]
    for y, start, stop in spans:
        local[y - top, start - left:stop - left] = True
    sides = (
        (pad[:-2, 1:-1], (0, 0), (1, 0)),
        (pad[1:-1, 2:], (1, 0), (1, 1)),
        (pad[2:, 1:-1], (1, 1), (0, 1)),
        (pad[1:-1, :-2], (0, 1), (0, 0)),
    )
    links: dict[tuple[int, int], list[tuple[int, int]]] = {}
    for neighbor, start, end in sides:
        rows, columns = np.nonzero(local & ~neighbor)
        for y, x in zip(rows.tolist(), columns.tolist()):
            first = (x + start[0], y + start[1])
            final = (x + end[0], y + end[1])
            links.setdefault(first, []).append(final)

    directions = {(1, 0): 0, (0, 1): 1, (-1, 0): 2, (0, -1): 3}
    turns = {1: 0, 0: 1, 3: 2, 2: 3}

    def direction(before: tuple[int, int], after: tuple[int, int]) -> int:
        return directions[(after[0] - before[0], after[1] - before[1])]

    rings = []
    while links:
        start = next(iter(links))
        previous, current = start, links[start].pop()
        if not links[start]:
            del links[start]
        ring = [start]
        while current != start:
            ring.append(current)
            choices = links[current]
            if len(choices) == 1:
                next_point = choices[0]
                del links[current]
            else:
                incoming = direction(previous, current)
                next_point = min(choices, key=lambda point: turns[(direction(current, point) - incoming) % 4])
                choices.remove(next_point)
            previous, current = current, next_point
        shifted = ring[1:] + ring[:1]
        area = sum(a[0] * b[1] - a[1] * b[0] for a, b in zip(ring, shifted))
        corners = [
            ((point[0] + left) * scale_x, (point[1] + top) * scale_y) if grid is None
            else (grid[point[0] + left], grid[point[1] + top])
            for earlier, point, later in zip(ring[-1:] + ring[:-1], ring, shifted)
            if direction(earlier, point) != direction(point, later)
        ]
        rings.append((abs(area), corners))
    rings.sort(key=lambda pair: pair[0], reverse=True)
    return Polygon(rings[0][1], [points for _, points in rings[1:]])


def suggest_grains(
    image: Image.Image, roi: Optional[Polygon] = None, threshold: int = 128,
    polarity: str = "bright", min_area: float = 20, limit: int = 50,
) -> list[Polygon]:
    """Propose reviewable contours from grayscale threshold components.

    This is an image-intensity aid. It works on a reduced preview when the
    longest axis exceeds 960 pixels; its output uses the full image's coordinates.
    """
    import numpy as np
    from PIL import Image

    if not 0 <= threshold <= 255 or polarity not in ("bright", "dark"):
        raise ValueError("Choose a threshold from 0 to 255 and bright or dark polarity.")
    if not math.isfinite(min_area) or min_area <= 0 or limit < 0:
        raise ValueError("Minimum area must be positive and the candidate limit nonnegative.")
    if limit == 0:
        return []
    grayscale = image.convert("L")
    resampling = getattr(Image, "Resampling", Image)
    grayscale.thumbnail((960, 960), resampling.BOX)
    scale_x = image.width / grayscale.width
    scale_y = image.height / grayscale.height
    pixels = np.asarray(grayscale)
    mask = pixels >= threshold if polarity == "bright" else pixels <= threshold
    if roi is not None:
        def ring_for_preview(ring: Sequence[Point]) -> list[Point]:
            return [(x / scale_x, y / scale_y) for x, y in ring]

        preview = Polygon(ring_for_preview(roi.points),
                          [ring_for_preview(hole) for hole in roi.holes])
        x, y, outline = _mask(preview, grayscale.width, grayscale.height)
        allowed = np.zeros_like(mask)
        if outline.size:
            allowed[y:y + outline.shape[0], x:x + outline.shape[1]] = outline
        mask &= allowed
    components = _component_spans(mask)
    components.sort(key=lambda component: component[0], reverse=True)
    return [
        _trace_spans(spans, scale_x, scale_y)
        for count, spans in components[:limit] if count * scale_x * scale_y >= min_area
    ]


def _spreadsheet_text(value: str) -> str:
    # Spreadsheet programs can interpret IDs beginning with these characters as formulas.
    return "'" + value if value.lstrip().startswith(("=", "+", "-", "@")) else value


def write_measurements(path: Path | str, analysis: Analysis) -> None:
    columns = ["grain_id", "status", "unit"] + [f.name for f in fields(Measurement)][2:]
    with Path(path).open("w", newline="", encoding="utf-8-sig") as output:
        writer = csv.DictWriter(output, fieldnames=columns)
        writer.writeheader()
        for entry in analysis.measurements:
            values = asdict(entry)
            values["grain_id"] = _spreadsheet_text(entry.grain_id)
            writer.writerow(dict(values, unit=_spreadsheet_text(analysis.summary.unit)))


def write_summary(path: Path | str, analysis: Analysis) -> None:
    row = asdict(analysis.summary)
    row["unit"] = _spreadsheet_text(analysis.summary.unit)
    row.update(
        x_per_pixel=analysis.calibration.x_per_pixel if analysis.calibration else 1,
        y_per_pixel=analysis.calibration.y_per_pixel if analysis.calibration else 1,
    )
    with Path(path).open("w", newline="", encoding="utf-8-sig") as output:
        writer = csv.DictWriter(output, fieldnames=list(row))
        writer.writeheader()
        writer.writerow(row)


def draw_overlay(
    image: Image.Image, grains: Iterable[Grain], roi: Optional[Polygon] = None,
    analysis: Optional[Analysis] = None, *, labels=True,
) -> Image.Image:
    from PIL import ImageDraw, ImageFont

    annotated = image.convert("RGB")
    canvas = ImageDraw.Draw(annotated)
    stroke = max(2, round(max(image.size) / 1400))
    try:
        font = ImageFont.truetype("segoeui.ttf", 4 * stroke + 6)
    except OSError:
        font = ImageFont.load_default()
    measurements = {item.grain_id: item for item in analysis.measurements} if analysis else {}

    def trace(polygon: Polygon, color: str) -> None:
        for ring in polygon.rings:
            canvas.line([*ring, ring[0]], fill=color, width=stroke)

    if roi:
        trace(roi, "#b8dbff")
    for grain in grains:
        entry = measurements.get(grain.id)
        if not grain.confirmed:
            color = "#f5ca6a"
        elif entry and entry.status == "edge":
            color = "#ffa385"
        else:
            color = "#6bf0cf"
        trace(grain.polygon, color)
        if not labels:
            continue
        x, y = grain.polygon.points[0]
        try:
            canvas.text((x + stroke, y + stroke), grain.id, fill=color, font=font,
                        stroke_width=1, stroke_fill="#111823")
        except UnicodeEncodeError:
            pass
    return annotated
