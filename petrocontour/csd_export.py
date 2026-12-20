"""Write the numeric CSD record and a vector plot of the same bins."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
import csv
from dataclasses import dataclass
import json
import math
from numbers import Real
from pathlib import Path
from tempfile import TemporaryDirectory
from xml.etree import ElementTree as ET


COLUMNS = (
    "lower_mm", "upper_mm", "midpoint_mm", "observed_count", "observed_per_mm2",
    "corrected_per_mm3", "population_density_per_mm4", "ln_population_density",
    "lower95_per_mm4", "upper95_per_mm4", "reconstructed_count", "modeled_volume_fraction", "status",
)
TITLE = "Crystal size distribution"
X_LABEL = "Crystal size (mm)"
Y_LABEL = "ln[population density (mm⁻⁴)]"
CURVE_COLOR = "#126878"
INTERVAL_COLOR = "#5f8791"
FIT_COLOR = "#9a421d"
GAP_COLOR = "#77838d"


def _finite(value):
    return float(value) if isinstance(value, Real) and math.isfinite(value) else None


def _log_positive(value):
    value = _finite(value)
    return math.log(value) if value is not None and value > 0 else None


def _clean_number(value):
    if isinstance(value, Real) and not isinstance(value, (int, float)):
        value = value.item() if hasattr(value, "item") else float(value)
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return value


def _json_values(value):
    if isinstance(value, Mapping):
        return {key: _json_values(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [_json_values(item) for item in value]
    return _clean_number(value)


@dataclass(frozen=True)
class _Point:
    x: float
    y: float | None
    lower: float | None
    upper: float | None


def _points_from_rows(rows):
    points = []
    for row in rows:
        midpoint = _finite(row["midpoint_mm"])
        if midpoint is not None:
            points.append(_Point(
                midpoint,
                _finite(row["ln_population_density"]),
                _log_positive(row["lower95_per_mm4"]),
                _log_positive(row["upper95_per_mm4"]),
            ))
    return sorted(points, key=lambda point: point.x)


def _fit_line(fit):
    if not isinstance(fit, Mapping):
        return None
    size_range = fit.get("size_range_mm")
    if not isinstance(size_range, (tuple, list)) or len(size_range) != 2:
        return None
    left, right = (_finite(size) for size in size_range)
    slope, intercept = _finite(fit.get("slope")), _finite(fit.get("intercept"))
    if None in (left, right, slope, intercept) or left >= right:
        return None
    values = (slope * left + intercept, slope * right + intercept)
    if all(math.isfinite(value) for value in values):
        return (left, right), values
    return None


def _visible_interval(point):
    if point.lower is not None and point.upper is not None and point.lower <= point.upper:
        return point.lower, point.upper
    return None


def _upper_limits(points):
    return [(point.x, point.upper) for point in points if point.lower is None and point.upper is not None]


def _write_matplotlib(path, points, bounds, fit_line, description):
    from matplotlib import rc_context
    from matplotlib.backends.backend_svg import FigureCanvasSVG
    from matplotlib.figure import Figure

    style = {
        "svg.fonttype": "none", "svg.hashsalt": "petrocontour-csd",
        "font.family": "sans-serif", "font.sans-serif": ["Segoe UI", "DejaVu Sans"],
    }
    with rc_context(style):
        figure = Figure(figsize=(7.6, 4.6), facecolor="white")
        axes = figure.add_subplot()
        axes.set_title(TITLE, loc="left", color="#233546", weight="bold", pad=12)
        axes.set_xlabel(X_LABEL)
        axes.set_ylabel(Y_LABEL)
        axes.grid(axis="y", color="#d8e1e6", linewidth=0.7)
        axes.set_axisbelow(True)
        axes.spines["top"].set_visible(False)
        axes.spines["right"].set_visible(False)
        if bounds is not None:
            axes.set_xlim(*bounds)
        if any(point.y is not None for point in points):
            axes.plot(
                [point.x for point in points],
                [math.nan if point.y is None else point.y for point in points],
                color=CURVE_COLOR, marker="o", markersize=4, linewidth=1.4,
                label="CSD estimate", zorder=3,
            )
        intervals = [(point.x, interval) for point in points if (interval := _visible_interval(point))]
        if intervals:
            axes.vlines(
                [x for x, _ in intervals],
                [limits[0] for _, limits in intervals],
                [limits[1] for _, limits in intervals],
                color=INTERVAL_COLOR, linewidth=1, label="95% interval (finite limits)", zorder=2,
            )
        upper_limits = _upper_limits(points)
        if upper_limits:
            x, y = zip(*upper_limits)
            axes.plot(x, y, color=INTERVAL_COLOR, marker="v", linestyle="none", markersize=4,
                      label="95% upper bound only", zorder=2)
        gaps = [point.x for point in points if point.y is None]
        if gaps:
            axes.plot(
                gaps, [0.025] * len(gaps), transform=axes.get_xaxis_transform(),
                color=GAP_COLOR, marker="x", markersize=5, linestyle="none", label="No finite log density",
            )
        if fit_line:
            axes.plot(*fit_line, color=FIT_COLOR, linestyle="--", linewidth=1.4, label="Linear fit")
        if axes.get_legend_handles_labels()[0]:
            axes.legend(loc="best", fontsize="small", frameon=False)
        if not any(point.y is not None for point in points):
            axes.text(0.5, 0.50, "No plottable density estimates", transform=axes.transAxes,
                      ha="center", va="center", color=GAP_COLOR)
        figure.tight_layout(pad=1.5)
        FigureCanvasSVG(figure).print_svg(path, metadata={
            "Title": TITLE, "Description": description, "Date": None,
        })


def _fallback_limits(values, default):
    if not values:
        return default
    low, high = min(values), max(values)
    padding = max(0.5, abs(low) * 0.1) if low == high else (high - low) * 0.08
    return low - padding, high + padding


def _write_fallback_svg(path, points, bounds, fit_line, description):
    """Preserve exports from installations where Matplotlib is unavailable."""
    root = ET.Element("svg", xmlns="http://www.w3.org/2000/svg", viewBox="0 0 760 460", role="img")
    ET.SubElement(root, "title").text = TITLE
    ET.SubElement(root, "desc").text = description
    ET.SubElement(root, "rect", width="760", height="460", fill="white")
    canvas = ET.SubElement(root, "g", {"font-family": "sans-serif", "fill": "#233546"})

    def label(x, y, message, **attributes):
        ET.SubElement(canvas, "text", {"x": str(x), "y": str(y), **attributes}).text = message

    def line(x1, y1, x2, y2, color, **attributes):
        ET.SubElement(canvas, "line", {
            "x1": f"{x1:.3f}", "y1": f"{y1:.3f}", "x2": f"{x2:.3f}", "y2": f"{y2:.3f}",
            "stroke": color, **attributes,
        })

    x_min, x_max = bounds or _fallback_limits([point.x for point in points], (0.0, 1.0))
    estimates = [point.y for point in points if point.y is not None]
    intervals = [(point.x, interval) for point in points if (interval := _visible_interval(point))]
    upper_limits = _upper_limits(points)
    y_values = estimates + [limit for _, interval in intervals for limit in interval]
    y_values.extend(y for _, y in upper_limits)
    if fit_line:
        y_values.extend(fit_line[1])
    y_min, y_max = _fallback_limits(y_values, (0.0, 1.0))
    left, top, right, bottom = 88, 84, 700, 371

    def sx(x):
        return left + (x - x_min) / (x_max - x_min) * (right - left)

    def sy(y):
        return bottom - (y - y_min) / (y_max - y_min) * (bottom - top)

    label(left, 43, TITLE, **{"font-size": "22", "font-weight": "700"})
    label((left + right) / 2, 431, X_LABEL, **{"text-anchor": "middle", "font-size": "15"})
    label(24, (top + bottom) / 2, Y_LABEL, **{
        "text-anchor": "middle", "font-size": "15", "transform": "rotate(-90 24 227.5)",
    })
    for step in range(6):
        x_value = x_min + (x_max - x_min) * step / 5
        y_value = y_min + (y_max - y_min) * step / 5
        line(left, sy(y_value), right, sy(y_value), "#d8e1e6")
        line(sx(x_value), bottom, sx(x_value), bottom + 5, "#526371")
        label(round(sx(x_value), 3), bottom + 23, f"{x_value:.3g}", **{"text-anchor": "middle"})
        label(left - 9, round(sy(y_value) + 4, 3), f"{y_value:.3g}", **{"text-anchor": "end"})
    line(left, top, left, bottom, "#526371")
    line(left, bottom, right, bottom, "#526371")
    for x, (lower, upper) in intervals:
        line(sx(x), sy(lower), sx(x), sy(upper), INTERVAL_COLOR)
    for x, y in upper_limits:
        px, py = sx(x), sy(y)
        ET.SubElement(canvas, "polygon", fill=INTERVAL_COLOR, points=(
            f"{px - 3:.3f},{py - 2:.3f} {px + 3:.3f},{py - 2:.3f} {px:.3f},{py + 3:.3f}"
        ))

    previous = None
    for point in points:
        x = sx(point.x)
        if point.y is None:
            y = bottom - 7
            line(x - 3, y - 3, x + 3, y + 3, GAP_COLOR)
            line(x - 3, y + 3, x + 3, y - 3, GAP_COLOR)
            previous = None
            continue
        y = sy(point.y)
        if previous is not None:
            line(*previous, x, y, CURVE_COLOR, **{"stroke-width": "1.5"})
        ET.SubElement(canvas, "circle", cx=f"{x:.3f}", cy=f"{y:.3f}", r="3", fill=CURVE_COLOR)
        previous = (x, y)
    if fit_line:
        (x0, x1), (y0, y1) = fit_line
        line(sx(x0), sy(y0), sx(x1), sy(y1), FIT_COLOR, **{"stroke-dasharray": "6 4"})
    legends = []
    if estimates:
        legends.append((CURVE_COLOR, "CSD estimate"))
    else:
        label((left + right) / 2, (top + bottom) / 2, "No plottable density estimates",
              **{"text-anchor": "middle", "fill": GAP_COLOR})
    if intervals:
        legends.append((INTERVAL_COLOR, "95% interval (finite limits)"))
    if upper_limits:
        legends.append((INTERVAL_COLOR, "95% upper bound only"))
    if len(estimates) < len(points):
        legends.append((GAP_COLOR, "No finite log density"))
    if fit_line:
        legends.append((FIT_COLOR, "Linear fit"))
    x, y = left, 62
    for color, name in legends:
        if x + 7 * len(name) > right:
            x, y = left, y + 16
        label(x, y, name, **{"fill": color, "font-size": "12"})
        x += 18 + 7 * len(name)
    ET.ElementTree(root).write(path, encoding="utf-8", xml_declaration=True)


def write_csd_outputs(directory: Path, rows: Sequence[Mapping], metadata: Mapping, *, _group=None) -> dict[str, Path]:
    """Export paper-style bins, an SVG and the full analysis configuration."""
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    records = [{column: _clean_number(row.get(column)) for column in COLUMNS} for row in rows]
    for record in records:
        density = _finite(record["population_density_per_mm4"])
        if density is not None:
            record["ln_population_density"] = _log_positive(density)
    points = _points_from_rows(records)
    bin_limits = [limit for row in records for field in ("lower_mm", "upper_mm")
                  if (limit := _finite(row[field])) is not None]
    fit_line = _fit_line(metadata.get("fit"))
    if fit_line:
        bin_limits.extend(fit_line[0])
    bounds = (min(bin_limits), max(bin_limits)) if len(set(bin_limits)) > 1 else None
    details = [str(metadata[key]) for key in ("name", "method") if metadata.get(key)]
    description = " | ".join([TITLE, *details])

    prefix = "csd" if _group is None else f"csd_group_{_group:03d}"
    outputs = {kind: directory / f"{prefix}_{name}" for kind, name in (
        ("table", "table.csv"), ("curve", "curve.svg"), ("metadata", "metadata.json"),
    )}
    with TemporaryDirectory(prefix=".csd-", dir=directory) as temporary:
        staging = Path(temporary)
        with (staging / outputs["table"].name).open("w", encoding="utf-8-sig", newline="") as file:
            writer = csv.DictWriter(file, fieldnames=COLUMNS)
            writer.writeheader()
            writer.writerows(records)
        (staging / outputs["metadata"].name).write_text(
            json.dumps(_json_values(metadata), ensure_ascii=False, indent=2, allow_nan=False) + "\n",
            encoding="utf-8",
        )
        svg = staging / outputs["curve"].name
        try:
            _write_matplotlib(svg, points, bounds, fit_line, description)
        except ImportError:
            _write_fallback_svg(svg, points, bounds, fit_line, description)
        for path in outputs.values():
            (staging / path.name).replace(path)
    for number, group in enumerate(metadata.get("shape_groups", ()), 1):
        if group["rows"]:
            info = dict(group["metadata"], group_number=number, group_name=group["name"],
                        group_source=group["source"], grain_ids=group["ids"], input=metadata.get("input"))
            paths = write_csd_outputs(directory, group["rows"], info, _group=number)
            outputs.update({f"group_{number:03d}_{kind}": path for kind, path in paths.items()})
    return outputs
