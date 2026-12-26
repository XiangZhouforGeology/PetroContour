"""End-to-end regression over authentic photo pixels. No mineral labels are assumed."""

import argparse
from concurrent.futures import ProcessPoolExecutor
import csv
from dataclasses import replace
import hashlib
from io import BytesIO, StringIO
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from PIL import Image, ImageOps

from petrocontour import __version__
from petrocontour.analysis_session import compute_results
from petrocontour.core import Calibration, ReviewCache, analyze
from petrocontour.project import Project, ResultOptions, save_project
from petrocontour.project_output import open_photo_project
from petrocontour.segmentation import apply_segmentation, segment_photo


def check(task):
    source, row = task
    case = {"image": row["image_id"], "slide": row["source_slide_id"], "sha256": row["sha256"]}
    try:
        with ZipFile(source) as archive:
            data = archive.read(row["file_in_zip"])
        if hashlib.sha256(data).hexdigest() != row["sha256"]:
            raise ValueError("Photo SHA-256 mismatch")
        with Image.open(BytesIO(data)) as original:
            dimensions, orientation = original.size, original.getexif().get(274, 1)
            image = ImageOps.exif_transpose(original).convert("RGB")
        project = Project(Path(row["file_in_zip"]), row["sha256"], image.size, dimensions, orientation,
                          calibration=Calibration(1, 1, "µm"))
        contours, settings = segment_photo(image, None)
        updated = apply_segmentation(project, contours, settings)
        cache = ReviewCache()
        cache.seed(contours)
        result = compute_results(updated, image.size, cache=cache)
        if result.analysis != analyze(*image.size, updated.grains, calibration=project.calibration, include_pending=True):
            raise AssertionError("Accelerated measurements differ from independent pixel replay")
        count = result.analysis.summary.complete_count
        case.update(complete=count, all=len(updated.grains), threshold=updated.segmentation["threshold"])
        if (not count or sum(r["observed_count"] for r in result.rows) != count
                or not math.isclose(sum(result.metadata["shape_report"]["observed"]), 1)):
            raise AssertionError(result.note or "Unexpected CSD or frequency total")
        accepted = [replace(g, confirmed=True) for g, m in zip(updated.grains, result.analysis.measurements)
                    if m.status == "complete"][:5]
        # Replace only those records, keeping all other contours in the project.
        reviewed = {g.id: g for g in accepted}
        updated.grains = [reviewed.get(g.id, g) for g in updated.grains]
        updated.options = ResultOptions(confirmed_only=True)
        with TemporaryDirectory(prefix="petrocontour-") as scratch:
            raw = Path(scratch) / "薄片.jpg"
            raw.write_bytes(data)
            initial = replace(project, image_path=raw)
            _, sidecar, _ = open_photo_project(initial)
            if not sidecar.is_file() or sidecar.parent != raw.parent.resolve():
                raise AssertionError("The project was not created next to the image")
            updated = replace(updated, image_path=raw)
            save_project(sidecar, updated)
            restored, path, _ = open_photo_project(initial)
            if path != sidecar or restored != updated:
                raise AssertionError("Reopening the photo lost review data")
            revised = compute_results(restored, image.size)
        if len(revised.grains) != len(accepted) or sum(r["observed_count"] for r in revised.rows) != len(accepted):
            raise AssertionError("Review did not update the population")
        case["status"] = "pass"
    except Exception as error:
        case.update(status="fail", reason=str(error) or type(error).__name__)
    return case


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--report", required=True, type=Path)
    parser.add_argument("--jobs", type=int, default=2)
    options = parser.parse_args()
    with ZipFile(options.archive) as archive:
        rows = list(csv.DictReader(StringIO(archive.read("样例清单.csv").decode("utf-8-sig"))))
    if len(set(row["sha256"] for row in rows)) != len(rows):
        parser.error("Duplicate source data")
    cases = []
    with ProcessPoolExecutor(max_workers=options.jobs) as pool:
        for item in pool.map(check, ((options.archive, row) for row in rows)):
            cases.append(item)
            if item["status"] != "pass":
                print(item, flush=True)
            if len(cases) % 25 == 0:
                print(f"{len(cases)} / {len(rows)}", flush=True)
    failures = sum(c["status"] != "pass" for c in cases)
    report = {"version": __version__, "photos": len(rows), "slides": len(set(c["slide"] for c in cases)),
              "passed": len(rows) - failures, "failed": failures,
              "scope": "Full-frame Otsu, cached versus full pixel replay, CSD counts, aspect frequencies, sibling project creation, "
                       "reopening the original photograph and confirmed-only recomputation. "
                       "Synthetic 1 um/px scale. No expert segmentation or mineral identification accuracy claim.",
              "cases": cases}
    options.report.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return int(bool(failures))


if __name__ == "__main__":
    raise SystemExit(main())
