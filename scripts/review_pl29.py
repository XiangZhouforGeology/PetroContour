"""Apply reviewed PL29 contour edits and compare the two measurement runs."""

import argparse
import csv
import json
from pathlib import Path

import numpy as np

from petrocontour.core import Polygon, _component_spans, _mask


def _read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def _write(path, record):
    path.write_text(json.dumps(record, indent=2, ensure_ascii=False, allow_nan=False) + "\n", encoding="utf-8")


def _footprint(grain, width, height):
    record = grain["polygon"]
    return _mask(Polygon(record["points"], record.get("holes", ())), width, height)


def _window(full, x, y, bitmap):
    height, width = bitmap.shape
    return full[y:y + height, x:x + width]


def _require_review(record):
    if not isinstance(record.get("evidence"), str) or not record["evidence"].strip():
        raise ValueError("Every edit must retain its original-image evidence.")
    bounds = record.get("review_bounds")
    if (not isinstance(bounds, list) or len(bounds) != 4 or
            any(type(value) not in (int, float) or not np.isfinite(value) for value in bounds) or
            bounds[0] >= bounds[2] or bounds[1] >= bounds[3]):
        raise ValueError("Every edit needs a finite original-image review window.")


def _reviewed_shape(grain, width, height):
    if grain.get("confirmed") is not True:
        raise ValueError("An applied contour must have a recorded review decision.")
    if not isinstance(grain.get("id"), str) or not grain["id"]:
        raise ValueError("A reviewed contour needs a nonempty ID.")
    x, y, bitmap = _footprint(grain, width, height)
    if bitmap.size == 0 or len(_component_spans(bitmap)) != 1:
        raise ValueError(f"{grain['id']}: reviewed contours need one connected photo footprint.")
    return x, y, bitmap


def apply_review(baseline, split_review, small_reviews):
    """Apply per-object changes while keeping region, calibration and inclusion fixed."""
    width, height = baseline["width"], baseline["height"]
    original = {record["id"]: record for record in baseline["grains"]}
    if len(original) != len(baseline["grains"]):
        raise ValueError("Duplicate baseline contour IDs.")
    valid = np.zeros((height, width), dtype=bool)
    rx, ry, region = _footprint({"polygon": baseline["roi"]}, width, height)
    _window(valid, rx, ry, region)[:] = region
    baseline_union = np.zeros_like(valid)
    for grain in original.values():
        if grain.get("confirmed"):
            x, y, bitmap = _footprint(grain, width, height)
            _window(baseline_union, x, y, bitmap)[:] |= bitmap

    claimed = set(original)
    split_map = {}
    audit = []
    for split in split_review.get("splits", ()):
        parent_id = split["original_id"]
        if parent_id in split_map or parent_id not in original or not original[parent_id].get("confirmed"):
            raise ValueError(f"{parent_id}: split parent is missing, repeated or unconfirmed.")
        _require_review(split)
        children = split["replacements"]
        if len(children) < 2:
            raise ValueError(f"{parent_id}: a split needs at least two reviewed children.")
        px, py, parent = _footprint(original[parent_id], width, height)
        assigned = np.zeros_like(parent)
        for child in children:
            x, y, bitmap = _reviewed_shape(child, width, height)
            if child["id"] in claimed:
                raise ValueError(f"{child['id']}: review reuses a contour ID.")
            claimed.add(child["id"])
            u, v = x - px, y - py
            if u < 0 or v < 0 or u + bitmap.shape[1] > parent.shape[1] or v + bitmap.shape[0] > parent.shape[0]:
                raise ValueError(f"{child['id']}: split extends outside the original footprint.")
            cover = _window(parent, u, v, bitmap)
            used = _window(assigned, u, v, bitmap)
            if np.any(bitmap & ~cover) or np.any(bitmap & used):
                raise ValueError(f"{child['id']}: split adds pixels or overlaps another child.")
            used[:] |= bitmap
        split_map[parent_id] = children
        within_roi = _window(valid, px, py, parent)
        old_pixel_count, new_pixel_count = int((parent & within_roi).sum()), int((assigned & within_roi).sum())
        audit.append({
            "change": "split", "source_id": parent_id, "result_ids": [r["id"] for r in children],
            "original_pixels_in_roi": old_pixel_count, "result_pixels_in_roi": new_pixel_count,
            "pixel_delta_in_roi": new_pixel_count - old_pixel_count,
            "review_bounds": split["review_bounds"], "evidence": split["evidence"],
            "confidence": split.get("confidence", ""),
        })

    added = []
    fresh = np.zeros_like(valid)
    for patch in small_reviews:
        additions = patch.get("additions", ())
        if patch.get("accepted_count") is not None and patch["accepted_count"] != len(additions):
            raise ValueError("Small-particle audit count differs from the number of applied contours.")
        for grain in additions:
            _require_review(grain)
            x, y, bitmap = _reviewed_shape(grain, width, height)
            key = grain["id"]
            if key in claimed:
                raise ValueError(f"{key}: review reuses a contour ID.")
            claimed.add(key)
            if np.any(bitmap & ~_window(valid, x, y, bitmap)):
                raise ValueError(f"{key}: proposed missing particle crosses the frozen ROI.")
            local_new = _window(fresh, x, y, bitmap)
            if np.any(bitmap & (_window(baseline_union, x, y, bitmap) | local_new)):
                raise ValueError(f"{key}: proposed missing particle duplicates existing coverage.")
            local_new[:] |= bitmap
            added.append(grain)
            pixels = int(bitmap.sum())
            audit.append({
                "change": "addition", "source_id": "", "result_ids": [key],
                "original_pixels_in_roi": 0, "result_pixels_in_roi": pixels, "pixel_delta_in_roi": pixels,
                "review_bounds": grain["review_bounds"], "evidence": grain["evidence"],
                "confidence": grain.get("confidence", ""),
            })

    grains = [child for key, grain in original.items() for child in split_map.get(key, (grain,))]
    grains.extend(added)
    review = {
        "scope": "original-image contour review; frozen PL29 calibration, ROI and measurement rules",
        "large_review": {k: v for k, v in split_review.items() if k != "splits"},
        "small_review": [{k: v for k, v in patch.items() if k != "additions"} for patch in small_reviews],
        "split_count": len(split_map), "split_net_grains": sum(len(children) - 1 for children in split_map.values()),
        "added_count": len(added), "edits": audit,
    }
    return {**baseline, "grains": grains, "review": review}


