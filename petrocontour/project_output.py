"""Publish a consistent set of managed artifacts, preserving unrelated user files."""

import csv
from colorsys import hsv_to_rgb
import json
import re
from shutil import copyfile
from pathlib import Path
from tempfile import TemporaryDirectory

from .core import _mask, _spreadsheet_text, draw_overlay, write_measurements, write_summary
from .outline_export import EDITABLE, NUMBERED, FILES as CONTOUR_FILES, write_contours
from .project import ProjectError, load_project, photo_sha256, save_project


PALETTE = ("#63b5ff", "#ffad60", "#a2afff", "#ed84b3", "#f2d66f", "#53d3da", "#ef816a", "#c8e99a")
MANIFEST = "petrocontour-results.json"
ARTIFACTS = {
    *CONTOUR_FILES, EDITABLE, NUMBERED, "segmentation_preview_unlabeled.jpg",
    "shape_groups.csv", "shape_assignments.csv",
    "project.pcproj", "measurements.csv", "summary.csv", "categories.csv", "segmentation.png",
    "segmentation_preview.jpg", "csd_table.csv", "csd_curve.svg", "csd_metadata.json", "observed_grains.csv",
    "axis_ratios.csv", "shape_frequencies.csv", "shape_by_size.csv", "analysis.json", "shape_stability.csv",
}


def colors_for(grains):
    names = dict.fromkeys(g.category for g in grains)
    return {name: PALETTE[i] if i < len(PALETTE) else
            "#" + "".join(f"{round(v*255):02x}" for v in hsv_to_rgb((i*0.618034) % 1, 0.66, 0.97))
            for i, name in enumerate(names)}


def default_directory(source):
    source = Path(source).resolve()
    return source.parent / f"{source.name}-PetroContour"


def _matching_project(path, photo):
    if path.is_symlink() or not path.is_file():
        return None
    try:
        saved = load_project(path)
    except (ProjectError, OSError, RuntimeError, OverflowError, RecursionError):
        return None
    if (saved.image_path == photo.image_path and saved.sha256 == photo.sha256
            and saved.image_size == photo.image_size and saved.orientation == photo.orientation):
        return saved
    return None


def open_photo_project(photo):
    """Resume a matching project or create one beside the photo without overwriting anything."""
    source = photo.image_path
    primary = source.with_suffix(".pcproj")
    existing = default_directory(source) / "project.pcproj"
    for index in range(1000):
        suffix = "" if index == 1 else f"-{index}"
        candidate = primary if not index else source.with_name(f"{source.name}{suffix}.pcproj")
        if candidate.is_symlink() or candidate == source:
            continue
        if candidate.exists():
            saved = _matching_project(candidate, photo)
            if saved is not None:
                return saved, candidate, "已继续上次的工程"
            continue
        # A pre-0.1.29 result directory may already contain hours of review work.
        saved = _matching_project(existing, photo)
        try:
            save_project(candidate, saved or photo, create_only=True)
        except FileExistsError:
            concurrent = _matching_project(candidate, photo)
            if concurrent is not None:
                return concurrent, candidate, "已继续上次的工程"
            continue
        if saved:
            return saved, candidate, "已从旧结果恢复工程"
        return photo, candidate, "已创建工程" if not index else "已保留同名文件，另建工程"
    raise ProjectError("同名工程过多，请另存工程。")


def _csv(path, header, rows):
    with path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(header)
        writer.writerows(rows)


def _shape_files(folder, report, groups):
    if not report:
        return
    entries = [report["applied"], *report["candidates"]]
    _csv(folder / "shape_stability.csv", ("S", "I", "L", "S/I", "I/L", "bootstrap_wins", "fraction"),
         ((*p["axes"], p["s_i"], p["i_l"], p["wins"], p["fraction"]) for p in report["stability"]))
    _csv(folder / "axis_ratios.csv", ("model", "S", "I", "L", "S/I", "I/L", "cdf_distance", "frequency_R2"),
         (("applied" if i == 0 else i, *p["axes"], p["s_i"], p["i_l"], p.get("distance"), p["frequency_r_squared"])
          for i, p in enumerate(entries)))
    _csv(folder / "shape_frequencies.csv", ("low", "high", "observed", "applied", "fit1", "fit2", "fit3", "fit4", "fit5"),
         ((report["edges"][i], report["edges"][i+1], value, *(p["frequency"][i] for p in entries))
          for i, value in enumerate(report["observed"])))
    _csv(folder / "shape_by_size.csv", ("min_major", "max_major", "unit", "n", "S", "I", "L", "S/I", "I/L", "cdf_distance"),
         ((p["min_major"], p["max_major"], p["unit"], p["n"], *p["axes"], p["s_i"], p["i_l"], p["distance"])
          for p in groups))


def _group_files(folder, meta):
    groups = meta.get("shape_groups", ())
    if not groups:
        return
    by_grain = []
    summary = []
    for number, group in enumerate(groups, 1):
        info = group["metadata"]
        report = info.get("shape_report")
        axes = group["axes"] or (report["applied"]["axes"] if report else ("", "", ""))
        name = _spreadsheet_text(group["name"])
        prefix = f"csd_group_{number:03d}" if group["rows"] else ""
        summary.append((number, name, _spreadsheet_text(group["source"]), len(group["ids"]), info["complete_count"],
                        info.get("included_count", 0), "fixed" if group["axes"] else "auto", *axes,
                        info.get("total_modeled_volume_fraction"), prefix, info["csd_unavailable"]))
        by_grain.extend((_spreadsheet_text(gid), number, name, meta["gray_means"].get(gid)) for gid in group["ids"])
    _csv(folder / "shape_groups.csv", ("group", "name", "source", "grains", "complete", "included", "mode",
                                       "S", "I", "L", "volume_fraction", "file_prefix", "note"), summary)
    _csv(folder / "shape_assignments.csv", ("grain_id", "group", "name", "mean_gray"), by_grain)


