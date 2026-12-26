"""Validated physical inputs for crystal-size distribution analysis."""

from __future__ import annotations

from collections import Counter
import csv
from dataclasses import dataclass
from io import StringIO
import math
from pathlib import Path
import re
import unicodedata
from zipfile import ZipFile
import xml.etree.ElementTree as ET

import numpy as np
from PIL import Image, ImageOps

from .core import Analysis, Calibration, _component_spans, _measure, _touches_roi_boundary


@dataclass(frozen=True)
class SizeRecord:
    grain_id: str
    major_mm: float
    minor_mm: float
    area_mm2: float | None = None

    def __post_init__(self) -> None:
        major = _positive(self.major_mm, f"{self.grain_id} major axis")
        minor = _positive(self.minor_mm, f"{self.grain_id} minor axis")
        if minor > major:
            raise ValueError(f"{self.grain_id}: Minor must be no greater than Major; check the axis columns.")
        if self.area_mm2 is not None:
            _positive(self.area_mm2, f"{self.grain_id} section area")


@dataclass(frozen=True)
class CSDInput:
    grains: tuple[SizeRecord, ...]
    effective_area_mm2: float
    name: str
    source: str
    warnings: tuple[str, ...] = ()
    shape: tuple[float, float, float] | None = None
    roundness: float | None = None
    fabric: str | None = None
    orientation: str | None = None
    pixel_size_mm: tuple[float, float] | None = None

    def __post_init__(self) -> None:
        _positive(self.effective_area_mm2, "Effective analysis area")
        if not self.grains:
            raise ValueError("No complete measured grains remain. Include grains fully inside the analysis region.")
        if len({grain.grain_id for grain in self.grains}) != len(self.grains):
            raise ValueError("Grain identifiers must be unique.")


_UNIT_NAMES = {
    "m": ("m", "meter", "metre", "米"),
    "cm": ("cm", "centimeter", "centimetre", "厘米"),
    "mm": ("mm", "millimeter", "millimetre", "毫米"),
    "um": ("um", "micrometer", "micrometre", "micron", "微米"),
    "nm": ("nm", "nanometer", "nanometre", "纳米"),
}
_LENGTH_TO_MM = {"m": 1000.0, "cm": 10.0, "mm": 1.0, "um": 0.001, "nm": 0.000001}
_EXCLUDED = {"edge", "pending", "outside", "empty"}
_SUMMARY_NAMES = ("区域汇总.csv", "summary.csv")
_MEASUREMENT_NAMES = ("颗粒测量.csv", "grains.csv", "measurements.csv")


def _positive(value: object, field: str) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        raise ValueError(f"{field} must be a positive number.") from None
    if not math.isfinite(number) or number <= 0:
        raise ValueError(f"{field} must be finite and positive.")
    return number


def _unit(value: str, *, area: bool = False) -> str:
    key = unicodedata.normalize("NFKC", value.strip().lower()).replace("μ", "u").replace("µ", "u")
    if area:
        key = re.sub(r"^(?:square\s+|sq\.?\s+|平方)|(?:\s*\^?\s*2)$", "", key)
    key = key.removesuffix("s")
    for canonical, aliases in _UNIT_NAMES.items():
        if key in aliases:
            return canonical
    kind = "area" if area else "length"
    raise ValueError(f"Unsupported {kind} unit {value!r}. Use a calibrated physical unit such as mm, µm, or cm.")


def _length_unit(explicit: str | None, declared: list[str]) -> str:
    units = {_unit(text) for text in declared if text and text.strip()}
    if explicit:
        units.add(_unit(explicit))
    if not units:
        raise ValueError("A physical length unit is required. Supply the calibrated Major/Minor unit, such as mm or µm.")
    if len(units) > 1:
        raise ValueError("Conflicting physical length units. Check the file metadata and the specified unit.")
    return units.pop()


