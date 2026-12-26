"""Two-dimensional and CSD results for measurements, independent of any image project."""

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QPainter
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (
    QFrame, QHBoxLayout, QPlainTextEdit, QSizePolicy, QTabWidget, QVBoxLayout, QWidget,
)

from .result_view import add_csd, caption, fmt, page, table
from .table_charts import MAX_COMPARE
from .table_input import unit_text


class Figure(QWidget):
    def __init__(self, data):
        super().__init__()
        self.renderer = QSvgRenderer(data, self)
        self.setMinimumHeight(150)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), Qt.GlobalColor.white)
        rect = self.renderer.viewBoxF().size().scaled(self.size(), Qt.AspectRatioMode.KeepAspectRatio)
        box = QRectF(0, 0, rect.width(), rect.height())
        box.moveCenter(QRectF(self.rect()).center())
        self.renderer.render(painter, box)


def omissions(inputs, rows):
    names = [item[0].name for item in inputs]
    return table(("来源", "原表行", "原编号", "类型", "排除原因"), rows,
                 row_values=lambda x: (names[x.source-1], x.row, x.identifier,
                                       "异常" if x.invalid else "状态排除", x.reason))


def _statistics(r):
    return table(("来源", "颗数", "最小", "D10", "D50", "D90", "最大", "平均"),
                 ((s.name, s.count, s.minimum, s.p10, s.p50, s.p90, s.maximum, s.mean)
                  for s in r.distributions))


def _details(tabs, r):
    details = QTabWidget()
    page(tabs, "数据明细").addWidget(details)
    frequency = page(details, "粒度统计")
    frequency.addWidget(caption(f"按颗数统计二维{r.metric}，单位为 {r.length_label}。D10、D50、D90 为线性插值分位数。"))
    frequency.addWidget(_statistics(r))
    frequency.addWidget(caption("二维分箱包含下限，最后一档也包含上限。", "fileTitle"))
    frequency.addWidget(table(("粒级下限", "粒级上限", "颗数", "频率 %"),
                              ((a, b, n, n*100/r.total.count) for a, b, n in r.histogram), stretch=True))
    source = page(details, "来源与面积")
    source.addWidget(caption("同一视野的有效面积只计一次。指定总面积时，单表面积不参与计算。"))
    source.addWidget(table(("来源序号", "文件或工作表", "视野编号", "纳入颗粒", "有效面积 mm²"),
                           ((i, s.table.name, s.field, s.count, s.area_mm2) for i, s in enumerate(r.sources, 1))))
    raw = page(details, "合并明细")
    axes = r.grains[0].minor is not None
    raw.addWidget(caption(f"长度单位为 {r.length_label}。原表行号用于追溯数据，表序号见「来源与面积」。"))
    heading = ("长轴", "短轴") if axes else (r.metric,)
    multiplier = r.multiplier
    raw.addWidget(table(("表序号", "原表行", "原编号", *heading), r.grains,
                        row_values=lambda p: (p.source, p.row, p.identifier, p.value*multiplier,
                                              *((p.minor*multiplier,) if axes else ()))))
    excluded = page(details, f"排除记录 ({len(r.omitted):,})")
    excluded.addWidget(omissions([(s.table, s.mapping) for s in r.sources], r.omitted))
    notes = page(details, "计算说明")
    lines = ["二维分布按每颗截面计数。累计曲线表示不大于横轴数值的颗数占比。",
             "分表曲线的分母为各表纳入数。合并分布由逐颗数据重新计算。",
             "若来源表未标注触边状态，软件按用户提供的纳入范围计算。"]
    if len(r.sources) > MAX_COMPARE:
        lines.append(f"分表对比图一次最多展示 {MAX_COMPARE} 张表。请勾选部分来源后重算。")
    if r.csd_rows:
        shape = r.metadata["model"]["shape"]
        lines.extend(["", "三维 CSD 以全部已纳入截面为同一总体，使用完整长短轴及有效分析总面积。",
                      "短轴 ∶ 中轴 ∶ 长轴   " + " ∶ ".join(fmt(x) for x in shape),
                      *r.metadata["warnings"]])
    else:
        lines.append(r.unavailable)
    notes.addWidget(QPlainTextEdit("\n\n".join(lines), readOnly=True))


class TableResults(QWidget):
    def __init__(self, result, charts):
        super().__init__()
        r = result
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 4, 0, 0)
        bar = QHBoxLayout()
        for label, value in (
            ("纳入颗数", f"{r.total.count:,}"),
            *((f"D{q}  ({r.length_label})", fmt(getattr(r.total, f"p{q}"), 6)) for q in (10, 50, 90)),
            ("有效面积  (mm²)", fmt(r.area_mm2, 6)),
        ):
            box = QFrame(objectName="metric")
            column = QVBoxLayout(box)
            column.setContentsMargins(10, 6, 7, 6)
            column.setSpacing(2)
            column.addWidget(caption(label, "metricLabel"))
            v = caption(value, "metricValue")
            v.setWordWrap(False)
            v.setMinimumWidth(0)
            v.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
            v.setToolTip(value)
            column.addWidget(v)
            bar.addWidget(box, 1)
        layout.addLayout(bar)
        if r.unavailable:
            layout.addWidget(caption("当前仅绘制二维分布。"+r.unavailable+"。", "attention"))
        else:
            axes = " ∶ ".join(fmt(x, 4) for x in r.metadata["model"]["shape"])
            mode = "指定" if r.options.axes else "拟合"
            layout.addWidget(caption(f"二维统计取{r.metric}。CSD 入档 {r.metadata['included_count']:,} 颗，"
                                     f"{mode}轴比 S ∶ I ∶ L = {axes}。详见「数据明细」中的计算说明。"))
        self.tabs = QTabWidget()
        layout.addWidget(self.tabs, 1)
        titles = {"histogram": "频率直方图", "cumulative": "累计曲线", "comparison": "分表对比"}
        for key, title in titles.items():
            if key in charts:
                page(self.tabs, title).addWidget(Figure(charts[key]))
        if r.csd_rows:
            add_csd(self.tabs, r.csd_rows, r.metadata)
        if r.field_curves:
            fields = page(self.tabs, "视野 CSD")
            fields.addWidget(Figure(charts["by_field"]))
            fields.addWidget(caption("各视野共用合并结果的晶形与分档，按各自有效面积独立校正。只显示有入档颗粒的视野。"))
        _details(self.tabs, r)


class CurveResults(QWidget):
    def __init__(self, result, charts):
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 4, 0, 0)
        layout.addWidget(caption("已分箱数据按粒级中点排序，沿用原表对数值。空值和 Over 对应的点留空。", "fileTitle"))
        self.tabs = QTabWidget()
        layout.addWidget(self.tabs, 1)
        page(self.tabs, "CSD 曲线").addWidget(Figure(charts["curves"]))
        values = page(self.tabs, "原表明细")
        values.addWidget(table(("来源", "原表行", f"粒级中点 ({unit_text(result.unit)})", "ln(nV)", "原表值"),
                               ((name, row, x, y, raw) for name, points in result.curves for x, y, row, raw in points)))
        page(self.tabs, "断点与排除记录").addWidget(omissions([(s.table, s.mapping) for s in result.sources], result.omitted))
