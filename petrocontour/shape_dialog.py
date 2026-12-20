"""Prepare disjoint populations for one CSD calculation without reclassifying grains."""

from collections import Counter
from dataclasses import replace

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QHBoxLayout, QHeaderView, QLabel, QLineEdit,
    QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout,
)

from .analysis_session import scoped_grains
from .guides import guide_button
from .shape_groups import ShapeGroup, checked_axes, checked_groups, mean_grays, partition_shapes
from .window_frame import SurfaceDialog, WindowBar
from .workbench import run_task


PRESETS = (
    ("球形", (1, 1, 1)), ("斜长石 · 玄武岩示例", (1, 2.8, 4)),
    ("斜长石 · 层状侵入体示例", (1, 1.5, 3)), ("橄榄石 · 示例", (1, 1.5, 2.5)),
    ("石英 · 示例", (6, 7, 9)), ("碱性长石 · 示例", (1, 3, 4)),
)


def parse_axes(text):
    try:
        parts = text.translate(str.maketrans("：,，∶", "::::")).split(":")
        return checked_axes(tuple(float(v) for v in parts))
    except ValueError as error:
        raise ValueError("请输入短轴 ≤ 中轴 ≤ 长轴的三个正数，例如 1 : 2 : 4，长短比不超过 100。") from error


def _label(text, style="subtle"):
    item = QLabel(text, objectName=style, wordWrap=True)
    item.setTextFormat(Qt.TextFormat.PlainText)
    return item


