"""Compare precomputed log-density series without treating bins as measured grains."""

from __future__ import annotations

from dataclasses import dataclass
import math

from .table_analysis import Exclusion, InvalidMeasurements, Source
from .table_charts import MAX_COMPARE
from .table_input import cell, header_info, number

_GAPS = {"", "over", "overcorrected", "#n/a", "na", "n/a", "-", "—", "空档", "校正置零"}


@dataclass(frozen=True)
class CurveData:
    sources: tuple[Source, ...]
    unit: str
    curves: tuple
    omitted: tuple[Exclusion, ...]


def imported_curves(inputs, *, skip_errors=False):
    if len(inputs) > MAX_COMPARE:
        raise ValueError(f"一次最多叠加 {MAX_COMPARE} 张 CSD 分箱表。请减少勾选数量。")
    curves, problems, sources = [], [], []
    units, seen = set(), set()
    for i, (tab, m) in enumerate(inputs, 1):
        if m.kind != "curve":
            raise ValueError("已分箱 CSD 与逐颗测量的计算方式不同。请只勾选同一种数据。")
        if tab.identity in seen:
            raise ValueError("同一张 CSD 分箱表不能重复导入。")
        seen.add(tab.identity)
        labels = tab.headers(m.header)
        if (m.value == m.minor or not 0 <= m.value < len(labels) or not 0 <= m.minor < len(labels)):
            raise ValueError(f"表 {i} 请选择不同的粒级中点列和 ln(nV) 列。")
        unit = header_info(labels[m.value])[1]
        if m.unit and unit and unit != m.unit:
            raise ValueError(f"表 {i} 的粒径单位与表头不符。")
        units.add(unit or m.unit)
        data = {}
        for row, cells in tab.rows:
            if row <= m.header:
                continue
            a, b = cell(cells, m.value), cell(cells, m.minor)
            if not a and not b:
                continue
            try:
                x = number(a, tab.decimal_comma)
            except ValueError:
                problems.append(Exclusion(i, row, "", "粒级中点应为正数", True))
                continue
            if not 1e-100 < x < 1e100:
                problems.append(Exclusion(i, row, "", "粒级中点超出绘图范围", True))
                continue
            if x in data:
                problems.append(Exclusion(i, row, "", "同一曲线内粒级中点重复", True))
                continue
            # A missing or overcorrected bin must leave a break in the line, never y=0.
            y = None
            if b.casefold() in _GAPS:
                problems.append(Exclusion(i, row, "", f"曲线断点（{b or '空值'}）"))
            else:
                try:
                    text = b.replace("−", "-")
                    v = float(text.replace(",", ".") if tab.decimal_comma else text)
                    if not math.isfinite(v) or abs(v) > 1e100:
                        raise ValueError
                    y = v
                except ValueError:
                    problems.append(Exclusion(i, row, "", "ln(nV) 不是有限数值", True))
            data[x] = (y, row, b)
        if len(data) > 10000:
            raise ValueError("单条 CSD 曲线超过一万个粒级。请检查是否误选了逐颗数据。")
        ordered = tuple((x, *values) for x, values in sorted(data.items()))
        curves.append((tab.name, ordered))
        sources.append(Source(tab, m, None, "", sum(p[1] is not None for p in ordered)))
    if problems and not skip_errors and any(p.invalid for p in problems):
        raise InvalidMeasurements(problems)
    if len(units) != 1 or (len(sources) > 1 and "" in units):
        raise ValueError("叠加前请确认所有曲线的粒径单位一致。分箱表不自动换算对数密度的单位。")
    for s in sources:
        if not s.count:
            raise ValueError(f"「{s.table.name}」没有可用的粒级中点与 ln(nV) 值。")
    return CurveData(tuple(sources), units.pop(), tuple(curves), tuple(problems))
