"""Normalize image, mask and measurement inputs and run automatic CSD export."""

import argparse
import csv
from dataclasses import asdict, replace
import json
import math
from pathlib import Path

from . import __version__
from .core import Calibration, Polygon, _spreadsheet_text, draw_overlay, open_image
from .analysis_session import measure, scoped_grains
from .csd import calculate_csd, normalized_shape
from .csd_export import write_csd_outputs
from .csd_inputs import from_analysis, load_csd, load_mask, load_table
from .csd_segmentation import SegmentationConfig, segment_grains
from .project import load_project, photo_sha256


KINDS = {
    ".csv": "table", ".tsv": "table", ".txt": "table", ".xlsx": "table", ".zip": "table",
    ".csd": "csd", ".pcproj": "project",
    ".jpg": "image", ".jpeg": "image", ".png": "image", ".tif": "image",
    ".tiff": "image", ".bmp": "image",
}


def _number_list(text):
    return tuple(float(piece) for piece in text.replace(":", ",").split(","))


def _scale(value):
    if type(value) not in (float, int) or not math.isfinite(value) or value <= 0:
        raise ValueError("图像或掩膜需要已知的正毫米/像素校准值。")
    return Calibration(value, value, "mm")


def _image_roi(path, photo, whole_frame):
    if path is None:
        if not whole_frame:
            raise ValueError("原图需要已有 ROI JSON，或选择把全图作为有效分析区。")
        w, h = photo.image.size
        return Polygon(((0, 0), (w, 0), (w, h), (0, h))), None
    record = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(record, dict):
        raise ValueError("ROI JSON 需要包含 points 和可选的 holes。")
    recorded_scale = record.get("scale_mm_per_pixel")
    if "roi" in record:
        size = (record.get("width", photo.width), record.get("height", photo.height))
        if size != photo.image.size:
            raise ValueError("ROI 的图像尺寸与正在分析的原图不一致。")
        if record.get("source_sha256") and photo_sha256(photo.path) != record["source_sha256"]:
            raise ValueError("ROI 记录的原图校验值与当前文件不一致。")
        record = record["roi"]
    if not isinstance(record, dict) or "points" not in record:
        raise ValueError("ROI JSON 需要包含 points 和可选的 holes。")
    return Polygon(record["points"], record.get("holes", ())), recorded_scale


def _write_grains(path, grains):
    with path.open("w", encoding="utf-8-sig", newline="") as file:
        writer = csv.writer(file)
        writer.writerow(("grain_id", "major_mm", "minor_mm", "area_mm2"))
        for grain in grains:
            writer.writerow((_spreadsheet_text(grain.grain_id), grain.major_mm, grain.minor_mm, grain.area_mm2))


