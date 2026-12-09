"""Measure the same PL29 ROI and raster objects with PetroContour and ImageJ."""

import argparse
from collections import Counter
import csv
from dataclasses import asdict, replace
import hashlib
import json
from pathlib import Path
import re

import numpy as np
from PIL import Image

from petrocontour import __version__
from petrocontour.core import Calibration, Grain, Polygon, _mask, analyze, open_image, suggest_grains
from petrocontour.project import Project, export_analysis, photo_sha256, save_project


PANORAMA_SHA256 = "1e924910835a3fbd253b975714edab659cce295b1ce9687c185e602b61bcd839"
SCALE_LINES = {
    "upper": ((5279.5, 749.5), (5547.0, 749.5)),
    "lower": ((5363.5, 9537.5), (5631.0, 9537.5)),
}
PAPER_RED_REFERENCE = {
    "table": 2,
    "analysis_type": "independent",
    "grain_count": 961,
    "roi_area_mm2": 380.02,
    "area_fraction": 0.127,
    "four_largest_mean_mm": 1.09,
    "four_largest_sd_mm": 0.07,
    "doi": "10.13745/j.esf.sf.2020.5.34",
    "roi_match": "largest colored frame and largest published independent area; original region file unavailable",
}


def _polygon(record):
    return Polygon(record["points"], record.get("holes", ()))


def _csv(path, rows):
    rows = list(rows)
    with path.open("w", newline="", encoding="utf-8-sig") as file:
        if rows:
            writer = csv.DictWriter(file, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)


def _save_mask(path, bitmap):
    Image.fromarray(np.asarray(bitmap, np.uint8) * 255).save(path)


def ellipse_case(bitmap):
    """Classify exact cell moments before considering ImageJ's floating-point fit."""
    ys, xs = np.nonzero(bitmap)
    n = len(xs)
    x, y = int(xs.sum()), int(ys.sum())
    xy = int(xs @ ys)
    covariance = n * xy - x * y
    variance_difference = n * (int(xs @ xs) - int(ys @ ys)) - (x * x - y * y)
    if variance_difference == 0:
        return "equal_variance" if covariance else "isotropic"
    if covariance == 0 and variance_difference > 0 and xy / n - (x / n) * (y / n) > 0:
        return "horizontal_roundoff"
    return "regular"


