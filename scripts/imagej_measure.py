"""Run ImageJ 1.x Analyze > Measure statistics on exact binary instance masks.

Manifest columns: grain_id, mask_path, x_offset_px, y_offset_px, fit_ellipse.
Paths are relative to the CSV. Each one-band mask's nonzero pixels define the
measured region, after any common ROI intersection. Set the optional fit_ellipse
column to false for ROI, grain union, or boundary-clipped area and centroid
measurements. Use JDK 11+ and a trusted ImageJ 1.x ij.jar.
"""

import argparse
import csv
import hashlib
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory


FIELDS = (
    "grain_id", "area_px2", "centroid_x_px", "centroid_y_px",
    "major_px", "minor_px", "angle_imagej_deg", "imagej_version",
)


def measure_masks(mask_manifest: Path, java: Path, ij_jar: Path) -> list[dict]:
    mask_manifest = Path(mask_manifest)
    java = Path(java).resolve(strict=True)
    ij_jar = Path(ij_jar).resolve(strict=True)
    source = Path(__file__).with_name("ImageJMaskMeasurements.java").resolve(strict=True)
    with mask_manifest.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        required = {"grain_id", "mask_path", "x_offset_px", "y_offset_px"}
        if not required.issubset(reader.fieldnames or ()):
            raise ValueError("Incomplete mask manifest header.")
        records = list(reader)

    if not records:
        return []
    ids = [record["grain_id"] for record in records]
    if any(not key for key in ids) or len(set(ids)) != len(ids):
        raise ValueError("Mask manifest IDs must be nonempty and unique.")
    stage_rows = []
    for index, record in enumerate(records):
        mask = (mask_manifest.parent / record["mask_path"]).resolve(strict=True)
        if any(character in str(mask) for character in "\t\r\n"):
            raise ValueError(f"Unexpected control character in mask path: {mask}")
        flag = (record.get("fit_ellipse") or "true").lower().strip()
        if flag not in {"true", "false", "1", "0"}:
            raise ValueError(f"Invalid fit_ellipse for {ids[index]}: {flag}")
        stage_rows.append(
            (index, mask, int(record["x_offset_px"]), int(record["y_offset_px"]),
             "true" if flag in {"true", "1"} else "false")
        )

    with TemporaryDirectory(prefix="petrocontour-imagej-") as temp_dir:
        index_file = Path(temp_dir) / "masks.tsv"
        index_file.write_text(
            "\n".join("\t".join(map(str, row)) for row in stage_rows),
            encoding="utf-8",
        )
        result = subprocess.run(
            [
                os.fspath(java), "-Djava.awt.headless=true", "-Dfile.encoding=UTF-8",
                "-Xmx768m", "-cp", os.fspath(ij_jar), os.fspath(source), os.fspath(index_file),
            ],
            capture_output=True, encoding="utf-8", check=False, timeout=120,
        )
    if result.returncode:
        raise RuntimeError(f"ImageJ process exited {result.returncode}: {result.stderr.strip()}")
    lines = result.stdout.splitlines()
    if len(lines) != len(records) + 1 or not lines[0]:
        raise RuntimeError("ImageJ output row count or version is missing.")
    version = lines[0]
    output = []
    for index, (grain_id, line) in enumerate(zip(ids, lines[1:])):
        cells = line.split("\t")
        if len(cells) != len(FIELDS) - 1 or int(cells[0]) != index:
            raise RuntimeError(f"Unexpected ImageJ row for grain {grain_id}.")
        values = [float(value) if value else None for value in cells[1:]]
        output.append(dict(zip(FIELDS, [grain_id, *values, version])))
    return output


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--java", type=Path, required=True)
    parser.add_argument("--ij-jar", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()

    rows = measure_masks(args.manifest, args.java, args.ij_jar)
    with args.output.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(rows)
    with args.ij_jar.open("rb") as handle:
        digest = hashlib.file_digest(handle, "sha256").hexdigest()
    version = rows[0]["imagej_version"] if rows else "not run (empty manifest)"
    print(f"ImageJ {version}: {len(rows)} raster measurements; ij.jar SHA-256 {digest}")


if __name__ == "__main__":
    main()
