"""Column mapping, area and unit controls for a selected particle table."""

from dataclasses import replace
from itertools import islice

from PySide6.QtCore import QSignalBlocker, Signal
from PySide6.QtWidgets import (
    QComboBox, QGridLayout, QHBoxLayout, QLineEdit, QPushButton, QSizePolicy, QSpinBox,
    QVBoxLayout, QWidget,
)

from .result_view import caption, table
from .table_input import UNITS, cell, detect, header_info, unit_text


def combo(entries=()):
    item = QComboBox()
    item.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
    item.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
    for name, code in entries:
        item.addItem(name, code)
    return item


def spin(start, end, value, special=""):
    item = QSpinBox(minimum=start, maximum=end, value=value, specialValueText=special)
    item.setKeyboardTracking(False)
    return item


def _letter(index):
    name = ""
    while index >= 0:
        index, remainder = divmod(index, 26)
        name = chr(65+remainder) + name
        index -= 1
    return name


def _select(widget, value):
    widget.setCurrentIndex(max(0, widget.findData(value)))


class ColumnEditor(QWidget):
    changed = Signal(object)
    copy_requested = Signal()

    def __init__(self):
        super().__init__()
        self._active = False
        self.source = self.mapping = self.raw = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(2, 4, 2, 0)
        layout.setSpacing(8)
        title = QHBoxLayout()
        self.name = caption("", "fileTitle")
        self.name.setWordWrap(False)
        self.name.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        title.addWidget(self.name, 1)
        title.addWidget(caption("表头行"))
        self.header = spin(0, 1, 1, "无")
        self.header.setToolTip("表头所在的原始行号。无表头请设为 0。")
        self.header.setMinimumWidth(65)
        title.addWidget(self.header)
        title.addWidget(caption("视野编号"))
        self.field = QLineEdit(maxLength=64)
        self.field.setMaximumWidth(100)
        self.field.setToolTip("同一视野拆出的几张表，请填相同编号，合并时只计一次面积。")
        title.addWidget(self.field)
        self.detect_button = QPushButton("重新识别")
        self.detect_button.clicked.connect(self._detect)
        title.addWidget(self.detect_button)
        self.copy = QPushButton("应用到同列名表")
        self.copy.setToolTip("复制到勾选的相同表头和列顺序的表。保留各自的视野编号与有效面积。")
        self.copy.clicked.connect(self.copy_requested)
        title.addWidget(self.copy)
        layout.addLayout(title)
        grid = QGridLayout()
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(5)
        self.kind = combo((("长轴和短轴", "axes"), ("单列粒径", "size"), ("截面积换算等效直径", "section"),
                           ("已有 CSD 分箱表", "curve")))
        self.value, self.minor, self.identifier, self.status, self.units = [combo() for _ in range(5)]
        self.unit = combo([("按表内单位", "")] + [(unit_text(u), u) for u in UNITS])
        self.pixel = QLineEdit(placeholderText="未标定可留空")
        self.pixel.setToolTip("仅用于等比例像素。横纵像素不等时，请先在测量软件中标定。")
        self.columns = (self.value, self.minor, self.identifier, self.status, self.units)
        fields = (("测量类型", self.kind), ("长轴列", self.value), ("短轴列", self.minor), ("长度单位", self.unit),
                  ("颗粒编号列", self.identifier), ("纳入状态列", self.status),
                  ("表内单位列", self.units), ("每像素长度 (µm)", self.pixel))
        for i, (name, widget) in enumerate(fields):
            label = caption(name, "smallTitle")
            if widget is self.value:
                self.value_label = label
            if widget is self.minor:
                self.minor_label = label
            if widget is self.unit:
                self.unit_label = label
            widget.setAccessibleName(name)
            row, col = divmod(i, 4)
            grid.addWidget(label, row*2, col)
            grid.addWidget(widget, row*2+1, col)
            grid.setColumnStretch(col, 1)
        layout.addLayout(grid)
        area_row = QHBoxLayout()
        area_row.addWidget(caption("有效分析面积", "fileTitle"))
        self.area = QLineEdit(placeholderText="仅作二维图可留空")
        self.area.setMaximumWidth(180)
        self.area.setAccessibleName("有效分析面积")
        self.area.setToolTip("视野中实际用于统计的面积。请勿填入单颗面积或颗粒面积之和。")
        self.area_unit = combo([(unit_text(u)+"²", u) for u in UNITS])
        self.area_unit.setFixedWidth(84)
        self.area_unit.setAccessibleName("有效面积单位")
        self.area_note = caption("")
        area_row.addWidget(self.area)
        area_row.addWidget(self.area_unit)
        area_row.addWidget(self.area_note, 1)
        layout.addLayout(area_row)
        self.preview_title = caption("", "smallTitle")
        layout.addWidget(self.preview_title)
        self.preview_layout = QVBoxLayout()
        layout.addLayout(self.preview_layout, 1)
        self.hint = caption("")
        layout.addWidget(self.hint)
        self.header.valueChanged.connect(self._change_header)
        self.kind.currentIndexChanged.connect(self._change_kind)
        for w in (*self.columns, self.area_unit, self.unit):
            w.currentIndexChanged.connect(self._edited)
        for w in (self.pixel, self.field, self.area):
            w.textChanged.connect(self._edited)

    def load(self, source, mapping):
        self._active = False
        self.source, self.mapping = source, mapping
        self.name.setText(source.name)
        self.name.setToolTip(str(source.path or source.name))
        self.header.setMaximum(source.rows[-1][0])
        self.header.setValue(mapping.header)
        self.field.setText(mapping.field)
        _select(self.kind, mapping.kind)
        labels = source.headers(mapping.header)
        for w, index in zip(self.columns, (mapping.value, mapping.minor, mapping.identifier, mapping.status, mapping.units)):
            w.clear()
            w.addItem("请选择列" if w in (self.value, self.minor) else "不使用", -1)
            for i, text in enumerate(labels):
                w.addItem(f"{_letter(i)}   {text or '无标题'}", i)
            _select(w, index)
        _select(self.unit, mapping.unit)
        self.pixel.setText(mapping.pixel_um)
        self.area.setText(mapping.area)
        _select(self.area_unit, mapping.area_unit)
        self._active = True
        self._present()
        self._preview(labels)

    def _discard_preview(self):
        if self.raw is not None:
            self.preview_layout.removeWidget(self.raw)
            self.raw.hide()
            self.raw.deleteLater()
            self.raw = None

    def clear(self):
        self._active = False
        self._discard_preview()
        self.source = self.mapping = None
        self.name.clear()
        self.name.setToolTip("")
        for w in self.columns:
            w.clear()

    def _preview(self, headers):
        self._discard_preview()
        rows = list(islice(((n, cells) for n, cells in self.source.rows if n > self.mapping.header), 50))
        self.preview_title.setText(f"原表预览    前 {len(rows)} 行    ·    保留原表行号")
        labels = ["原表行"] + [f"{_letter(i)}   {name or '无标题'}" for i, name in enumerate(headers)]
        self.raw = table(labels, ((line, *(cell(cells, i) for i in range(len(headers)))) for line, cells in rows))
        self.raw.verticalHeader().hide()
        self.raw.setColumnWidth(0, 65)
        for c in range(1, self.raw.model().columnCount()):
            if self.raw.columnWidth(c) > 245:
                self.raw.setColumnWidth(c, 245)
        self.preview_layout.addWidget(self.raw)

    def _detect(self):
        self._change_header(None)

    def _change_header(self, line):
        if self._active:
            try:
                new = detect(self.source, self.field.text(), line)
            except ValueError as exc:
                # Keep the last valid mapping and its preview in sync with the spin box.
                with QSignalBlocker(self.header):
                    self.header.setValue(self.mapping.header)
                self.hint.setText(str(exc))
                return
            self.load(self.source, new)
            self.changed.emit(new)

    def _change_kind(self):
        if not self._active:
            return
        labels = self.source.headers(self.header.value())
        kind = self.kind.currentData()
        target = {"axes": "major", "curve": "midpoint"}.get(kind, kind)
        i = next((i for i, s in enumerate(labels) if header_info(s)[0] == target), -1)
        if i >= 0:
            _select(self.value, i)
        if kind in ("axes", "curve"):
            target = "minor" if kind == "axes" else "log_density"
            j = next((i for i, s in enumerate(labels) if header_info(s)[0] == target), -1)
            _select(self.minor, j)
        self._edited()

    def _edited(self):
        if not self._active:
            return
        m = self.mapping
        new = replace(m, value=self.value.currentData(), minor=self.minor.currentData(), kind=self.kind.currentData(),
                      identifier=self.identifier.currentData(), status=self.status.currentData(),
                      units=self.units.currentData(), unit=self.unit.currentData(),
                      field=self.field.text(), pixel_um=self.pixel.text(), area=self.area.text(),
                      area_unit=self.area_unit.currentData())
        if m.area != new.area or m.area_unit != new.area_unit:
            new = replace(new, area_source="")
        if m.value != new.value:
            title = cell(self.source.headers(m.header), new.value)
            u = header_info(title)[1]
            if u:
                self._active = False
                _select(self.unit, u)
                self._active = True
                new = replace(new, unit=u)
        self.mapping = new
        self._present()
        self.changed.emit(new)

    def _present(self):
        m = self.mapping
        curve = m.kind == "curve"
        self.value_label.setText({"axes": "长轴列", "size": "粒径列", "section": "颗粒面积列",
                                  "curve": "粒级中点列"}[m.kind])
        self.value.setAccessibleName(self.value_label.text())
        self.minor_label.setText("ln(nV) 列" if curve else "短轴列")
        self.minor.setAccessibleName(self.minor_label.text())
        self.minor.setEnabled(m.kind in ("axes", "curve"))
        for w in (self.identifier, self.status, self.units):
            w.setEnabled(not curve)
        self.unit_label.setText("面积单位的长度基准" if m.kind == "section" else "长度单位")
        self.pixel.setEnabled(not curve and (m.unit == "px" or m.area_unit == "px" or (not m.unit and m.units >= 0)))
        area_hint = "按单个视野填写，不能用颗粒面积之和。"
        if m.area_source:
            area_hint = ("取自 " if m.area else "") + m.area_source
        self.area_note.setText("直接读取分箱值，无需输入面积。" if curve else area_hint)
        if curve:
            text = "横轴单位只用于标注，纵轴沿用原表的自然对数值。叠加前请核对各表的粒径和密度单位。"
        elif m.value < 0 or (m.kind == "axes" and m.minor < 0):
            text = "请在上方选择测量列。表头位置有误可修改行号，没有表头时填 0。"
        elif not m.unit and m.units < 0:
            text = "未识别单位，可按原表数值画单表二维图。合并或计算 CSD 前请补充单位。"
        elif m.kind == "section":
            text = "按面积 A 换算等效圆直径 2√(A/π)。例如输入 µm²，长度基准就选 µm。"
        elif m.kind == "size":
            text = "单列可作二维图。合并多张表时，请确保粒径的定义一致。"
        elif m.status < 0:
            text = "没有选状态列，所有有效行均按完整颗粒处理。请先核对触边颗粒。"
        else:
            text = "完整颗粒纳入计算。触边、待复核、区外及其他排除记录可在数据明细中查看。"
        self.hint.setText(text)