def _render(folder, result, image):
    import numpy as np
    from PIL import Image, ImageColor

    from .review_masks import review_roi_mask

    project, analysis = result.project, result.analysis
    save_project(folder / "project.pcproj", project, destination_dir=folder.parent)
    metadata = dict(result.metadata, project_sha256=photo_sha256(folder / "project.pcproj"))
    write_measurements(folder / "measurements.csv", analysis)
    write_summary(folder / "summary.csv", analysis)
    colors = colors_for(project.grains)
    _csv(folder / "categories.csv", ("grain_id", "category", "color", "review_confirmed"),
         ((_spreadsheet_text(g.id), _spreadsheet_text(g.category), colors[g.category], g.confirmed)
          for g in result.grains))
    valid = review_roi_mask(*image.size, project.roi)
    indexed = len(colors) <= 255
    pixels = np.zeros(valid.shape if indexed else (*valid.shape, 3), dtype=np.uint8)
    keys = {name: i if indexed else ImageColor.getrgb(color) for i, (name, color) in enumerate(colors.items(), 1)}
    for g in result.grains:
        x, y, mask = _mask(g.polygon, *image.size)
        section = np.s_[y:y+mask.shape[0], x:x+mask.shape[1]]
        pixels[section][mask & valid[section]] = keys[g.category]
    segmentation = Image.fromarray(pixels)
    if indexed:
        segmentation.putpalette([0, 0, 0] + [value for color in colors.values() for value in ImageColor.getrgb(color)])
    segmentation.save(folder / "segmentation.png")
    del segmentation, pixels, valid
    write_contours(folder, result.grains, image.size)
    # Distinct names are essential when Explorer hides registered file extensions.
    copyfile(folder / "contours.svg", folder / EDITABLE)
    copyfile(folder / "contours-numbered.svg", folder / NUMBERED)
    for filename, labels in (("segmentation_preview.jpg", True), ("segmentation_preview_unlabeled.jpg", False)):
        with draw_overlay(image, result.grains, project.roi, analysis, labels=labels) as overlay:
            overlay.thumbnail((1800, 1800))
            overlay.save(folder / filename, quality=93)
    (folder / "analysis.json").write_text(
        json.dumps(metadata, ensure_ascii=False, allow_nan=False, indent=2), encoding="utf-8",
    )
    _shape_files(folder, result.metadata["shape_report"], result.metadata["size_groups"])
    _group_files(folder, metadata)
    if result.rows:
        from .csd_export import write_csd_outputs
        from .csd_inputs import from_analysis
        from .csd_workflow import _write_grains

        write_csd_outputs(folder, result.rows, metadata)
        _write_grains(folder / "observed_grains.csv", from_analysis(analysis).grains)


def publish(folder, source_hash, render, allowed=ARTIFACTS):
    """Only replace known files from this source. Roll back failed Windows file replacements."""
    def managed(name):
        return isinstance(name, str) and (name in allowed or (allowed is ARTIFACTS and re.fullmatch(
            r"csd_group_[0-9]{3,}_(?:table\.csv|curve\.svg|metadata\.json)", name)))

    folder = Path(folder)
    if folder.is_symlink() or folder.is_junction():
        raise ValueError("请将结果保存到实际目录。")
    folder.mkdir(exist_ok=True, parents=True)
    manifest = folder / MANIFEST
    previous = set()
    if manifest.exists():
        record = json.loads(manifest.read_text(encoding="utf-8"))
        if not isinstance(record, dict) or record.get("source_sha256") != source_hash:
            raise ValueError("结果目录属于不同的原始文件。请另选保存位置。")
        names = record.get("files")
        if not isinstance(names, list) or not all(map(managed, names)):
            raise ValueError("已有结果目录的文件清单不兼容，请另选目录。")
        previous = set(names)
    with TemporaryDirectory(dir=folder, prefix=".new-") as temp:
        stage = Path(temp)
        render(stage)
        files = {file.name for file in stage.iterdir()}
        if not all(map(managed, files)):
            raise ValueError("发现未知的分析产物。")
        for name in files | previous:
            path = folder / name
            if path.is_symlink() or (path.exists() and (name not in previous or not path.is_file())):
                raise ValueError(f"目录内已有非本工程生成的 {name}。请另选保存位置。")
        (stage / MANIFEST).write_text(json.dumps(
            {"source_sha256": source_hash, "files": sorted(files)}, indent=2,
        ), encoding="utf-8")
        backup = stage / "old"
        backup.mkdir()
        installed = []
        try:
            for name in sorted(previous | {MANIFEST}):
                if (folder / name).exists():
                    (folder / name).replace(backup / name)
            for name in [*sorted(files), MANIFEST]:
                (stage / name).replace(folder / name)
                installed.append(name)
        except OSError:
            for name in reversed(installed):
                (folder / name).unlink(missing_ok=True)
            for file in backup.iterdir():
                file.replace(folder / file.name)
            raise
    return folder


def save_results(result, image, folder=None):
    project = result.project
    source_hash = photo_sha256(project.image_path)
    if project.sha256 and source_hash != project.sha256:
        raise ValueError("原图已变化，请重新关联原图。")
    return publish(folder or default_directory(project.image_path), source_hash,
                   lambda stage: _render(stage, result, image))
