"""Export reviewed particle instances and ROI masks in analysis coordinates."""

import csv
from io import TextIOWrapper
import json
from zipfile import ZipFile

import numpy as np
from PIL import Image

from .core import _mask, _spreadsheet_text
from .review_reports import _atomic_output


def review_roi_mask(width, height, roi):
    if width <= 0 or height <= 0:
        raise ValueError("图像宽高必须为正。")
    if roi is None:
        return np.ones((height, width), dtype=np.bool_)
    valid = np.zeros((height, width), dtype=np.bool_)
    x, y, pixels = _mask(roi, width, height)
    valid[y:y + pixels.shape[0], x:x + pixels.shape[1]] = pixels
    return valid


def grain_label_mask(width, height, grains, roi):
    """Label confirmed outlines intersecting the ROI without losing their edge pixels."""
    valid = review_roi_mask(width, height, roi)
    labels = np.zeros(valid.shape, dtype=np.uint16)
    index = []
    seen_ids = set()
    for grain in grains:
        if grain.id in seen_ids:
            raise ValueError(f"颗粒编号 {grain.id} 重复，无法导出标签索引。")
        seen_ids.add(grain.id)
        if not grain.confirmed:
            continue
        x, y, footprint = _mask(grain.polygon, width, height)
        cut = np.s_[y:y + footprint.shape[0], x:x + footprint.shape[1]]
        if not (footprint & valid[cut]).any():
            continue
        current = labels[cut]
        overlap = current[footprint].max()
        if overlap:
            raise ValueError(f"{grain.id} 与 {index[overlap - 1][1]} 的确认轮廓重叠。请复核后再导出标签。")
        label = len(index) + 1
        if label > np.iinfo(labels.dtype).max:
            raise ValueError("超过 65535 个标签，请分区导出。")
        current[footprint] = label
        index.append((label, grain.id))
    if not index:
        raise ValueError("有效区内没有已确认的颗粒。")
    return labels, tuple(index)


def _binary_roi(values):
    roi = np.asarray(values)
    if roi.ndim != 2 or roi.size == 0 or roi.dtype.kind not in "bui":
        raise ValueError("有效区掩膜必须是非空的二维二值图像。")
    highest = roi.max()
    if highest <= 0 or np.any((roi != 0) & (roi != highest)):
        raise ValueError("有效区掩膜需要背景和单一前景值，且包含有效像素。")
    return roi.astype(np.bool_, copy=False)


def write_review_roi_mask(path, roi_mask):
    """Write the exact pixel mask used as the measured region."""
    roi = _binary_roi(roi_mask)
    with _atomic_output(path) as draft, Image.fromarray(roi) as image:
        image.save(draft, format="PNG")


def _write_png(bundle, name, values):
    with Image.fromarray(values) as image, bundle.open(name, "w") as stream:
        image.save(stream, format="PNG")


def write_review_label_bundle(path, labels, index, *, roi_mask=None, calibration=None):
    """Store a 16-bit instance image and optional ROI and physical pixel spacing."""
    values = np.asarray(labels)
    if (values.ndim != 2 or not values.size or values.dtype.kind not in "ui"
            or values.min() < 0 or not 0 < values.max() <= 65535):
        raise ValueError("颗粒标签必须是非空的二维非负整数图像，最大标签为 65535。")
    roi = None if roi_mask is None else _binary_roi(roi_mask)
    if roi is not None and roi.shape != values.shape:
        raise ValueError("有效区掩膜与颗粒标签的尺寸必须一致。")
    spacing = None if calibration is None else {
        "x_per_pixel": calibration.x_per_pixel,
        "y_per_pixel": calibration.y_per_pixel,
        "unit": calibration.unit,
    }
    metadata = {
        "schema_version": 1,
        "coordinate_space": "EXIF-oriented source image pixel grid",
        "label_image": "grain-labels.png",
        "label_index": "label-index.csv",
        "roi_mask": "roi-mask.png" if roi is not None else None,
        "roi_pixels": int(np.count_nonzero(roi)) if roi is not None else None,
        "image_size": [values.shape[1], values.shape[0]],
        "calibration": spacing,
    }
    with _atomic_output(path) as draft, ZipFile(draft, "w") as bundle:
        _write_png(bundle, "grain-labels.png", values.astype(np.uint16, copy=False))
        if roi is not None:
            _write_png(bundle, "roi-mask.png", roi)
        with bundle.open("label-index.csv", "w") as stream:
            with TextIOWrapper(stream, encoding="utf-8-sig", newline="") as text:
                writer = csv.writer(text)
                writer.writerow(("label", "grain_id"))
                writer.writerows((label, _spreadsheet_text(identifier)) for label, identifier in index)
        bundle.writestr("mask-metadata.json", json.dumps(metadata, ensure_ascii=False, allow_nan=False, indent=2) + "\n")