def _area_mm2(value: object, area_unit: str) -> float:
    return _positive(_positive(value, "Effective analysis area") * _LENGTH_TO_MM[_unit(area_unit, area=True)] ** 2,
                     "Effective analysis area in mm²")


def _record(
    identifier: str, major: object, minor: object, area: object, length_factor: float,
    area_factor: float | None = None,
) -> SizeRecord:
    return SizeRecord(
        identifier,
        _positive(major, f"{identifier} Major") * length_factor,
        _positive(minor, f"{identifier} Minor") * length_factor,
        None if area is None or area == "" else _positive(area, f"{identifier} Area") *
        (area_factor if area_factor is not None else length_factor ** 2),
    )


def _warn_excluded(statuses: Counter[str]) -> tuple[str, ...]:
    return tuple(f"Excluded {count} {status} grain(s)." for status, count in sorted(statuses.items()) if count)


def from_analysis(analysis: Analysis, *, name: str = "PetroContour") -> CSDInput:
    """Use a calibrated native analysis and its measured effective area."""
    if analysis.calibration is None:
        raise ValueError("Calibrate the image in physical units before calculating CSD.")
    unit = _unit(analysis.calibration.unit)
    factor = _LENGTH_TO_MM[unit]
    grains = tuple(
        _record(item.grain_id, item.major, item.minor, item.area, factor)
        for item in analysis.measurements if item.status == "complete"
    )
    excluded = Counter(item.status for item in analysis.measurements if item.status != "complete")
    return CSDInput(
        grains, _area_mm2(analysis.summary.roi_area, unit), name, "PetroContour analysis",
        _warn_excluded(excluded), pixel_size_mm=(
            analysis.calibration.x_per_pixel * factor, analysis.calibration.y_per_pixel * factor,
        ),
    )


def _headers_and_rows(cells: list[list[object]], name: str) -> list[dict[str, str]]:
    if not cells:
        raise ValueError(f"{name} is empty.")
    keys = [str(value or "").strip().removeprefix("\ufeff").casefold().replace(" ", "_")
            for value in cells[0]]
    named = [key for key in keys if key]
    if len(set(named)) != len(named):
        raise ValueError(f"{name} has duplicate column names.")
    rows = []
    for ordinal, values in enumerate(cells[1:], start=2):
        if not any(value is not None and str(value).strip() for value in values):
            continue
        if len(values) > len(keys):
            raise ValueError(f"{name} line {ordinal} has more fields than its header.")
        if len(values) < len(keys):
            values = [*values, *[""] * (len(keys) - len(values))]
        row = {key: "" if value is None else str(value).strip() for key, value in zip(keys, values)}
        rows.append(row)
    return rows


def _text_rows(data: bytes, name: str) -> list[dict[str, str]]:
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        text = data.decode("utf-16")
    else:
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = data.decode("gb18030")
    first_line = next((line for line in text.splitlines() if line.strip()), "")
    delimiter = "\t" if "\t" in first_line else (";" if ";" in first_line else ",")
    result = [row for row in csv.reader(StringIO(text), delimiter=delimiter, strict=True)
              if any(value.strip() for value in row)]
    return _headers_and_rows(result, name)


def _file_rows(path: Path) -> list[dict[str, str]]:
    if path.suffix.casefold() != ".xlsx":
        return _text_rows(path.read_bytes(), path.name)
    try:
        from openpyxl import load_workbook
    except ImportError:
        raise ValueError("Excel import requires openpyxl. Export the measured results as a CSV or TSV file.") from None

    workbook = load_workbook(path, read_only=True, data_only=True, keep_links=False)
    try:
        data = [list(row) for row in workbook.active.values if any(value is not None for value in row)]
        return _headers_and_rows(data, path.name)
    finally:
        workbook.close()


