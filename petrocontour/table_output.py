"""Reproducible table-only results, with source row numbers and editable vector charts."""

from dataclasses import asdict
from hashlib import sha256
import csv
import json
from pathlib import Path

from . import __version__
from .core import _spreadsheet_text
from .csd_export import write_csd_outputs
from .project import photo_sha256
from .project_output import MANIFEST, publish
from .table_charts import NAMES, make_charts
from .table_curves import CurveData
from .table_input import EXAMPLE, unit_text

ARTIFACTS = {
    "merged_measurements.csv", "excluded_rows.csv", "table_analysis.json", "sources.csv",
    "size_statistics.csv", "size_bins.csv", "size_cumulative.csv",
    "csd_table.csv", "csd_metadata.json", "csd_curve.svg", "csd_curve.png",
    "csd_by_field.csv", "imported_csd_points.csv",
    *(name + suffix for name in NAMES.values() for suffix in (".svg", ".png")),
}


def _csv(path, header, rows):
    with path.open("w", encoding="utf-8-sig", newline="") as file:
        writer = csv.writer(file)
        writer.writerow(header)
        for row in rows:
            writer.writerow(_spreadsheet_text(x) if isinstance(x, str) else x for x in row)


def _source_details(source, index):
    tab, m = source.table, source.mapping
    headers = tab.headers(m.header)
    return {
        "table": index, "source": tab.name, "sheet": tab.sheet, "series": tab.series, "sha256": tab.digest,
        "field": source.field, "count": source.count, "area_mm2": source.area_mm2,
        "mapping": asdict(m), "headers": headers, "decimal_comma": tab.decimal_comma,
    }


def _png(data, path):
    from PySide6.QtGui import QGuiApplication, QImage, QPainter
    from PySide6.QtSvg import QSvgRenderer

    if QGuiApplication.instance() is None:
        raise ValueError("请通过桌面窗口导出 PNG。")
    renderer = QSvgRenderer(data)
    if not renderer.isValid():
        raise ValueError("图形转换失败，原结果未更改。")
    bounds = renderer.viewBoxF()
    image = QImage(2400, round(2400*bounds.height()/bounds.width()), QImage.Format.Format_RGB32)
    image.setDotsPerMeterX(11811)
    image.setDotsPerMeterY(11811)
    image.fill(0xffffffff)
    painter = QPainter(image)
    try:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        renderer.render(painter)
    finally:
        painter.end()
    if not image.save(str(path)):
        raise OSError(f"无法保存 {path.name}。")


