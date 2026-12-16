"""Full-resolution matching of sampled grayscale values in geological images."""

from __future__ import annotations

from dataclasses import dataclass
import math
from operator import index
from pathlib import Path
from typing import Iterable

import numpy as np
from PIL import Image, ImageOps

from .core import Polygon, _completed_components, _mask


@dataclass(frozen=True)
class GrayResult:
    """Assignments are one-based sample indices, with zero for unmatched pixels."""

    class_map: np.ndarray
    mask: np.ndarray
    samples: tuple[float, ...]
    tolerance: float
    class_counts: tuple[int, ...]
    roi_pixels: int


def gray_pixels(image: Image.Image) -> np.ndarray:
    """Return the grayscale plane in the supplied image's coordinate system.

    Native L, 16-bit integer, I, and F images retain their scalar values.
    Color and other images are converted with Pillow's L mode.
    """
    mode = image.mode
    if mode in {"L", "I", "F"} or mode.startswith("I;16"):
        return np.asarray(image)
    return np.asarray(image.convert("L"))


def open_gray(path: Path | str) -> np.ndarray:
    """Read the first image frame with the same EXIF orientation as the workspace."""
    with Image.open(path) as image:
        return gray_pixels(ImageOps.exif_transpose(image))


def _plane(pixels: np.ndarray) -> np.ndarray:
    plane = np.asarray(pixels)
    if plane.ndim != 2 or not plane.size or plane.dtype.kind not in "buif":
        raise ValueError("需要非空的单通道灰度图像。")
    return plane


def read_gray(pixels: np.ndarray, x: float, y: float) -> float:
    """Read the pixel whose half-open cell contains the image-edge coordinates."""
    plane = _plane(pixels)
    height, width = plane.shape
    if not (0 <= x < width and 0 <= y < height):
        raise ValueError("采样坐标位于图像外。")
    value = float(plane[math.floor(y), math.floor(x)])
    if not math.isfinite(value):
        raise ValueError("该像素没有有限灰度值，请重新取样。")
    return value


def _parameters(samples: Iterable[float], tolerance: float, min_area_px: int):
    try:
        levels = tuple(float(sample) for sample in samples)
        radius = float(tolerance)
    except (TypeError, ValueError, OverflowError):
        raise ValueError("灰度样本和容差须为有效数值。") from None
    if not levels or len(levels) > np.iinfo(np.uint16).max or not all(map(math.isfinite, levels)):
        raise ValueError("请选择 1 到 65535 个有效灰度样本。")
    if not math.isfinite(radius) or radius < 0:
        raise ValueError("灰度容差须为非负有限数值。")
    try:
        min_area = index(min_area_px)
    except TypeError:
        raise ValueError("最小连通区域面积须为正整数像素数。") from None
    if min_area < 1 or isinstance(min_area_px, bool):
        raise ValueError("最小连通区域面积须为正整数像素数。")
    return levels, radius, min_area


def _assign(plane, output, roi_mask, values, original_labels, radius):
    # An RGB/L image has only 256 possible intensities. Resolve all ties once
    # with the same matching code as floating-point and high-bit-depth inputs.
    if plane.dtype == np.uint8:
        lookup = np.empty((1, 256), dtype=np.uint16)
        _match_levels(np.arange(256)[None, :], lookup, None, values, original_labels, radius)
        rows = max(1, 131_072 // plane.shape[1])
        for start in range(0, plane.shape[0], rows):
            part = slice(start, start + rows)
            output[part] = lookup[0, plane[part]]
            if roi_mask is not None:
                output[part][~roi_mask[part]] = 0
        return
    _match_levels(plane, output, roi_mask, values, original_labels, radius)


def _match_levels(plane, output, roi_mask, values, original_labels, radius):
    # Process a bounded number of pixels per step. Binary search needs only the
    # two neighboring gray levels, regardless of the number of samples.
    rows_per_block = max(1, 131_072 // plane.shape[1])
    for start in range(0, plane.shape[0], rows_per_block):
        stop = start + rows_per_block
        block = plane[start:stop].astype(np.float64, copy=False)
        right = np.searchsorted(values, block).clip(0, values.size - 1)
        left = np.maximum(right - 1, 0)
        with np.errstate(invalid="ignore", over="ignore"):
            left_distance = np.abs(block - values[left])
            right_distance = np.abs(block - values[right])
        left_label, right_label = original_labels[left], original_labels[right]
        choose_left = (left_distance < right_distance) | (
            (left_distance == right_distance) & (left_label < right_label)
        )
        best_distance = np.where(choose_left, left_distance, right_distance)
        matched = np.isfinite(block) & (best_distance <= radius)
        if roi_mask is not None:
            matched &= roi_mask[start:stop]
        output[start:stop] = np.where(matched, np.where(choose_left, left_label, right_label), 0)


def recognize_grays(
    pixels: np.ndarray,
    samples: Iterable[float],
    tolerance: float,
    *,
    roi: Polygon | None = None,
    min_area_px: int = 1,
) -> GrayResult:
    """Assign each finite ROI pixel to its nearest sample within the tolerance.

    Samples and tolerance use the source plane's grayscale units. The tolerance
    includes its endpoints, and exact ties favor the earliest supplied sample.
    If a minimum area is specified, smaller four-connected foreground regions
    are removed from both the binary mask and the class map.
    """
    plane = _plane(pixels)
    levels, radius, minimum = _parameters(samples, tolerance, min_area_px)
    labels = np.zeros(plane.shape, dtype=np.uint16)
    values, first = np.unique(levels, return_index=True)
    first = (first + 1).astype(np.uint16)
    if roi is None:
        count = plane.size
        _assign(plane, labels, None, values, first, radius)
    else:
        height, width = plane.shape
        x, y, valid = _mask(roi, width, height)
        count = int(np.count_nonzero(valid))
        if count:
            region = np.s_[y:y + valid.shape[0], x:x + valid.shape[1]]
            _assign(plane[region], labels[region], valid, values, first, radius)

    matched = labels > 0
    if minimum > 1:
        for spans in _completed_components(matched):
            if len(spans) < minimum and sum(right - left for _, left, right in spans) < minimum:
                for y, left, right in spans:
                    labels[y, left:right] = 0
                    matched[y, left:right] = False
    # bincount converts its input to native integer width. Bound that scratch
    # buffer even when a micrograph contains tens of millions of pixels.
    flat = labels.ravel()
    totals = np.zeros(len(levels) + 1, dtype=np.int64)
    for start in range(0, flat.size, 131_072):
        totals += np.bincount(flat[start:start + 131_072], minlength=len(totals))
    class_counts = tuple(map(int, totals[1:]))
    return GrayResult(labels, matched, levels, radius, class_counts, count)
