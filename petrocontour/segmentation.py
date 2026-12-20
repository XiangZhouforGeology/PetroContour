"""Full resolution, editable segmentation. No physical scale is needed to trace pixels."""

from dataclasses import asdict, replace
import heapq

import numpy as np
from PIL import Image, ImageOps

from .core import _completed_components, _component_spans, _trace_spans
from .csd_segmentation import SegmentationConfig, _threshold_roi
from .project import photo_sha256
from .review_masks import review_roi_mask


def automatic_config(image, valid):
    """Separate two luminance populations by Otsu and propose the smaller one."""
    mask = None if valid.all() else Image.fromarray(valid)
    histogram = np.asarray(image.convert("L").histogram(mask))
    counts = histogram.cumsum().astype(float)
    total = counts[-1]
    sums = (histogram * np.arange(256)).cumsum()
    inside = (counts > 0) & (counts < total)
    if not inside.any():
        raise ValueError("分析区内缺少灰度差异。请调整分析区或用灰度取样。")
    score = np.zeros(256)
    score[inside] = (total * sums[inside] - counts[inside] * sums[-1]) ** 2 / (
        counts[inside] * (total - counts[inside])
    )
    split = int(np.argmax(score))
    bright = counts[split] >= total / 2
    return SegmentationConfig("bright" if bright else "dark", split + int(bright), 20, median_kernel=3)


def trace_categories(layers, minimum=1, maximum=None, *, span_limit=600_000, grain_limit=20_000):
    """Keep touching classes distinct. Each layer is a boolean array in oriented photo space."""
    contours = []
    spans = 0
    for category, pixels in layers:
        spans += int(np.count_nonzero(pixels[:, 0])) + int(np.count_nonzero(pixels[:, 1:] & ~pixels[:, :-1]))
        if spans > span_limit:
            raise ValueError("分割过于密集，请调整灰度范围、去噪或缩小分析区。")
        for count, runs in _component_spans(pixels):
            if count < minimum or (maximum is not None and count > maximum):
                continue
            if len(contours) >= grain_limit:
                raise ValueError(f"颗粒超过 {grain_limit:,} 个，请提高最小颗粒面积或缩小分析区。")
            contours.append((category, _trace_spans(runs, 1.0, 1.0)))
    if not contours:
        raise ValueError("没有符合条件的颗粒。请调整灰度、目标明暗或最小面积。原有轮廓已保留。")
    return contours


def _filter_regions(pixels, config, automatic):
    """Bound retained runs and outlines without truncating by scan order.

    For automatic discovery only, evict entire area classes, smallest first.
    The cutoff is monotone. No equal-area objects straddling it are split.
    """
    minimum = config.min_area_px
    by_area, sizes = {}, []
    kept = spans = eligible = 0
    for runs in _completed_components(pixels, config.max_spans):
        area = sum(right - left for _, left, right in runs)
        if area < config.min_area_px or (config.max_area_px is not None and area > config.max_area_px):
            continue
        eligible += 1
        if area < minimum:
            continue
        if area not in by_area:
            heapq.heappush(sizes, area)
            by_area[area] = []
        by_area[area].append(runs)
        kept += 1
        spans += len(runs)
        while kept > config.max_grains or spans > config.max_spans:
            if not automatic:
                raise ValueError("超出分割容量。请提高最小面积、增加去噪或缩小分析区。未更改手动参数。")
            smallest = heapq.heappop(sizes)
            removed = by_area.pop(smallest)
            minimum = smallest + 1
            kept -= len(removed)
            spans -= sum(map(len, removed))
    regions = [runs for group in by_area.values() for runs in group]
    if not regions:
        if eligible:
            raise ValueError("同等大小的候选过多。请圈定较小分析区或按明暗或颜色分割。")
        raise ValueError("没有符合条件的颗粒。请调整灰度、目标明暗或最小面积。原有轮廓已保留。")
    for runs in regions:
        runs.sort()
    regions.sort(key=lambda runs: runs[0])
    return regions, minimum, eligible - kept


