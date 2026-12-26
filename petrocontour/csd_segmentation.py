"""Reproducible full-resolution segmentation for calibrated CSD inputs."""

from __future__ import annotations

from dataclasses import dataclass
import math
from numbers import Integral

import numpy as np
from PIL import Image, ImageFilter

from .core import (
    Analysis, Calibration, Grain, Polygon, SegmentationLimitError, _component_spans, _mask, _trace_spans, analyze,
)


def _integer(value, minimum: int, maximum: int | None = None) -> bool:
    return (
        isinstance(value, Integral)
        and not isinstance(value, bool)
        and value >= minimum
        and (maximum is None or value <= maximum)
    )


@dataclass(frozen=True)
class SegmentationConfig:
    """Threshold choices stated in source pixel units and recorded with results.

    Bright and dark use PIL's grayscale luminance. Warm uses the positive
    red-minus-blue difference where red is at least as strong as green.
    """

    method: str = "bright"
    threshold: int = 128
    min_area_px: int = 20
    max_area_px: int | None = None
    median_kernel: int = 1
    # Optional caller-supplied guards. Never change the physical inclusion rule to fit them.
    max_spans: int | None = None
    max_grains: int | None = None

    def __post_init__(self) -> None:
        if self.method not in ("bright", "dark", "warm"):
            raise ValueError("Choose bright, dark, or warm segmentation.")
        if not _integer(self.threshold, 1 if self.method == "warm" else 0, 255):
            raise ValueError("The threshold must be an integer from 0 to 255 (1 to 255 for warm).")
        if not _integer(self.min_area_px, 1):
            raise ValueError("Minimum component area must be a positive pixel count.")
        if self.max_area_px is not None and not _integer(self.max_area_px, self.min_area_px):
            raise ValueError("Maximum component area must be at least the minimum area.")
        if not _integer(self.median_kernel, 1, 7) or self.median_kernel % 2 == 0:
            raise ValueError("The median kernel must be 1, 3, 5, or 7 pixels.")
        if any(v is not None and not _integer(v, 1) for v in (self.max_spans, self.max_grains)):
            raise ValueError("The segmentation resource limits must be positive integers.")


@dataclass(frozen=True)
class SegmentationDiagnostics:
    """Counts measured before and after size filtering; no implicit truncation."""

    roi_pixels: int
    foreground_pixels: int
    foreground_spans: int
    components: int
    rejected_small: int
    rejected_large: int
    accepted_pixels: int
    accepted_components: int
    complete_components: int
    edge_components: int
    algorithm: str = "pixel-threshold-4connected-v1"
    evidence: str = "segmentation-dependent"


@dataclass(frozen=True)
class SegmentationResult:
    grains: tuple[Grain, ...]
    analysis: Analysis
    diagnostics: SegmentationDiagnostics
    roi: Polygon
    calibration: Calibration
    config: SegmentationConfig


def _score(image: Image.Image, method: str) -> Image.Image:
    if method != "warm":
        return image.convert("L")
    rgb = np.asarray(image if image.mode == "RGB" else image.convert("RGB"))
    red, green, blue = (rgb[:, :, index] for index in range(3))
    chroma = np.subtract(red, blue, dtype=np.int16)
    chroma[red < green] = 0
    np.maximum(chroma, 0, out=chroma)
    return Image.fromarray(chroma.astype(np.uint8))


def _threshold_strip(score: Image.Image, config: SegmentationConfig) -> np.ndarray:
    kernel = config.median_kernel
    if kernel > 3:
        score = score.filter(ImageFilter.MedianFilter(kernel))
    values = np.asarray(score)
    mask = values <= config.threshold if config.method == "dark" else values >= config.threshold
    if kernel != 3:
        return mask
    # A thresholded 3x3 median passes precisely when at least five pixels
    # pass that same inclusive threshold. Replicate image edges like Pillow.
    padded = np.pad(mask.view(np.uint8), 1, mode="edge")
    rows = padded[:, :-2] + padded[:, 1:-1] + padded[:, 2:]
    return rows[:-2] + rows[1:-1] + rows[2:] >= 5