def _table_sources(
    path: Path, summary_path: Path | str | None,
) -> tuple[list[dict[str, str]], list[dict[str, str]] | None]:
    if path.suffix.casefold() == ".zip":
        with ZipFile(path) as bundle:
            available = set(bundle.namelist())
            grain_names = available.intersection(_MEASUREMENT_NAMES)
            summary_names = available.intersection(_SUMMARY_NAMES)
            if len(grain_names) != 1 or len(summary_names) > 1:
                raise ValueError("Select a PetroContour analysis ZIP with one particle table and one regional summary.")
            grain_name = grain_names.pop()
            rows = _text_rows(bundle.read(grain_name), grain_name)
            summary = None
            if summary_names:
                summary_name = summary_names.pop()
                summary = _text_rows(bundle.read(summary_name), summary_name)
    else:
        rows = _file_rows(path)
        summary = None
        if summary_path is None and path.name.casefold() in _MEASUREMENT_NAMES:
            adjacent = [_file_rows(path.parent / name) for name in _SUMMARY_NAMES if (path.parent / name).is_file()]
            if len(adjacent) > 1:
                raise ValueError("Multiple regional summaries exist. Select the matching summary explicitly.")
            if adjacent:
                summary = adjacent[0]
    return rows, _file_rows(Path(summary_path)) if summary_path is not None else summary


def load_table(
    path: Path | str, *, unit: str | None = None, effective_area: float | None = None,
    area_unit: str | None = None, summary_path: Path | str | None = None,
) -> CSDInput:
    """Load calibrated ellipse axes from CSV, TSV, XLSX, or a native analysis ZIP."""
    path = Path(path)
    rows, summary = _table_sources(path, summary_path)
    if not rows:
        raise ValueError("The particle table has no measurement rows.")
    if summary is not None and len(summary) != 1:
        raise ValueError("The regional summary must have exactly one data row.")
    area_row = summary[0] if summary is not None else {}
    fields = rows[0]
    if "major_mm" in fields and "minor_mm" in fields:
        major_key, minor_key = "major_mm", "minor_mm"
        declared = ["mm"]
    elif "major" in fields and "minor" in fields:
        major_key, minor_key = "major", "minor"
        declared = [area_row.get("unit", ""), *(row.get("unit", "") for row in rows)]
    else:
        raise ValueError("Particle results must contain Major and Minor fitted-ellipse axes. Export ImageJ Fit Ellipse.")
    length_unit = _length_unit(unit, declared)
    factor = _LENGTH_TO_MM[length_unit]
    if effective_area is not None:
        analyzed_area = _area_mm2(effective_area, area_unit or length_unit)
    elif area_row.get("roi_area") or area_row.get("effective_area"):
        analyzed_area = _area_mm2(area_row.get("roi_area") or area_row["effective_area"],
                                  area_unit or area_row.get("unit") or length_unit)
    elif area_row.get("effective_area_mm2"):
        analyzed_area = _area_mm2(area_row["effective_area_mm2"], "mm")
    elif "effective_area_mm2" in fields:
        areas = {_area_mm2(row["effective_area_mm2"], "mm") for row in rows if row["effective_area_mm2"]}
        if len(areas) != 1:
            raise ValueError("The table must specify one shared effective area or an explicit total area.")
        analyzed_area = areas.pop()
    else:
        raise ValueError("Supply the effective measured ROI area or its regional summary. Particle Total Area is not the ROI area.")

    grains = []
    excluded: Counter[str] = Counter()
    for index, row in enumerate(rows, start=1):
        status = row.get("status", "complete").casefold()
        if status in _EXCLUDED:
            excluded[status] += 1
            continue
        if status != "complete":
            raise ValueError(f"Particle row {index} has an unsupported status {status!r}.")
        identifier = row.get("grain_id") or row.get("id") or row.get("") or f"G{index}"
        area = row.get("area_mm2") if "area_mm2" in fields else row.get("area")
        grains.append(_record(identifier, row[major_key], row[minor_key], area, factor,
                              1.0 if "area_mm2" in fields else None))
    pixels = None
    if area_row.get("x_per_pixel") and area_row.get("y_per_pixel"):
        pixel_factor = _LENGTH_TO_MM[_unit(area_row.get("unit") or length_unit)]
        pixels = tuple(_positive(area_row[key], key) * pixel_factor for key in ("x_per_pixel", "y_per_pixel"))
    return CSDInput(tuple(grains), analyzed_area, path.stem, str(path), _warn_excluded(excluded),
                    pixel_size_mm=pixels)