def segment_photo(image, roi, config=None, *, target=""):
    allowed = review_roi_mask(*image.size, roi)
    automatic = config is None
    if automatic:
        config = automatic_config(image, allowed)
    raw_spans = _threshold_roi(image, 0, 0, allowed, config, streaming=True)
    regions, minimum, removed = _filter_regions(allowed, config, automatic)
    del allowed
    category = {"bright": "亮颗粒", "dark": "暗颗粒", "warm": "暖色颗粒"}[config.method]
    # Release each component's scanlines as its editable contour is built.
    regions.reverse()
    outlines = []
    # Full resolution contours share a small set of exact pixel coordinates.
    # Keep this pool local and bounded, independent of future images.
    grid = tuple(map(float, range(max(image.size) + 1))) if max(image.size) <= 65536 else None
    while regions:
        outlines.append((target or category, _trace_spans(regions.pop(), 1.0, 1.0, grid=grid)))
    settings = {"source": "otsu" if automatic else "threshold", **asdict(config),
                "raw_spans": raw_spans, "min_area_px": minimum}
    if removed:
        settings.update(initial_min_area_px=config.min_area_px, excluded_by_capacity=removed)
    if target:
        settings["candidate_target"] = target
    return outlines, settings


def segment_samples(result, points, minimum, selected=None, targets=None):
    indexes = range(len(result.samples)) if selected is None else [selected]
    names = list(targets) if targets is not None else [""] * len(result.samples)
    if len(names) != len(result.samples) or any(not isinstance(n, str) or len(n) > 80 for n in names):
        raise ValueError("请为每个灰度样点选择一个有效类别，名称最多 80 字。")
    groups = {}
    for i in indexes:
        name = names[i].strip() or f"灰度 {result.samples[i]:.12g}"
        groups.setdefault(name, []).append(i+1)
    layers = ((name, result.class_map == ids[0] if len(ids) == 1 else np.isin(result.class_map, ids))
              for name, ids in groups.items())
    # The recognition preview filters the union. Apply the particle cutoff to each class separately.
    contours = trace_categories(layers, minimum)
    return contours, {"source": "samples", "levels": list(result.samples), "points": list(map(list, points)),
                      "sample_targets": names,
                      "tolerance": result.tolerance, "min_area_px": minimum, "selected": selected}


def segment_maps(paths, size, roi, minimum, *, by_value=False):
    """Read registered mask products. Never rescale, infer registration or assign overlapping pixels."""
    valid = review_roi_mask(*size, roi)
    used = np.zeros_like(valid)
    files = []

    def layers():
        for path in paths:
            with Image.open(path) as source:
                labels = np.asarray(ImageOps.exif_transpose(source))
            if labels.shape != valid.shape or labels.dtype.kind not in "bui" or labels.min() < 0:
                raise ValueError(f"{path.name} 需要与原图同尺寸、已配准的单通道非负整数掩膜。")
            files.append({"name": path.name, "sha256": photo_sha256(path)})
            foreground = (labels != 0) & valid
            if (used & foreground).any():
                raise ValueError("所选掩膜在分析区内有重叠。请先明确公共像素归属，或分别分析。")
            used[:] |= foreground
            if by_value:
                values = np.unique(labels[foreground])
                if len(values) > 64:
                    raise ValueError("单图类别超过 64 种，请使用离散类别图，或按文件区分类别。")
                for value in values:
                    yield f"{path.stem[:55]} · {value}", foreground & (labels == value)
            else:
                yield path.stem[:80], foreground

    contours = trace_categories(layers(), minimum)
    return contours, {"source": "registered_masks", "files": files, "by_value": by_value, "min_area_px": minimum}


def apply_segmentation(project, outlines, settings):
    """Return an independent replacement. Review/undo history is owned by the caller."""
    # Re-segmentation creates new identifiers. Keep reusable intensity and category rules only.
    updated = replace(project, grains=[], segmentation=settings,
                      options=replace(project.options, categories=(), confirmed_only=False,
                                      groups=tuple(r for r in project.options.groups if not r.ids)))
    for category, polygon in outlines:
        updated.add_grain(polygon, confirmed=False, category=category)
    return updated