def compare_runs(before, after):
    """Quantify absolute gap changes without requiring movement toward the paper."""
    for field in ("source_sha256", "source_dimensions", "calibration", "original_crop_bounds",
                  "roi_polygon_sha256", "mask_interchange", "paper_reference"):
        if before[field] != after[field]:
            raise ValueError(f"PL29 comparison input changed: {field}.")
    if before["imagej"]["roi_area_px2"] != after["imagej"]["roi_area_px2"]:
        raise ValueError("PL29 ROI area changed between runs.")
    paper = after["paper_reference"]
    prior, revised = before["petrocontour"], after["petrocontour"]
    values = (
        ("complete_count", "grains", prior["complete_count"], revised["complete_count"], paper["grain_count"]),
        ("including_edge_count", "grains", prior["complete_count"] + prior["edge_count"],
         revised["complete_count"] + revised["edge_count"], paper["grain_count"]),
        ("roi_area", "mm2", prior["roi_area"], revised["roi_area"], paper["roi_area_mm2"]),
        ("area_fraction", "percentage_points", prior["area_fraction"] * 100,
         revised["area_fraction"] * 100, paper["area_fraction"] * 100),
        ("four_largest_mean", "mm", before["petrocontour_largest"]["mean_mm"],
         after["petrocontour_largest"]["mean_mm"], paper["four_largest_mean_mm"]),
    )
    rows = []
    for name, unit, old, new, ref in values:
        old_gap, new_gap = abs(old - ref), abs(new - ref)
        reduction = old_gap - new_gap
        rows.append({
            "metric": name, "unit": unit, "before": old, "after": new, "paper": ref,
            "signed_delta": new - old, "before_absolute_gap": old_gap, "after_absolute_gap": new_gap,
            "gap_reduction": reduction, "gap_reduction_pct": 100 * reduction / old_gap if old_gap else None,
        })
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    apply = commands.add_parser("apply")
    apply.add_argument("baseline", type=Path)
    apply.add_argument("split_review", type=Path)
    apply.add_argument("small_reviews", type=Path, nargs="+")
    apply.add_argument("--output", type=Path, required=True)
    compare = commands.add_parser("compare")
    compare.add_argument("before", type=Path)
    compare.add_argument("after", type=Path)
    compare.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.command == "apply":
        revised = apply_review(_read(args.baseline), _read(args.split_review), [_read(path) for path in args.small_reviews])
        _write(args.output, revised)
    else:
        rows = compare_runs(_read(args.before), _read(args.after))
        with args.output.open("w", newline="", encoding="utf-8-sig") as file:
            writer = csv.DictWriter(file, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)


if __name__ == "__main__":
    main()