class _OutlineXML(ET.TreeBuilder):
    def doctype(self, name: str, public_id: str | None, system_id: str | None) -> None:
        raise ValueError("A CSD outline file must not contain a document type declaration.")


def _parse_xml(path: Path) -> ET.Element:
    payload = path.read_bytes()
    try:
        return ET.fromstring(payload, parser=ET.XMLParser(target=_OutlineXML()))
    except ET.ParseError as original:
        if not re.search(rb"encoding\s*=", payload[:100], re.I):
            for encoding in ("gb18030", "cp1252"):
                try:
                    return ET.fromstring(payload.decode(encoding), parser=ET.XMLParser(target=_OutlineXML()))
                except (UnicodeError, ET.ParseError):
                    continue
        raise ValueError(f"Invalid CSD XML: {original}. Export the raw outline XML from CSDCorrections.") from original


def _xml_text(root: ET.Element, tag: str) -> str:
    return root.findtext(tag, "").strip()


def _xml_shape(
    sample: ET.Element, warnings: list[str],
) -> tuple[tuple[float, float, float] | None, float | None]:
    axes = [_xml_text(sample, axis) for axis in ("short", "inter", "long")]
    shape = None
    if any(axes):
        try:
            short, intermediate, long = (_positive(value, "Shape axis") for value in axes)
            if not short <= intermediate <= long:
                raise ValueError("Shape axes are out of order.")
            shape = (short, intermediate, long)
        except ValueError:
            warnings.append("Ignored invalid S:I:L shape metadata.")
    rounding = _xml_text(sample, "roundness")
    roundness = None
    if rounding:
        try:
            value = float(rounding)
            if not 0 <= value <= 1:
                raise ValueError("Invalid roundness.")
            roundness = value
        except ValueError:
            warnings.append("Ignored invalid roundness metadata.")
    return shape, roundness


