"""Combine complete sections from independent measurements with explicit field areas."""

from __future__ import annotations

from dataclasses import dataclass
import math

import numpy as np

from .csd import calculate_csd
from .csd_inputs import CSDInput, SizeRecord, _LENGTH_TO_MM
from .table_input import Mapping, RawTable, cell, header_info, number, unit_key, unit_text


@dataclass(frozen=True)
class Options:
    area_mode: str = "fields"   # fields: one area per field ID, shared: one field, total: known union
    total_mm2: float | None = None
    display_unit: str = "um"
    minor: bool = False
    intervals: int = 0
    bins: int = 4
    edges: tuple[float, ...] = ()
    axes: tuple[float, ...] = ()
    skip_errors: bool = False


@dataclass(frozen=True, slots=True)
class Particle:
    source: int
    row: int
    identifier: str
    value: float               # mm for physical inputs, otherwise px or unscaled values
    minor: float | None


@dataclass(frozen=True, slots=True)
class Exclusion:
    source: int
    row: int
    identifier: str
    reason: str
    invalid: bool = False


class InvalidMeasurements(ValueError):
    def __init__(self, issues):
        self.issues = issues
        count = sum(p.invalid for p in issues)
        super().__init__(f"发现 {count:,} 行异常。请核对列与单位，或勾选「跳过异常行并记录」后重算。")


@dataclass(frozen=True)
class Source:
    table: RawTable
    mapping: Mapping
    area_mm2: float | None
    field: str
    count: int


@dataclass(frozen=True)
class Distribution:
    name: str
    count: int
    minimum: float
    p10: float
    p50: float
    p90: float
    maximum: float
    mean: float
    steps: tuple[tuple[float, int], ...]  # each distinct value and cumulative count


@dataclass(frozen=True)
class Report:
    sources: tuple[Source, ...]
    options: Options
    unit: str
    metric: str
    area_mm2: float | None
    grains: tuple[Particle, ...]
    omitted: tuple[Exclusion, ...]
    distributions: tuple[Distribution, ...]
    histogram: tuple[tuple[float, float, int], ...]
    csd_rows: list
    metadata: dict
    unavailable: str
    field_curves: tuple = ()

    @property
    def total(self):
        return self.distributions[0]

    @property
    def multiplier(self):
        return 1 / _LENGTH_TO_MM.get(self.unit, 1)

    @property
    def length_label(self):
        return unit_text(self.unit)


_COMPLETE = {"complete", "included", "valid", "完整", "纳入", "有效", "已确认"}
_OMIT = {
    "edge": "触边", "border": "触边", "触边": "触边", "接触边界": "触边",
    "pending": "待复核", "待复核": "待复核", "outside": "区外", "区外": "区外",
    "empty": "空轮廓", "空轮廓": "空轮廓", "excluded": "已排除", "排除": "已排除", "已排除": "已排除",
}


def _check_columns(table, m):
    headings = table.headers(m.header)
    if not headings:
        raise ValueError("请指定有内容的表头行。无表头时填 0。")
    if m.kind not in {"size", "section", "axes"}:
        raise ValueError("未知测量类型。")
    columns = [m.value] + ([m.minor] if m.kind == "axes" else [])
    columns.extend(i for i in (m.identifier, m.status, m.units) if i >= 0)
    if any(not 0 <= col < len(headings) for col in columns):
        raise ValueError("请选择长轴和短轴列，或改为单列粒径。")
    if len(columns) != len(set(columns)):
        raise ValueError("每个字段应选择不同的数据列。")
    axes = [headings[m.value]] + ([headings[m.minor]] if m.kind == "axes" else [])
    labels = [header_info(h) for h in axes]
    if any(key == "roi" or (key == "section" and m.kind != "section") for key, _ in labels):
        raise ValueError("请选择长度列。按颗粒面积换算时，请选择「截面积换算等效直径」。")
    if m.kind == "section" and labels[0][0] in {"major", "minor", "size"}:
        raise ValueError("请为等效直径选择颗粒截面积列。")
    if m.kind == "axes" and any(key == "size" for key, _ in labels):
        raise ValueError("单列粒径不能当作拟合椭圆的长短轴。")
    units = {u for _, u in labels if u}
    if m.unit:
        units.add(unit_key(m.unit))
    if len(units) > 1:
        raise ValueError("所选单位与表头冲突，或长短轴单位不一致。请核对。")
    return next(iter(units), "")


def _length_factor(unit, pixel_um):
    if unit == "px" and pixel_um is not None:
        return "mm", pixel_um * .001
    if unit in _LENGTH_TO_MM:
        return "mm", _LENGTH_TO_MM[unit]
    return unit, 1.


def _field_area(m, pixel_um):
    if not m.area.strip():
        return None
    mode, factor = _length_factor(unit_key(m.area_unit), pixel_um)
    if mode != "mm":
        return None
    area = number(m.area) * factor * factor
    if not math.isfinite(area) or area <= 0:
        raise ValueError("有效分析面积超出数值范围。")
    return area


