"""Reproduce the PetroContour measurement and export checks on a photo corpus.

Run from the repository root with
python -m scripts.validate_photos PHOTO_ARCHIVE.zip --report REPORT.json
"""

from __future__ import annotations

import argparse
from collections import Counter
import csv
from datetime import datetime, timezone
import hashlib
from io import StringIO
import json
import math
from pathlib import Path, PurePosixPath
import tempfile
from zipfile import BadZipFile, ZipFile

from petrocontour import __version__
from petrocontour.core import (
    Calibration,
    Grain,
    Polygon,
    analyze,
    draw_overlay,
    open_image,
    write_measurements,
    write_summary,
)


def _check(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def _hash(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _rectangle(left: float, top: float, right: float, bottom: float) -> Polygon:
    return Polygon([(left, top), (right, top), (right, bottom), (left, bottom)])


def _fixture(x: int, y: int, variant: int) -> tuple[Polygon, list[Grain], Calibration | None]:
    outer = _rectangle(x - 4, y - 4, x + 28, y + 23)
    excluded = _rectangle(x + 25, y + 18, x + 27, y + 20)
    roi = Polygon(outer.points, [excluded.points])
    outer_grain = _rectangle(x + 15, y, x + 21, y + 6)
    inner_grain = _rectangle(x + 17, y + 2, x + 19, y + 4)
    grains = [
        Grain("G1", _rectangle(x, y, x + 10, y + 8)),
        Grain("G2", _rectangle(x + 6, y + 3, x + 12, y + 10)),
        Grain("G3", _rectangle(x - 6, y + 9, x - 1, y + 14)),
        Grain("G4", Polygon(outer_grain.points, [inner_grain.points])),
        Grain("G5", _rectangle(x + 22, y, x + 26, y + 5), confirmed=False),
        Grain("G6", _rectangle(x + 29, y, x + 30, y + 4)),
        Grain("G7", _rectangle(x + 23.01, y + 6.01, x + 23.02, y + 6.02)),
    ]
    calibration = None
    if variant == 1:
        calibration = Calibration.from_segment((x, y), (x + 10, y), 2, "mm")
    elif variant == 2:
        calibration = Calibration(0.2, 0.4, "µm")
    return roi, grains, calibration


def _validate_photo(
    archive: ZipFile, row: dict[str, str], scratch: Path, variant: int, check_list: list[str],
) -> dict[str, object]:
    suffix = PurePosixPath(row["file_in_zip"]).suffix.lower()
    source = scratch / f"原图{suffix}"
    try:
        original_hash = hashlib.sha256()
        with archive.open(row["file_in_zip"]) as member, source.open("wb") as original:
            for block in iter(lambda: member.read(1024 * 1024), b""):
                original_hash.update(block)
                original.write(block)
        digest = original_hash.hexdigest()
        _check(digest == row["sha256"], "Photo SHA-256 does not match the source manifest.")
        check_list.append("source_sha256")

        photo = open_image(source)
        expected_size = (int(row["width_px"]), int(row["height_px"]))
        _check(photo.source_size == expected_size, "Decoded source dimensions differ from the manifest.")
        _check(photo.image.mode == "RGB", "The displayed image is not RGB.")
        expected_display = expected_size[::-1] if photo.orientation >= 5 else expected_size
        _check(photo.image.size == expected_display, "Unexpected oriented display dimensions.")
        check_list.append("decode_dimensions_and_orientation")

        x, y = photo.width // 3, photo.height // 3
        roi, grains, calibration = _fixture(x, y, variant)
        _check(x >= 6 and y >= 4 and x + 30 < photo.width and y + 23 < photo.height,
               "Image is too small for the fixed geometry fixture.")
        analysis = analyze(photo.width, photo.height, grains, roi, calibration)
        scale_x = calibration.x_per_pixel if calibration else 1
        scale_y = calibration.y_per_pixel if calibration else 1
        pixel_area = scale_x * scale_y
        summary = analysis.summary
        item = analysis.measurements[0]
        expected_statuses = ["complete", "complete", "edge", "complete", "pending", "outside", "empty"]
        _check([m.status for m in analysis.measurements] == expected_statuses,
               "Grain classifications do not match the synthetic fixture.")
        check_list.append("complete_edge_pending_outside_empty")

        _check(math.isclose(summary.roi_area, 860 * pixel_area), "Incorrect valid area with an ROI hole.")
        _check(math.isclose(summary.target_area, 149 * pixel_area), "Incorrect grain union area.")
        _check(math.isclose(summary.area_fraction, 149 / 860), "Incorrect area fraction.")
        _check(math.isclose(analysis.measurements[2].area, 15 * pixel_area), "Incorrect clipped area.")
        _check(math.isclose(analysis.measurements[3].area, 32 * pixel_area), "Incorrect area with a grain hole.")
        check_list.append("roi_grain_holes_overlap_and_clipping")

        _check(math.isclose(item.area, 80 * pixel_area), "Incorrect primary grain area.")
        _check(math.isclose(item.centroid_x, (x + 5) * scale_x), "Incorrect calibrated X centroid.")
        _check(math.isclose(item.centroid_y, (y + 4) * scale_y), "Incorrect calibrated Y centroid.")
        _check(math.isclose(item.aspect_ratio, 1.6 if variant == 2 else 1.25), "Incorrect fitted axis ratio.")
        _check(math.isclose(item.angle_deg, 90 if variant == 2 else 0, abs_tol=1e-8),
               "Incorrect axial angle in oriented image coordinates.")
        _check(math.isclose(math.pi * item.major * item.minor / 4, item.area), "Incorrect ellipse area.")
        check_list.append("centroid_axes_angle_and_pixel_spacing")

        original_pixel = photo.image.getpixel((x, y))
        annotated = draw_overlay(photo.image, grains, roi, analysis)
        _check(annotated.size == photo.image.size, "The overlay dimensions changed.")
        _check(annotated.getpixel((x, y)) == (107, 240, 207), "Grain line is misplaced.")
        _check(annotated.getpixel((x - 4, y - 4)) == (184, 219, 255), "ROI line is misplaced.")
        _check(photo.image.getpixel((x, y)) == original_pixel, "Overlay modified the input pixels.")
        check_list.append("overlay_source_coordinates")

        measurements = scratch / "grains.csv"
        summary_csv = scratch / "summary.csv"
        write_measurements(measurements, analysis)
        write_summary(summary_csv, analysis)
        with measurements.open(encoding="utf-8-sig", newline="") as stream:
            measurement_rows = list(csv.DictReader(stream))
        with summary_csv.open(encoding="utf-8-sig", newline="") as stream:
            summary_row = next(csv.DictReader(stream))
        _check(len(measurement_rows) == 7, "Unexpected number of exported grain rows.")
        _check([r["status"] for r in measurement_rows] == expected_statuses, "Export lost classifications.")
        _check(measurement_rows[0]["unit"] == summary.unit, "Grain CSV lost its calibration unit.")
        _check(measurement_rows[4]["area"] == "", "Pending grain was exported as a measurement.")
        _check(math.isclose(float(summary_row["area_fraction"]), 149 / 860), "Summary CSV lost area fraction.")
        _check(_hash(source) == digest, "The original file was changed during analysis.")
        check_list.append("measurement_and_summary_csv_original_preserved")

        return {
            "pixel_spacing_case": ("uncalibrated_px", "isotropic_scale_from_segment", "anisotropic_spacing")[variant],
            "source_dimensions_px": list(photo.source_size),
            "oriented_dimensions_px": list(photo.image.size),
            "exif_orientation": photo.orientation,
            "area_fraction": summary.area_fraction,
        }
    finally:
        source.unlink(missing_ok=True)


def _run(archive_path: Path, report_path: Path, minimum_photos: int) -> dict[str, object]:
    manifest_name = "样例清单.csv"
    with ZipFile(archive_path) as archive:
        rows = list(csv.DictReader(StringIO(archive.read(manifest_name).decode("utf-8-sig"))))
        photo_files = [
            name for name in archive.namelist() if name.startswith("images/") and
            PurePosixPath(name).suffix.lower() in {".jpg", ".jpeg", ".png", ".tif", ".tiff"}
        ]
        _check(len(rows) >= minimum_photos, f"Expected at least {minimum_photos} photo rows.")
        _check({row["file_in_zip"] for row in rows} == set(photo_files) and
               len(set(photo_files)) == len(photo_files) == len(rows),
               "Photo files and manifest rows do not match one-to-one.")
        _check(len({row["sha256"] for row in rows}) == len(rows), "The corpus has duplicate source hashes.")
        _check(len({row["image_id"] for row in rows}) == len(rows), "The corpus has duplicate image IDs.")
        groups = {row["view_group"]: row["source_slide_id"] for row in rows}
        _check(all(groups[row["view_group"]] == row["source_slide_id"] for row in rows),
               "A view group contains multiple slide IDs.")
        _check(len(groups) == len(set(groups.values())) > 1,
               "Each slide must use one group, and the corpus must contain multiple slides.")

        cases = []
        with tempfile.TemporaryDirectory(prefix="petrocontour-real-photos-", dir=Path.cwd()) as temporary:
            scratch = Path(temporary)
            for index, row in enumerate(rows):
                checks: list[str] = []
                case = {
                    "image_id": row["image_id"], "source_member": row["source_member"],
                    "source_slide_id": row["source_slide_id"], "view_group": row["view_group"],
                    "polarization": row["polarization"], "sha256": row["sha256"],
                    "checks_passed": checks,
                }
                try:
                    case.update(_validate_photo(archive, row, scratch, index % 3, checks))
                    case["status"] = "pass"
                except (OSError, AssertionError, ValueError, KeyError, BadZipFile) as error:
                    case["status"] = "fail"
                    case["error"] = str(error)
                cases.append(case)

    failures = sum(case["status"] == "fail" for case in cases)
    report = {
        "petrocontour_version": __version__,
        "run_at_utc": datetime.now(timezone.utc).isoformat(),
        "status": "pass" if not failures else "fail",
        "scope": "Authentic photo import and deterministic software workflow validation",
        "limitations": [
            "Image files are published original captures with different polarizations grouped by slide.",
            "ROIs, masks, and calibrations used for calculations are synthetic fixtures over the photographs.",
            "No mineral identification, physical image scale, expert boundary accuracy, or field representativeness is asserted.",
        ],
        "provenance": {
            "archive": archive_path.name,
            "archive_sha256": _hash(archive_path),
            "manifest": manifest_name,
            "datasets": sorted({row["source_doi"] for row in rows}),
            "licenses": sorted({row["license"] for row in rows}),
        },
        "coverage": {
            "minimum_required_photos": minimum_photos,
            "source_photos": len(cases),
            "grouped_slides": len(groups),
            "teaching_rock_slots": len({row["teaching_rock_slot"] for row in rows}),
            "by_polarization": dict(Counter(row["polarization"] for row in rows)),
            "by_size_px": dict(Counter(f'{row["width_px"]}x{row["height_px"]}' for row in rows)),
            "passing_by_pixel_spacing_case": dict(Counter(
                case["pixel_spacing_case"] for case in cases if case["status"] == "pass"
            )),
            "passed": len(cases) - failures,
            "failed": failures,
        },
        "cases": cases,
    }
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path, help="Authentic photo ZIP containing 样例清单.csv")
    parser.add_argument("--report", type=Path, required=True, help="JSON report file")
    parser.add_argument("--minimum-photos", type=int, default=300)
    args = parser.parse_args()
    report = _run(args.archive, args.report, args.minimum_photos)
    print(json.dumps(report["coverage"], ensure_ascii=False))
    return int(report["status"] != "pass")


if __name__ == "__main__":
    raise SystemExit(main())