def load_csd(
    path: Path | str, *, unit: str | None = None, effective_area: float | None = None,
    area_unit: str | None = None, dataset: int | None = None,
) -> CSDInput:
    """Read raw fitted-ellipse outlines from CSDCorrections XML."""
    path = Path(path)
    root = _parse_xml(path)
    if root.tag.casefold() != "csd_data":
        raise ValueError("The XML file is not CSDCorrections CSD_data.")
    available = [number for number in (1, 2) if root.findall(f"size{number}/outline")]
    if dataset is None and len(available) > 1:
        raise ValueError("The CSD XML contains two populations. Select raw dataset 1 or 2 explicitly.")
    if not available or (dataset is not None and dataset not in available):
        raise ValueError("The selected CSD dataset has no individual raw outlines.")
    number = available[0] if dataset is None else dataset
    section = root.find(f"size{number}")
    sample = root.find("sample_data")
    if sample is None:
        sample = ET.Element("sample_data")
    data_type = section.find("data_type")
    if data_type is not None:
        axes = re.sub(r"[^a-z]", "", _xml_text(data_type, "col1").casefold()), re.sub(
            r"[^a-z]", "", _xml_text(data_type, "col2").casefold()
        )
        if axes[0] not in ("ellmajor", "ellipsemajor", "major") or axes[1] not in (
            "ellminor", "ellipseminor", "minor",
        ):
            raise ValueError("CSD input expects fitted ellipse axes (Ell_Major/Ell_Minor), not other caliper measurements.")
    notes = [" ".join(entry.itertext()).strip() for entry in root.findall("notes/li")]
    declared = [_xml_text(section, "unit"), _xml_text(sample, "unit"), _xml_text(root, "unit")]
    for line in notes:
        match = re.match(r"units?\s+(?:are\s+)?in\s+(.+?)\.?$", line, re.I)
        if match:
            declared.append(match.group(1))
    length_unit = _length_unit(unit, declared)
    factor = _LENGTH_TO_MM[length_unit]
    area_text = _xml_text(section, "area")
    if effective_area is None and not area_text:
        raise ValueError("The raw CSD dataset has no measured area. Supply its effective ROI area.")
    analyzed_area = _area_mm2(
        effective_area if effective_area is not None else area_text, area_unit or length_unit,
    )
    warnings = []
    note_text = " ".join(notes).casefold()
    if effective_area is None and "area estimated from dimensions" in note_text:
        warnings.append("Legacy macro used rectangular image dimensions for the effective area. Confirm this against the ROI.")
    if "shape is an estimate" in note_text:
        warnings.append("Legacy macro shape axes were estimates; confirm them before using them as model parameters.")
    if len(available) > 1:
        warnings.append(f"Only raw dataset {number} of the two CSD datasets was imported.")
    pixels = None
    for line in notes:
        match = re.match(r"pixel size\s*=\s*([\d.eE+-]+)\s+(.+?)\.?$", line, re.I)
        if match:
            try:
                pixel = _positive(match.group(1), "Pixel size") * _LENGTH_TO_MM[_unit(match.group(2))]
                pixels = (pixel, pixel)
            except ValueError:
                warnings.append("Ignored invalid legacy pixel size metadata.")
            break
    shape, roundness = _xml_shape(sample, warnings)
    grains = []
    for index, outline in enumerate(section.findall("outline"), 1):
        identifier = _xml_text(outline, "id") or f"G{index}"
        major = _xml_text(outline, "col1") or _xml_text(outline, "major")
        minor = _xml_text(outline, "col2") or _xml_text(outline, "minor")
        area = _xml_text(outline, "col3") or _xml_text(outline, "area")
        if area and re.fullmatch(r"\+?0+(?:\.0+)?", area):
            area = ""
        grains.append(_record(identifier, major, minor, area, factor))
    return CSDInput(
        tuple(grains), analyzed_area, _xml_text(sample, "name") or path.stem, str(path), tuple(warnings),
        shape, roundness, _xml_text(sample, "fabric") or None, _xml_text(sample, "orientation") or None, pixels,
    )


def _read_mask(path: Path | str) -> np.ndarray:
    with Image.open(path) as image:
        if getattr(image, "n_frames", 1) != 1:
            raise ValueError("Select one 2D mask image. Export the slice from a multi-frame file first.")
        array = np.asarray(ImageOps.exif_transpose(image))
    if array.ndim != 2 or array.dtype.kind not in "bui" or (array.dtype.kind == "i" and array.min() < 0):
        raise ValueError("Use a single-channel integer or indexed-color mask with nonnegative pixel labels.")
    return array


def _binary_mask(values: np.ndarray, *, invert: bool = False) -> np.ndarray:
    highest = values.max()
    if np.any((values != 0) & (values != highest)):
        raise ValueError("A binary mask must contain two levels with zero background. Use labelled mode for grain IDs.")
    foreground = values != 0
    return ~foreground if invert else foreground


def _label_spans(values: np.ndarray) -> dict[int, list[tuple[int, int, int]]]:
    labels: dict[int, list[tuple[int, int, int]]] = {}
    width = values.shape[1]
    for y, row in enumerate(values):
        boundaries = (np.flatnonzero(row[1:] != row[:-1]) + 1).tolist()
        for start, stop in zip([0, *boundaries], [*boundaries, width]):
            label = int(row[start])
            if label:
                labels.setdefault(label, []).append((y, start, stop))
    return labels