def _measurement(value, label, comma):
    try:
        return number(value, comma)
    except ValueError as exc:
        raise ValueError(f"{label}{exc}") from None


def _read_rows(table, m, source, field, existing, skip_area):
    declared = _check_columns(table, m)
    try:
        pixel_um = number(m.pixel_um) if m.pixel_um.strip() and (declared == "px" or m.area_unit == "px"
                                                            or (not declared and m.units >= 0)) else None
    except ValueError as exc:
        raise ValueError(f"每像素长度{exc}") from None
    try:
        area = None if skip_area else _field_area(m, pixel_um)
    except ValueError as exc:
        raise ValueError(f"有效分析面积{exc}") from None
    records, omitted, scales = [], [], set()
    has_minor = m.kind == "axes"
    for row, cells in table.rows:
        if row <= m.header:
            continue
        key = cell(cells, m.identifier)
        status = cell(cells, m.status).casefold()
        a = cell(cells, m.value)
        b = cell(cells, m.minor) if has_minor else ""
        if not any((key, status, a, b)):
            # Blank measurement columns beside a formula or a histogram in a workbook.
            continue
        if status in _OMIT:
            omitted.append(Exclusion(source, row, key, _OMIT[status]))
            continue
        try:
            if m.status >= 0 and status not in _COMPLETE:
                raise ValueError(f"未知状态「{status or '空'}」")
            if key and (field, key) in existing:
                other, line = existing[field, key]
                raise ValueError(f"同视野编号重复，首次见表 {other} 第 {line} 行")
            unit = cell(cells, m.units)
            if unit:
                unit = unit_key(unit)
                if declared and unit != declared:
                    raise ValueError("行内单位与表头或所选单位冲突")
            elif m.units >= 0 and not declared:
                raise ValueError("缺少行内单位")
            mode, factor = _length_factor(unit or declared, pixel_um)
            value = _measurement(a, {"axes": "长轴", "size": "粒径", "section": "面积"}[m.kind], table.decimal_comma)
            if m.kind == "section":
                value = 2 * math.sqrt(value/math.pi)
            minor = _measurement(b, "短轴", table.decimal_comma) if has_minor else None
            if minor is not None and minor > value:
                raise ValueError("短轴大于长轴，请检查两列是否选反")
            if not math.isfinite(value * factor) or (minor or value)*factor <= 0:
                raise ValueError("换算后长度超出可用范围")
        except ValueError as exc:
            omitted.append(Exclusion(source, row, key, str(exc), True))
            continue
        if key:
            existing[field, key] = source, row
        scales.add(mode)
        records.append(Particle(source, row, key, value*factor, minor*factor if has_minor else None))
    return records, omitted, scales, area


def _effective_area(sources, options):
    if options.area_mode == "total":
        if options.total_mm2 is None or not math.isfinite(options.total_mm2) or options.total_mm2 <= 0:
            raise ValueError("请填写合并后的有效总面积（mm²）。")
        return options.total_mm2
    fields = {}
    for item in sources:
        old, new = fields.setdefault(item.field, None), item.area_mm2
        if old is not None and new is not None and not math.isclose(old, new, rel_tol=1e-8):
            raise ValueError(f"「{item.field}」的有效面积不一致。请核对单位和视野编号。")
        if new is not None:
            fields[item.field] = new
    if None in fields.values():
        return None
    return math.fsum(fields.values())


def _distribution(name, values):
    ordered = np.sort(np.asarray(values, dtype=float))
    p10, p50, p90 = np.percentile(ordered, [10, 50, 90], method="linear")
    x, counts = np.unique(ordered, return_counts=True)
    return Distribution(name, len(values), float(ordered[0]), float(p10), float(p50), float(p90),
                        float(ordered[-1]), float(ordered.mean()),
                        tuple(zip(x.tolist(), np.cumsum(counts).tolist())))


def _histogram(values, intervals):
    if type(intervals) is not int or not 0 <= intervals <= 80:
        raise ValueError("二维分箱数须为 1 到 80，或用 0 自动分箱。")
    low, high = min(values), max(values)
    bins = intervals or min(60, math.ceil(math.log2(len(values)))+1)
    if low == high:
        low, high, bins = low*.95, high*1.05, 1
    bounds = np.unique(np.linspace(low, high, bins+1))
    if len(bounds) < 2:
        raise ValueError("数值过小，无法绘制二维分布，请检查单位。")
    counts = np.histogram(values, bins=bounds)[0]
    return tuple((float(a), float(b), int(count)) for a, b, count in zip(bounds, bounds[1:], counts))