def _threshold_roi(
    image: Image.Image, x: int, y: int, allowed: np.ndarray, config: SegmentationConfig,
    *, streaming: bool = False, progress=None,
) -> int:
    """Threshold in strips to avoid allocating a full-resolution RGB copy."""
    height, width = allowed.shape
    feather = config.median_kernel // 2
    left, right = max(0, x - feather), min(image.width, x + width + feather)
    spans = 0
    for start in range(0, height, 256):
        if progress:
            progress("提取前景", start, height)
        stop = min(start + 256, height)
        top, bottom = max(0, y + start - feather), min(image.height, y + stop + feather)
        score = _score(image.crop((left, top, right, bottom)), config.method)
        first_row, first_column = y + start - top, x - left
        pixels = _threshold_strip(score, config)[
            first_row:first_row + stop - start, first_column:first_column + width,
        ]
        part = allowed[start:stop]
        part &= pixels
        spans += int(np.count_nonzero(part[:, 0]))
        spans += int(np.count_nonzero(part[:, 1:] & ~part[:, :-1]))
        if not streaming and config.max_spans is not None and spans > config.max_spans:
            raise SegmentationLimitError(
                f"The threshold mask exceeded {config.max_spans:,} foreground spans. "
                "Adjust the threshold, median filter or analysis region, or change the explicit limit.",
            )
    return spans


def _translated(polygon: Polygon, x: int, y: int) -> Polygon:
    def shifted(ring):
        return [(column + x, row + y) for column, row in ring]

    return Polygon(shifted(polygon.points), [shifted(hole) for hole in polygon.holes])


def segment_grains(
    image: Image.Image,
    roi: Polygon,
    calibration: Calibration,
    config: SegmentationConfig = SegmentationConfig(),
) -> SegmentationResult:
    """Threshold a calibrated oriented image, then measure all retained objects.

    Foreground connectivity is four-neighbor. Touching foreground pixels remain
    together. The ROI is clipped to the image, so objects touching a clip edge
    retain their in-ROI area and are excluded from complete-grain sizes by core.
    These masks implement photometric selections, which require separate
    validation against geologically labeled material.
    """
    if not isinstance(roi, Polygon):
        raise ValueError("An explicit analysis region is required.")
    if not isinstance(calibration, Calibration) or calibration.unit.casefold() not in {
        "nm", "μm", "mm", "cm", "m",
    }:
        raise ValueError("A physical pixel calibration in nm, µm, mm, cm or m is required.")
    x, y, foreground = _mask(roi, image.width, image.height)
    roi_pixels = int(np.count_nonzero(foreground))
    if not roi_pixels:
        raise ValueError("The analysis region contains no image pixels.")

    spans = _threshold_roi(image, x, y, foreground, config)
    foreground_pixels = int(np.count_nonzero(foreground))
    components = _component_spans(foreground) if spans else []
    del foreground
    rejected_small = 0
    rejected_large = 0
    accepted = []
    for count, runs in components:
        if count < config.min_area_px:
            rejected_small += 1
        elif config.max_area_px is not None and count > config.max_area_px:
            rejected_large += 1
        else:
            accepted.append((count, runs))
    if config.max_grains is not None and len(accepted) > config.max_grains:
        raise SegmentationLimitError(
            f"The threshold mask produced {len(accepted):,} eligible objects, exceeding the "
            f"explicit limit of {config.max_grains:,}. Review the threshold, component area or limit.",
        )

    accepted.sort(key=lambda component: component[1][0][:2])
    grains = tuple(
        Grain(f"A{index:05d}", _translated(_trace_spans(runs, 1.0, 1.0), x, y))
        for index, (_, runs) in enumerate(accepted, start=1)
    )
    accepted_pixels = sum(count for count, _ in accepted)
    component_count = len(components)
    del accepted, components
    measurements = analyze(image.width, image.height, grains, roi, calibration)
    summary = measurements.summary
    if not math.isclose(summary.area_fraction, accepted_pixels / roi_pixels, rel_tol=1e-12):
        raise ArithmeticError("The final contours did not preserve the accepted threshold mask area.")
    return SegmentationResult(
        grains, measurements,
        SegmentationDiagnostics(
            roi_pixels, foreground_pixels, spans, component_count, rejected_small,
            rejected_large, accepted_pixels, len(grains), summary.complete_count, summary.edge_count,
        ),
        roi, calibration, config,
    )