def _footprint(spans: list[tuple[int, int, int]]) -> tuple[np.ndarray, int, int]:
    y = spans[0][0]
    x = min(start for _, start, _ in spans)
    width = max(stop for _, _, stop in spans) - x
    shape = np.zeros((spans[-1][0] - y + 1, width), dtype=np.bool_)
    for row, start, stop in spans:
        shape[row - y, start - x:stop - x] = True
    return shape, x, y


def load_mask(
    path: Path | str, *, calibration: Calibration, roi_path: Path | str | None = None,
    effective_area: float | None = None, area_unit: str | None = None, labelled: bool = False,
    whole_frame: bool = False, invert: bool = False,
) -> CSDInput:
    """Measure a binary or labelled particle image at its full pixel resolution."""
    path = Path(path)
    if calibration is None:
        raise ValueError("Supply the physical pixel spacing and unit for the grain mask.")
    unit = _unit(calibration.unit)
    factor = _LENGTH_TO_MM[unit]
    scale_x = _positive(calibration.x_per_pixel * factor, "X pixel spacing in mm")
    scale_y = _positive(calibration.y_per_pixel * factor, "Y pixel spacing in mm")
    pixel_area = scale_x * scale_y
    if roi_path is None and effective_area is None and not whole_frame:
        raise ValueError("Supply an ROI mask or effective area, or explicitly confirm the whole frame is measured.")
    if labelled and invert:
        raise ValueError("Labelled masks use zero background. Invert polarity is only available for binary masks.")
    values = _read_mask(path)
    if roi_path is None:
        valid = np.ones(values.shape, dtype=np.bool_)
    else:
        roi = _read_mask(roi_path)
        if roi.shape != values.shape:
            raise ValueError("The ROI mask dimensions must match the grain mask dimensions.")
        valid = _binary_mask(roi)
    valid_area = _positive(int(np.count_nonzero(valid)) * pixel_area, "Measured ROI area")
    warnings = []
    if effective_area is not None:
        analyzed_area = _area_mm2(effective_area, area_unit or unit)
        if (roi_path is not None or whole_frame) and not math.isclose(
            analyzed_area, valid_area, rel_tol=0.001, abs_tol=pixel_area,
        ):
            raise ValueError("The stated area disagrees with the calibrated ROI area. Check the units and pixel spacing.")
        if analyzed_area > valid_area and not math.isclose(analyzed_area, valid_area, rel_tol=0.001):
            raise ValueError("The effective area exceeds the calibrated frame area. Check the units and pixel spacing.")
        if roi_path is None and not whole_frame:
            warnings.append("The supplied effective area controls normalization; only frame-edge exclusions are known.")
    else:
        analyzed_area = valid_area

    if labelled:
        components = ((str(label), spans) for label, spans in _label_spans(values).items())
    else:
        components = ((f"G{index}", spans) for index, (_, spans) in enumerate(
            _component_spans(_binary_mask(values, invert=invert)), 1,
        ))

    grains: list[SizeRecord] = []
    excluded: Counter[str] = Counter()
    for identifier, spans in components:
        footprint, x, y = _footprint(spans)
        clipped = footprint & valid[y:y + footprint.shape[0], x:x + footprint.shape[1]]
        count = int(np.count_nonzero(clipped))
        if not count:
            excluded["outside"] += 1
        elif count < int(np.count_nonzero(footprint)) or _touches_roi_boundary(clipped, x, y, valid):
            excluded["edge"] += 1
        else:
            measured = _measure(identifier, clipped, x, y, count, scale_x, scale_y, False)
            grains.append(SizeRecord(measured.grain_id, measured.major, measured.minor, measured.area))
    grain_area = sum(grain.area_mm2 for grain in grains)
    if grain_area > analyzed_area and not math.isclose(grain_area, analyzed_area, rel_tol=0.001):
        raise ValueError("Grain area exceeds the supplied effective area. Check the ROI and area unit.")
    return CSDInput(
        tuple(grains), analyzed_area, path.stem, str(path), (*warnings, *_warn_excluded(excluded)),
        pixel_size_mm=(scale_x, scale_y),
    )