def run_csd_job(
    source, output_dir, *, kind="auto", unit=None, effective_area=None, area_unit=None,
    mm_per_pixel=None, roi_path=None, labelled=False, whole_frame=False, segmentation=None,
    shape=None, edges=None, bins_per_decade=None, bootstrap=256, summary_path=None, dataset=None, invert=False,
):
    source = Path(source)
    output_dir = Path(output_dir)
    roi_path = Path(roi_path) if roi_path else None
    summary_path = Path(summary_path) if summary_path else None
    if kind == "auto":
        kind = KINDS.get(source.suffix.lower())
    input_notes = {}
    preview = None
    grouped = None
    if kind == "table":
        data = load_table(
            source, unit=unit, effective_area=effective_area, area_unit=area_unit, summary_path=summary_path,
        )
    elif kind == "csd":
        data = load_csd(source, unit=unit, effective_area=effective_area, area_unit=area_unit, dataset=dataset)
        input_notes["legacy_dataset_selection"] = dataset
    elif kind == "mask":
        data = load_mask(
            source, calibration=_scale(mm_per_pixel), roi_path=roi_path, effective_area=effective_area,
            area_unit=area_unit, labelled=labelled, whole_frame=whole_frame, invert=invert,
        )
        input_notes.update(pixel_size_mm=mm_per_pixel, mask_kind="labels" if labelled else "binary",
                           inverted_foreground=invert,
                           region=roi_path.name if roi_path else ("whole frame" if whole_frame else "supplied area"))
    elif kind == "project":
        project = load_project(source)
        photo = open_image(project.image_path)
        if project.calibration is None:
            raise ValueError("已有项目需要物理标尺。")
        if project.image_size and tuple(project.image_size) != photo.image.size:
            raise ValueError("已有项目的图像尺寸与原图不一致。")
        if project.sha256 and project.sha256 != photo_sha256(photo.path):
            raise ValueError("已有项目的图像校验未通过。")
        grains = scoped_grains(project)
        if project.options.groups and shape is None:
            from .analysis_session import compute_results
            if bins_per_decade is not None or edges is not None:
                project.options = replace(project.options, edges=() if edges is None else tuple(edges),
                                          bins=project.options.bins if bins_per_decade is None else bins_per_decade)
            grouped = compute_results(project, photo.image.size, bootstrap=bootstrap)
            if not grouped.rows:
                raise ValueError(grouped.note)
            analysis = grouped.analysis
        else:
            analysis = measure(grains, photo.image.size, project.roi, project.calibration)
        if shape is None:
            shape = project.options.axes or "auto"
        if bins_per_decade is None and edges is None:
            bins_per_decade = project.options.bins
            edges = project.options.edges or None
        input_notes.update(options=asdict(project.options), segmentation=project.segmentation,
                           pending_in_scope=sum(not g.confirmed for g in grains))
        data = from_analysis(analysis, name=project.specimen or source.stem)
        data = replace(data, source=source.name)
        input_notes.update(photo_dimensions_px=list(photo.image.size), region="project ROI")
    elif kind == "image":
        photo = open_image(source)
        roi, recorded_scale = _image_roi(roi_path, photo, whole_frame)
        calibration = _scale(mm_per_pixel if mm_per_pixel is not None else recorded_scale)
        config = SegmentationConfig(**(segmentation or {}))
        found = segment_grains(photo.image, roi, calibration, config)
        data = from_analysis(found.analysis, name=source.stem)
        data = replace(data, source=source.name, warnings=(*data.warnings,
            "颗粒来自原图的阈值连通区域。矿物归属、粘连边界和漏检尚需独立数据验证。",
        ))
        input_notes.update(
            photo_dimensions_px=list(photo.image.size), pixel_size_mm=calibration.x_per_pixel,
            scale_source="ROI JSON" if mm_per_pixel is None else "explicit",
            region=roi_path.name if roi_path else "whole frame", segmentation=asdict(config),
            segmentation_diagnostics=asdict(found.diagnostics), segmentation_dependent=True,
        )
        preview = (photo.image, found.grains, roi, found.analysis)
    else:
        raise ValueError("请选择岩相图像、二值/标签掩膜、测量表、.csd 或 .pcproj 项目。")

    shape_mode = "auto" if shape is None else shape
    if bins_per_decade is None:
        bins_per_decade = 4
    if isinstance(shape, str) and shape == "source":
        if data.shape is None:
            raise ValueError("来源未记录三轴比。可选自动估算或显式输入短轴:中轴:长轴。")
        shape_mode = data.shape
    elif isinstance(shape, str) and shape not in {"auto", "sphere"}:
        shape_mode = normalized_shape(_number_list(shape))
    if grouped:
        rows, metadata = grouped.rows, grouped.metadata
    else:
        rows, metadata = calculate_csd(
            data, shape=shape_mode, edges=edges, bins_per_decade=bins_per_decade, bootstrap=bootstrap,
        )
    metadata.update(
        petrocontour_version=__version__,
        input={"kind": kind, "name": source.name, "sha256": photo_sha256(source), **input_notes},
        output_interpretation="3-D estimate under the stated shape and sampling model",
    )
    if isinstance(shape, str) and shape == "source":
        metadata["model"]["shape_source"] = "explicit legacy-source axes interpreted as ellipsoid ratios"
    outputs = write_csd_outputs(output_dir, rows, metadata)
    normalized = output_dir / "observed_grains.csv"
    _write_grains(normalized, data.grains)
    outputs["observed_grains"] = normalized
    if preview:
        overlay = draw_overlay(*preview)
        overlay.thumbnail((1600, 1600))
        outputs["segmentation_preview"] = output_dir / "segmentation_preview.jpg"
        overlay.save(outputs["segmentation_preview"], quality=90)
    return outputs


def main(argv=None):
    parser = argparse.ArgumentParser(prog="PetroContour csd", description="Run the automatic CSD analysis.")
    parser.add_argument("source", type=Path)
    parser.add_argument("--output", type=Path, required=True, help="output directory for CSV, SVG and provenance")
    parser.add_argument("--kind", choices=("auto", "image", "mask", "table", "csd", "project"), default="auto")
    parser.add_argument("--unit", help="length unit for an external measurement table")
    parser.add_argument("--area", type=float, dest="effective_area", help="measured effective analysis area")
    parser.add_argument("--area-unit", help="unit for the area, e.g. mm2")
    parser.add_argument("--summary", type=Path, dest="summary_path", help="paired PetroContour summary CSV")
    parser.add_argument("--mm-per-pixel", type=float)
    parser.add_argument("--roi", type=Path, dest="roi_path", help="polygon JSON for a raw photo, binary ROI image for a mask")
    parser.add_argument("--whole-frame", action="store_true", help="use all pixels as the analysis region")
    parser.add_argument("--labelled", action="store_true", help="nonzero integer pixel labels identify separate grains")
    parser.add_argument("--invert", action="store_true", help="use black foreground in a binary mask")
    parser.add_argument("--dataset", type=int, choices=(1, 2), help="select a raw population in a legacy .csd file")
    parser.add_argument("--segmentation", choices=("bright", "dark", "warm"), default="bright")
    parser.add_argument("--threshold", type=int, default=128)
    parser.add_argument("--min-area-px", type=int, default=20)
    parser.add_argument("--max-area-px", type=int)
    parser.add_argument("--median", type=int, default=1)
    parser.add_argument("--shape", help="auto, sphere, source or S:I:L for the ellipsoid model")
    parser.add_argument("--edges", type=_number_list, help="explicit comma-separated bin boundaries in mm")
    parser.add_argument("--bins-per-decade", type=int)
    parser.add_argument("--bootstrap", type=int, default=256)
    args = vars(parser.parse_args(argv))
    output = args.pop("output")
    source = args.pop("source")
    args["segmentation"] = {
        "method": args.pop("segmentation"), "threshold": args.pop("threshold"),
        "min_area_px": args.pop("min_area_px"), "max_area_px": args.pop("max_area_px"),
        "median_kernel": args.pop("median"),
    }
    try:
        files = run_csd_job(source, output, **args)
    except (ValueError, OSError, RuntimeError) as error:
        parser.error(str(error))
    for path in files.values():
        print(path)
    return 0
