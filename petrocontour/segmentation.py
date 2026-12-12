"""Full resolution, editable segmentation. No physical scale is needed to trace pixels."""

from dataclasses import asdict, replace

import numpy as np
from PIL import Image, ImageOps

from .core import _component_spans, _trace_spans
from .csd_segmentation import SegmentationConfig, _threshold_roi
from .project import photo_sha256
from .review_masks import review_roi_mask


def automatic_config(image, valid):
    """Separate two luminance populations by Otsu and propose the smaller one."""
    histogram = np.bincount(np.asarray(image.convert("L"))[valid], minlength=256)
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


def segment_photo(image, roi, config=None):
    allowed = review_roi_mask(*image.size, roi)
    automatic = config is None
    if automatic:
        config = automatic_config(image, allowed)
    _threshold_roi(image, 0, 0, allowed, config)
    category = {"bright": "亮颗粒", "dark": "暗颗粒", "warm": "暖色颗粒"}[config.method]
    outlines = trace_categories([(category, allowed)], config.min_area_px, config.max_area_px)
    return outlines, {"source": "otsu" if automatic else "threshold", **asdict(config)}


def segment_samples(result, points, minimum, selected=None):
    indexes = range(len(result.samples)) if selected is None else [selected]
    layers = ((f"灰度 {result.samples[i]:.12g}", result.class_map == i + 1) for i in indexes)
    # The recognition preview filters the union. Apply the particle cutoff to each class separately.
    contours = trace_categories(layers, minimum)
    return contours, {"source": "samples", "levels": list(result.samples), "points": list(map(list, points)),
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
    updated = replace(project, grains=[], segmentation=settings,
                      options=replace(project.options, categories=(), confirmed_only=False))
    for category, polygon in outlines:
        updated.add_grain(polygon, confirmed=False, category=category)
    return updated