class ShapeGroupDialog(SurfaceDialog):
    def __init__(self, parent, owner, options, *, use_selection=False):
        super().__init__(parent)
        self.setWindowTitle("分组设置三维晶形")
        self.resize(min(1080, max(900, owner.width()-40)), min(720, max(530, owner.height()-50)))
        self.options = options
        self.project = owner.project
        self.size_px = owner.photo.image.size
        self.grains = scoped_grains(replace(self.project, options=options))
        selected = set(owner._selected_review_ids())
        if owner.selection:
            selected.add(owner.selection)
        self.selected = tuple(g.id for g in self.grains if g.id in selected)
        self.means = None
        self.rules = []
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(10)
        bar = WindowBar(self)
        bar.title("三维晶形   /   分组计算")
        bar.actions.addWidget(guide_button(self, "groups", "分组示例"))
        layout.addWidget(bar)
        layout.addWidget(_label(f"本次范围 {len(self.grains):,} 颗   ·   同一颗优先采用手选组，其次按平均灰度，最后按类别。", "fileTitle"))
        top = QHBoxLayout()
        self.categories = QPushButton("按灰度类别或矿物分组")
        self.categories.setToolTip("按已有分割类别各建一组。已命名为同一矿物的灰度样点属于同一类别。")
        self.categories.clicked.connect(self._add_categories)
        self.manual = QPushButton(f"将所选 {len(self.selected)} 颗单独成组")
        self.manual.setEnabled(bool(self.selected))
        self.manual.setToolTip("按住 Shift 在图上多选，或在复核列表筛选后全选。仅使用符合本次计算范围的编号。")
        self.manual.clicked.connect(self._add_manual)
        self.remove = QPushButton("移除选中组")
        self.remove.clicked.connect(self._remove)
        for button in (self.categories, self.manual):
            top.addWidget(button)
        top.addStretch(1)
        top.addWidget(self.remove)
        layout.addLayout(top)
        row = QHBoxLayout()
        row.addWidget(_label("按原图平均灰度添加", "fileTitle"))
        self.low, self.high = QLineEdit(placeholderText="含下限"), QLineEdit(placeholderText="不含上限")
        for field in (self.low, self.high):
            field.setMaximumWidth(100)
            row.addWidget(field)
        self.add_gray = QPushButton("添加区间")
        self.add_gray.clicked.connect(self._add_gray)
        row.addWidget(self.add_gray)
        row.addWidget(_label("示例  80 ≤ 灰度 < 120。高位深原图使用原值。"), 1)
        layout.addLayout(row)
        self.grid = QTableWidget(0, 5)
        self.grid.setHorizontalHeaderLabels(("组名", "分组依据", "颗粒数", "晶形方案", "短轴 S : 中轴 I : 长轴 L"))
        self.grid.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.grid.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.grid.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.grid.verticalHeader().setDefaultSectionSize(44)
        self.grid.verticalHeader().hide()
        header = self.grid.horizontalHeader()
        for i in (0, 1, 3, 4):
            header.setSectionResizeMode(i, QHeaderView.ResizeMode.Stretch)
        self.grid.setColumnWidth(2, 78)
        self.grid.cellClicked.connect(lambda r, _: self._inspect(r))
        layout.addWidget(self.grid, 1)
        self.hint = _label("先添加一种分组依据，或返回复核界面按 Shift 点选颗粒。")
        layout.addWidget(self.hint)
        self.summary = _label("", "fileTitle")
        layout.addWidget(self.summary)
        layout.addWidget(_label("各组共用有效分析面积和粒径边界，分别校正后逐档求和。仅完整且入档的颗粒参与 CSD。"
                                "示例轴比仅供试算，少量颗粒的自动拟合可能不稳定。"))
        actions = QHBoxLayout()
        self.error = _label("", "attention")
        actions.addWidget(self.error, 1)
        cancel = QPushButton("取消")
        cancel.clicked.connect(self.reject)
        actions.addWidget(cancel)
        self.apply = QPushButton("应用并重算", objectName="primary")
        self.apply.clicked.connect(self._apply)
        actions.addWidget(self.apply)
        layout.addLayout(actions)
        for rule in options.groups:
            self._append(rule)
        if any(rule.gray for rule in self.rules):
            self._read_grays()
        self._counts()
        if use_selection:
            self._add_manual()

    def _read_grays(self):
        if self.means is None:
            self.means = run_task(self, "正在计算有效分析区内的逐颗平均灰度…",
                                  lambda: mean_grays(self.project, self.grains, self.size_px))
        return self.means is not None

    def _append(self, rule):
        row = len(self.rules)
        self.rules.append(rule)
        self.grid.insertRow(row)
        name = QLineEdit(rule.name, maxLength=100)
        self.grid.setCellWidget(row, 0, name)
        item = QTableWidgetItem(rule.description)
        item.setToolTip("、".join(rule.ids) if rule.ids else rule.description)
        self.grid.setItem(row, 1, item)
        self.grid.setItem(row, 2, QTableWidgetItem())
        mode = QComboBox()
        mode.addItem("自动拟合", None)
        mode.addItem("自定义轴比", "custom")
        for title, preset in PRESETS:
            mode.addItem(title, preset)
        mode.setCurrentIndex(1 if rule.axes else 0)
        self.grid.setCellWidget(row, 3, mode)
        axes = QLineEdit(" : ".join(map(str, rule.axes)))
        axes.setPlaceholderText("从组内截面拟合")
        axes.setEnabled(bool(rule.axes))
        self.grid.setCellWidget(row, 4, axes)

        def change():
            value = mode.currentData()
            axes.setEnabled(value is not None)
            if isinstance(value, (tuple, list)):
                axes.setText(" : ".join(map(str, value)))
            elif value is None:
                axes.clear()
            axes.setPlaceholderText("从组内截面拟合" if value is None else "如 1 : 2 : 4")

        mode.currentIndexChanged.connect(change)
        axes.textEdited.connect(lambda: mode.setCurrentIndex(1))
        self.grid.setCurrentCell(row, 1)
        self._inspect(row)

    def _inspect(self, row):
        if 0 <= row < len(self.rules):
            rule = self.rules[row]
            snippet = "、".join(rule.ids[:8]) + ("…" if len(rule.ids) > 8 else "")
            self.hint.setText(f"{rule.description}    {snippet}" if rule.ids else rule.description)

    def _counts(self):
        self.remove.setEnabled(bool(self.rules))
        axes = " : ".join(map(str, self.options.axes)) if self.options.axes else "自动拟合"
        if not self.rules:
            self.summary.setText(f"未分组，全部使用统一晶形方案  ·  {axes}")
            self.hint.setText("从上方添加分组，或先返回复核界面按 Shift 多选颗粒。")
            return
        if self.means is None and any(r.gray for r in self.rules):
            self.summary.setText("原图灰度不可用，请检查图像或移除灰度区间。")
            return
        parts = partition_shapes(self.rules, self.grains, self.means or {})
        counts = [len(part["ids"]) for part in parts]
        for i in range(len(self.rules)):
            self.grid.item(i, 2).setText(str(counts[i]))
        left = counts[-1] if len(parts) > len(self.rules) else 0
        self.summary.setText(f"已分配 {len(self.grains)-left:,} 颗   ·   其余 {left:,} 颗沿用默认方案  {axes}")

    def _add_categories(self):
        self.error.clear()
        names = {r.category for r in self.rules}
        for name in Counter(g.category for g in self.grains):
            if name not in names:
                self._append(ShapeGroup(name, category=name))
        self._counts()

    def _add_manual(self):
        if not self.selected:
            self.error.setText("暂无符合计算范围的所选颗粒。请检查类别和确认条件。")
            return
        occupied = set(self.selected)
        for i, r in enumerate(self.rules):
            if occupied.intersection(r.ids):
                self.grid.setCurrentCell(i, 1)
                self._inspect(i)
                self.error.setText("选中颗粒已在高亮的手选组中。可修改该组，或先移除原分组。")
                return
        self.error.clear()
        names = {self.grid.cellWidget(i, 0).text().strip() for i in range(len(self.rules))}
        number = 1
        while f"手选组 {number}" in names:
            number += 1
        self._append(ShapeGroup(f"手选组 {number}", ids=self.selected))
        self._counts()

    def _add_gray(self):
        try:
            low, high = float(self.low.text()), float(self.high.text())
        except ValueError:
            self.error.setText("请填写灰度下限和上限。")
            return
        try:
            rule = ShapeGroup(f"灰度 {low:g}–{high:g}", gray=(low, high))
            checked_groups([*self.rules, rule])
        except ValueError as error:
            self.error.setText(str(error))
            return
        if self._read_grays():
            self._append(rule)
            self.error.clear()
            self._counts()
            self.low.setText(self.high.text())
            self.high.clear()

    def _remove(self):
        row = self.grid.currentRow()
        if row >= 0:
            self.grid.removeRow(row)
            self.rules.pop(row)
            self.error.clear()
            self._inspect(self.grid.currentRow())
            self._counts()

    def _apply(self):
        try:
            groups = []
            for i, rule in enumerate(self.rules):
                mode = self.grid.cellWidget(i, 3)
                axes = parse_axes(self.grid.cellWidget(i, 4).text()) if mode.currentIndex() else ()
                groups.append(replace(rule, name=self.grid.cellWidget(i, 0).text(), axes=axes))
            self.options = replace(self.options, groups=tuple(groups))
        except ValueError as error:
            self.error.setText(str(error))
            return
        self.accept()