def _render(folder, result, charts, png):
    inputs = [_source_details(s, i) for i, s in enumerate(result.sources, 1)]
    _csv(folder/"sources.csv", ("table", "source", "field", "grains", "area_mm2", "sha256"),
         ((r["table"], r["source"], r["field"], r["count"], r["area_mm2"], r["sha256"]) for r in inputs))
    _csv(folder/"excluded_rows.csv", ("table", "source", "source_row", "original_id", "reason", "invalid"),
         ((p.source, inputs[p.source-1]["source"], p.row, p.identifier, p.reason, int(p.invalid))
          for p in result.omitted))
    for name, data in charts.items():
        (folder/(NAMES[name]+".svg")).write_bytes(data)
        if png:
            _png(data, folder/(NAMES[name]+".png"))
    if isinstance(result, CurveData):
        _csv(folder/"imported_csd_points.csv", ("table", "source", "source_row", "midpoint", "unit",
                                                "ln_population_density", "original_value"),
             ((i, name, line, x, unit_text(result.unit), y, raw)
              for i, (name, rows) in enumerate(result.curves, 1) for x, y, line, raw in rows))
        config = {"petrocontour_version": __version__, "inputs": inputs, "mode": "plot_original_log_values",
                  "x_unit": unit_text(result.unit), "notes": "Source bins overlaid only, no stereological correction."}
        (folder/"table_analysis.json").write_text(
            json.dumps(config, allow_nan=False, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        return
    # The normalized CSV can be reopened as a single measurement table. Do not give
    # a diameter a fabricated minor axis or label raw pixel lengths as millimetres.
    suffix = "_px" if result.unit == "px" else "_mm" if result.unit else ""
    keys = (("major"+suffix, "minor"+suffix) if result.grains[0].minor is not None else ("diameter"+suffix,))
    _csv(folder/"merged_measurements.csv",
         ("grain_id", *keys, "effective_area_mm2", "table", "source_name", "source_row", "original_id", "field_id"),
         ((f"T{p.source:03}-R{p.row}", p.value, *((p.minor,) if p.minor is not None else ()),
           result.area_mm2, p.source, inputs[p.source-1]["source"], p.row, p.identifier,
           result.sources[p.source-1].field) for p in result.grains))
    unit = result.length_label
    _csv(folder/"size_statistics.csv", ("scope", "name", "metric", "unit", "count", "min", "D10", "D50",
                                         "D90", "max", "mean"),
         ((i or "total", r.name, result.metric, unit, r.count, r.minimum, r.p10, r.p50, r.p90, r.maximum, r.mean)
          for i, r in enumerate(result.distributions)))
    _csv(folder/"size_bins.csv", ("lower", "upper", "unit", "observed_count", "percent"),
         ((a, b, unit, n, n*100/result.total.count) for a, b, n in result.histogram))
    _csv(folder/"size_cumulative.csv", ("scope", "size", "unit", "count_le", "percent_le"),
         ((i or "total", length, unit, n, 100*n/r.count) for i, r in enumerate(result.distributions)
          for length, n in r.steps))
    config = {
        "petrocontour_version": __version__, "inputs": inputs, "options": asdict(result.options),
        "effective_area_mm2": result.area_mm2, "length_unit": unit, "metric": result.metric,
        "included_2d": result.total.count, "excluded": len(result.omitted),
        "invalid": sum(row.invalid for row in result.omitted), "csd_unavailable": result.unavailable,
        "percentiles": "number weighted, linear interpolation at (n-1)*p",
        "cumulative": "100 * count(size <= x) / count(all included 2D sections)",
        "histogram": "left-closed bins, last bin includes upper bound",
    }
    (folder/"table_analysis.json").write_text(
        json.dumps(config, allow_nan=False, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    if result.field_curves:
        _csv(folder/"csd_by_field.csv", ("field", "midpoint_mm", "ln_population_density", "observed_count",
                                         "population_density_per_mm4", "status"),
             ((name, *point) for name, rows in result.field_curves for point in rows))
    if result.csd_rows:
        meta = dict(result.metadata, petrocontour_version=__version__, input=config)
        paths = write_csd_outputs(folder, result.csd_rows, meta)
        if png:
            _png(paths["curve"].read_bytes(), folder/"csd_curve.png")


def default_folder(result):
    first = result.sources[0].table.path
    if first is None or first == EXAMPLE:
        return Path.home() / "Documents" / "PetroContour-测量表作图"
    return first.with_name(f"{first.stem}-测量表作图")


def _identity(result):
    inputs = [s.table.identity for s in result.sources]
    return sha256(json.dumps(["table-workspace", inputs]).encode()).hexdigest()


def destination(result, parent):
    """Use a different folder for a changed selection without touching other exports."""
    root = Path(parent)/default_folder(result).name
    key = _identity(result)
    for index in range(1, 1000):
        folder = root if index == 1 else root.with_name(f"{root.name}-{index}")
        if not folder.exists():
            return folder
        if folder.is_dir() and not folder.is_symlink() and not folder.is_junction():
            try:
                record = json.loads((folder/MANIFEST).read_text(encoding="utf-8"))
            except (ValueError, OSError):
                continue
            if isinstance(record, dict) and record.get("source_sha256") == key:
                return folder
    raise ValueError("存在过多同名目录，请另选保存位置。")


def export_tables(result, folder, *, png=False):
    checked = set()
    for source in result.sources:
        tab = source.table
        if tab.path and tab.path not in checked:
            if photo_sha256(tab.path) != tab.digest:
                raise ValueError(f"文件「{tab.path.name}」已修改。请重新导入后再导出。")
            checked.add(tab.path)
    charts = make_charts(result)
    return publish(Path(folder), _identity(result), lambda d: _render(d, result, charts, png), ARTIFACTS)