def _field_series(sources, particles, sections, meta, mode):
    """For independent areas, compare views with the same pooled shape and bin limits."""
    from .table_charts import MAX_COMPARE

    areas = {s.field: s.area_mm2 for s in sources if s.area_mm2 is not None}
    if mode != "fields" or not 2 <= len(areas) <= MAX_COMPARE:
        return ()
    buckets = {field: [] for field in areas}
    for p, section in zip(particles, sections):
        buckets[sources[p.source-1].field].append(section)
    edges = meta["bin_edges_mm"]
    curves = []
    for field, subset in buckets.items():
        if not any(edges[0] <= g.major_mm <= edges[-1] for g in subset):
            continue
        data = CSDInput(tuple(subset), areas[field], field, "measurement field")
        rows, _ = calculate_csd(data, shape=meta["model"]["shape"], edges=edges, bootstrap=0)
        points = tuple((r["midpoint_mm"], r["ln_population_density"], r["observed_count"],
                        r["population_density_per_mm4"], r["status"]) for r in rows)
        curves.append((field, points))
    return tuple(curves) if len(curves) > 1 else ()


def analyze(inputs, options=Options()):
    """Pool observations before binning and stereological correction, never already fitted curves."""
    if not inputs:
        raise ValueError("请至少勾选一张测量表。")
    if any(m.kind == "curve" for _, m in inputs):
        from .table_curves import imported_curves
        return imported_curves(inputs, skip_errors=options.skip_errors)
    if options.area_mode not in {"fields", "shared", "total"}:
        raise ValueError("请指定合并视野的方式。")
    sources, grains, issues = [], [], []
    existing, selected, scales, kinds = {}, set(), set(), set()
    for i, (table, mapping) in enumerate(inputs, 1):
        key = table.identity
        if key in selected:
            raise ValueError(f"「{table.name}」与另一张表内容完全相同，请只保留一份。")
        selected.add(key)
        field = "同一视野" if options.area_mode == "shared" else mapping.field.strip() or f"V{i:02}"
        try:
            records, omitted, modes, area = _read_rows(
                table, mapping, i, field, existing, options.area_mode == "total")
        except ValueError as exc:
            raise ValueError(f"表 {i}「{table.name}」{exc}") from exc
        sources.append(Source(table, mapping, area, field, len(records)))
        scales.update(modes)
        kinds.add("axes" if mapping.kind == "axes" else "size")
        grains.extend(records)
        issues.extend(omitted)
    if not options.skip_errors and any(x.invalid for x in issues):
        raise InvalidMeasurements(issues)
    for source in sources:
        if not source.count:
            raise ValueError(f"「{source.table.name}」没有可用颗粒。请检查列、状态和数据行，或取消勾选该表。")
    if len(kinds) > 1:
        raise ValueError("长短轴和单列粒径口径不同。合并作二维图前，请选择同一含义的单列尺寸。")
    if options.minor and "axes" not in kinds:
        raise ValueError("请先选择含长短轴的表，或将二维指标改为长轴 / 粒径。")
    if len(scales) != 1 or ("" in scales and len(sources) > 1):
        raise ValueError("合并需要统一量纲。请补齐每张表的长度单位，像素数据请填写每像素长度。")
    mode = scales.pop()
    if options.display_unit not in _LENGTH_TO_MM:
        raise ValueError("请指定二维图的显示单位。")
    output_unit = options.display_unit if mode == "mm" else mode
    multiplier = 1 / _LENGTH_TO_MM.get(output_unit, 1)
    metric = ("短轴" if options.minor else "长轴") if "axes" in kinds else (
        "等效直径" if all(s.mapping.kind == "section" for s in sources) else "粒径")
    area = _effective_area(sources, options)
    values = [(p.minor if options.minor else p.value) * multiplier for p in grains]
    if any(not 1e-100 < x < 1e100 for x in values):
        raise ValueError("长度超出绘图范围，请核对数值与单位。")
    histogram = _histogram(values, options.intervals)
    distributions = [_distribution("合并" if len(sources) > 1 else sources[0].table.name, values)]
    offset = 0
    if len(sources) > 1:
        for source in sources:
            end = offset + source.count
            distributions.append(_distribution(source.table.name, values[offset:end]))
            offset = end
    rows, meta, reasons = [], {}, []
    if "axes" not in kinds:
        reasons.append("计算三维 CSD 需提供每颗的长轴和短轴")
    if mode != "mm":
        reasons.append("请补充物理长度单位或像素标尺")
    if area is None:
        reasons.append("请补充各视野的有效分析面积或指定总面积")
    field_curves = ()
    if not reasons:
        sections = tuple(SizeRecord(f"T{g.source:03}-R{g.row}", g.value, g.minor) for g in grains)
        data = CSDInput(sections, area, "合并测量" if len(sources) > 1 else sources[0].table.name, "measurement tables")
        rows, meta = calculate_csd(data, shape=options.axes or "auto", edges=options.edges or None,
                                   bins_per_decade=options.bins)
        field_curves = _field_series(sources, grains, sections, meta, options.area_mode)
    return Report(tuple(sources), options, output_unit, metric, area, tuple(grains), tuple(issues),
                  tuple(distributions), histogram, rows, meta, "。".join(reasons), field_curves)