def export_shared_masks(directory, width, height, roi, grains):
    """Share one raster while classifying edge inclusion independently of analyze()."""
    identifiers = [grain.id for grain in grains]
    if (len(set(identifiers)) != len(identifiers)
            or any(not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]*", key) for key in identifiers)):
        raise ValueError("Each grain needs a unique file-safe ID.")
    directory.mkdir(parents=True, exist_ok=True)
    rx, ry, valid = _mask(roi, width, height)
    if valid.size == 0 or not valid.any():
        raise ValueError("The shared analysis region has no valid pixels.")
    rh, rw = valid.shape
    pad = np.pad(valid, 1, constant_values=False)
    border = valid & (
        ~pad[:-2, 1:-1] | ~pad[2:, 1:-1] | ~pad[1:-1, :-2] | ~pad[1:-1, 2:]
    )
    union = np.zeros_like(valid)
    rows = []
    statuses = {}

    def save(key, bitmap, x, y, fit):
        path = directory / f"{key}.png"
        _save_mask(path, bitmap)
        rows.append({
            "grain_id": key, "mask_path": path.name, "x_offset_px": x, "y_offset_px": y,
            "fit_ellipse": "true" if fit else "false",
            "ellipse_case": ellipse_case(bitmap) if fit else "",
        })

    for grain in grains:
        if not grain.confirmed:
            statuses[grain.id] = "pending"
            continue
        x, y, bitmap = _mask(grain.polygon, width, height)
        h, w = bitmap.shape
        pixels = int(np.count_nonzero(bitmap))
        if not bitmap.size:
            gx, gy = zip(*grain.polygon.points)
            overlaps_image = min(gx) < width and max(gx) > 0 and min(gy) < height and max(gy) > 0
            statuses[grain.id] = "empty" if overlaps_image else "outside"
            continue
        if not pixels:
            statuses[grain.id] = "empty"
            continue
        left, right = max(x, rx), min(x + w, rx + rw)
        top, bottom = max(y, ry), min(y + h, ry + rh)
        if left >= right or top >= bottom:
            statuses[grain.id] = "outside"
            continue
        local = np.s_[top - ry:bottom - ry, left - rx:right - rx]
        portion = bitmap[top - y:bottom - y, left - x:right - x] & valid[local]
        visible = int(portion.sum())
        if visible == 0:
            statuses[grain.id] = "outside"
            continue
        union[local] |= portion
        edge = visible != pixels or np.any(portion & border[local])
        statuses[grain.id] = "edge" if edge else "complete"
        save(grain.id, portion, left, top, not edge)
    save("__roi__", valid, rx, ry, False)
    if union.any():
        save("__union__", union, rx, ry, False)
    manifest = directory / "mask-manifest.csv"
    _csv(manifest, rows)
    return manifest, statuses, (rx, ry, rx + rw, ry + rh)


def axial_difference(a, b):
    return abs((a - b + 90) % 180 - 90)


def pair_measurements(analysis, imagej, statuses, scale, cases=None):
    """Join by immutable grain ID, converting ImageJ y-up angles and units."""
    results = {str(row["grain_id"]): row for row in imagej}
    if len(results) != len(imagej):
        raise ValueError("ImageJ measurement IDs are not unique.")
    if "__roi__" not in results:
        raise ValueError("Missing ImageJ ROI measurement.")
    if results.keys() - (statuses.keys() | {"__roi__", "__union__"}):
        raise ValueError("Unexpected ID in ImageJ measurements.")
    rows = []
    summary = analysis.summary

    def number(row, key):
        value = row.get(key)
        return None if value is None or value == "" else float(value)

    def delta(a, b):
        return None if a is None or b is None else a - b

    for measurement in analysis.measurements:
        key = measurement.grain_id
        expected = statuses[key]
        if measurement.status != expected:
            raise ValueError(f"{key}: independence check found an edge/inclusion mismatch.")
        row = results.get(key, {})
        if bool(row) != (expected in {"complete", "edge"}):
            raise ValueError(f"{key}: missing or unexpected ImageJ measurement.")
        area = number(row, "area_px2")
        cx, cy = number(row, "centroid_x_px"), number(row, "centroid_y_px")
        major, minor = number(row, "major_px"), number(row, "minor_px")
        raw_angle = number(row, "angle_imagej_deg")
        if expected == "complete" and (major is None or minor is None):
            raise ValueError(f"{key}: missing ImageJ ellipse axes.")
        if expected == "edge" and any(value is not None for value in (major, minor, raw_angle)):
            raise ValueError(f"{key}: ImageJ ellipse should be suppressed for an edge particle.")
        imagej_angle = (180 - raw_angle) % 180 if raw_angle is not None else None
        pc_area_px = measurement.area / scale ** 2 if measurement.area is not None else None
        pc_major_px = measurement.major / scale if measurement.major is not None else None
        pc_minor_px = measurement.minor / scale if measurement.minor is not None else None
        rows.append({
            "grain_id": key, "status": expected,
            "ellipse_case": (cases or {}).get(key, ""),
            "pc_area_mm2": measurement.area, "imagej_area_mm2": area * scale ** 2 if area is not None else None,
            "area_delta_px2": delta(pc_area_px, area),
            "pc_centroid_x_px": measurement.centroid_x_px, "imagej_centroid_x_px": cx,
            "centroid_x_delta_px": delta(measurement.centroid_x_px, cx),
            "pc_centroid_y_px": measurement.centroid_y_px, "imagej_centroid_y_px": cy,
            "centroid_y_delta_px": delta(measurement.centroid_y_px, cy),
            "pc_major_mm": measurement.major, "imagej_major_mm": major * scale if major is not None else None,
            "major_delta_px": delta(pc_major_px, major),
            "pc_minor_mm": measurement.minor, "imagej_minor_mm": minor * scale if minor is not None else None,
            "minor_delta_px": delta(pc_minor_px, minor),
            "pc_angle_clockwise_deg": measurement.angle_deg,
            "imagej_angle_counterclockwise_deg": raw_angle,
            "imagej_angle_clockwise_deg": imagej_angle if measurement.angle_deg is not None else None,
            "axial_angle_difference_deg": (
                axial_difference(measurement.angle_deg, imagej_angle)
                if measurement.angle_deg is not None and imagej_angle is not None else None
            ),
        })
    roi_pixels = float(results["__roi__"]["area_px2"])
    union_pixels = float(results["__union__"]["area_px2"]) if "__union__" in results else 0.0
    if roi_pixels <= 0:
        raise ValueError("ImageJ returned a zero-area region.")
    if abs(summary.roi_area / scale ** 2 - roi_pixels) > 1e-6:
        raise ValueError("Independent ImageJ ROI area disagrees at the pixel level.")
    if abs(summary.target_area / scale ** 2 - union_pixels) > 1e-6:
        raise ValueError("Independent ImageJ union area disagrees at the pixel level.")
    metrics = {
        "roi_area_px2": roi_pixels, "target_union_px2": union_pixels,
        "roi_area_mm2": roi_pixels * scale ** 2, "target_area_mm2": union_pixels * scale ** 2,
        "area_fraction": union_pixels / roi_pixels,
        "complete_count": sum(row["status"] == "complete" for row in rows),
        "edge_count": sum(row["status"] == "edge" for row in rows),
    }
    return rows, metrics


def _extremes(rows, name):
    observed = [(abs(row[name]), row["grain_id"]) for row in rows if row[name] is not None]
    if observed:
        maximum, key = max(observed)
        values = [value for value, _ in observed]
        return {
            "pairs": len(observed), "max_abs": maximum, "grain_id": key,
            "median_abs": float(np.median(values)), "p95_abs": float(np.quantile(values, 0.95)),
        }
    return {"pairs": 0, "max_abs": None, "grain_id": None, "median_abs": None, "p95_abs": None}


def _largest(lengths):
    values = sorted((value for value in lengths if value is not None), reverse=True)[:4]
    return {
        "top_four_mm": values, "mean_mm": float(np.mean(values)) if values else None,
        "sample_sd_mm": float(np.std(values, ddof=1)) if len(values) > 1 else None,
    }


def run(photo_path, shapes_path, java, ij_jar, output, raw_candidates=False):
    from scripts.imagej_measure import measure_masks

    output.mkdir(parents=True, exist_ok=True)
    photo = open_image(photo_path)
    photo_hash = photo_sha256(photo.path)
    if photo_hash != PANORAMA_SHA256 or photo.image.size != (5690, 10086):
        raise ValueError("The supplied image differs from the byte-exact embedded PL29 panorama.")
    record = json.loads(shapes_path.read_text(encoding="utf-8-sig"))
    if (record["width"], record["height"]) != photo.image.size:
        raise ValueError("Shape coordinate grid and photo differ.")
    roi = _polygon(record["roi"])
    grains = [Grain(g["id"], _polygon(g["polygon"]), g["confirmed"]) for g in record["grains"]]
    calibration = Calibration.from_segment(*SCALE_LINES["lower"], 1.0, "mm")
    analysis = analyze(photo.width, photo.height, grains, roi, calibration)
    reviewed = "review" in record
    note = (
        "在原图上复核部分轮廓。项目沿用图版回配准的分析区、原图比例尺和触边规则。"
        if reviewed else "图版轮廓为回配准的测量输入，来源作者逐颗原始矢量未提供。"
    )
    project = Project(
        photo.path, photo_hash, photo.image.size, photo.source_size, photo.orientation,
        specimen="PL29", target="原图复核的候选颗粒轮廓" if reviewed else "图 9 恢复的橄榄石轮廓",
        notes=note, roi=roi, grains=grains, calibration=calibration, calibration_line=SCALE_LINES["lower"],
    )
    save_project(output / "PL29-full.pcproj", project)
    export_analysis(output / "PetroContour-analysis.zip", project, photo.image, analysis)
    manifest, statuses, bounds = export_shared_masks(output / "shared_masks", photo.width, photo.height, roi, grains)
    observations = measure_masks(manifest.resolve(), java.resolve(), ij_jar.resolve())
    _csv(output / "ImageJ-measurements.csv", observations)
    scale = calibration.x_per_pixel
    with manifest.open(encoding="utf-8-sig", newline="") as file:
        cases = {row["grain_id"]: row["ellipse_case"] for row in csv.DictReader(file)}
    joined, ij_summary = pair_measurements(analysis, observations, statuses, scale, cases)
    _csv(output / "paired-measurements.csv", joined)
    extremes = {
        name: _extremes(joined, name) for name in
        ("area_delta_px2", "centroid_x_delta_px", "centroid_y_delta_px",
         "major_delta_px", "minor_delta_px", "axial_angle_difference_deg")
    }
    if any((extremes[field]["max_abs"] or 0.0) > 1e-8 for field in
           ("area_delta_px2", "centroid_x_delta_px", "centroid_y_delta_px")):
        raise ValueError("Shared-mask area or centroid disagreement exceeds numerical precision.")
    categories = Counter(row["ellipse_case"] for row in joined if row["ellipse_case"])
    regular = [row for row in joined if row["ellipse_case"] == "regular"]
    regular_axes = {name: _extremes(regular, name) for name in ("major_delta_px", "minor_delta_px")}
    if any((record["max_abs"] or 0.0) > 1e-8 for record in regular_axes.values()):
        raise ValueError("Regular ImageJ ellipse axes diverge from the centered-moment result.")
    crop = photo.image.crop(bounds)
    crop.save(output / "PL29-ROI-original-pixels.png")
    report = {
        "study_version": __version__, "source": photo.path.name, "source_sha256": photo_hash,
        "source_dimensions": photo.image.size, "attached_panorama_is_stitched": True,
        "calibration": {"known_distance_mm": 1.0, "lines": SCALE_LINES, "mm_per_px": scale},
        "original_crop_bounds": bounds,
        "roi_polygon_sha256": hashlib.sha256(
            json.dumps(record["roi"], sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest(),
        "mask_interchange": "identical binary PNG; pixel centers and four-neighbor ROI rule",
        "shape_source": {key: value for key, value in record.items() if key not in {"roi", "grains"}},
        "petrocontour": asdict(analysis.summary), "imagej": ij_summary,
        "pairwise": extremes, "paper_reference": PAPER_RED_REFERENCE,
        "ellipse_case_counts": categories, "regular_ellipse_axes": regular_axes,
        "petrocontour_largest": _largest(m.major for m in analysis.measurements if m.status == "complete"),
        "imagej_largest": _largest(row["imagej_major_mm"] for row in joined if row["status"] == "complete"),
        "versions": {"petrocontour": __version__, "imagej": observations[0]["imagej_version"],
                     "ij_jar_sha256": photo_sha256(ij_jar)},
    }
    if raw_candidates:
        candidates = suggest_grains(photo.image, roi, threshold=135, polarity="bright", min_area=80, limit=50)
        raw_grains = [Grain(f"RAW-{i:04d}", candidate, False) for i, candidate in enumerate(candidates, 1)]
        raw = analyze(photo.width, photo.height, raw_grains, roi, calibration)
        raw_project = replace(
            project, target="原图灰度候选（待复核）", grains=raw_grains,
            notes="按灰度阈值生成候选，不代表矿物鉴定。逐颗复核前不纳入测量统计。",
        )
        save_project(output / "PL29-raw-candidates.pcproj", raw_project)
        report["raw_photo_threshold_review"] = {
            "threshold": 135, "min_area_px2": 80, "cap": 50, "candidates_require_review": len(raw_grains),
            "confirmed_count": raw.summary.complete_count,
        }
    (output / "pl29-validation.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("photo", type=Path)
    parser.add_argument("shapes", type=Path)
    parser.add_argument("--java", required=True, type=Path)
    parser.add_argument("--ij-jar", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--raw-candidates", action="store_true")
    args = parser.parse_args()
    print(json.dumps(run(args.photo, args.shapes, args.java, args.ij_jar, args.output, args.raw_candidates),
                     ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
