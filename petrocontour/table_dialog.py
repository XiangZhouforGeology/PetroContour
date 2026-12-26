"""A table-only workspace. No photograph, segmentation or image project is required."""

from dataclasses import replace
from pathlib import Path
import re
import shutil

from PySide6.QtCore import QSignalBlocker, Qt, QUrl
from PySide6.QtGui import QDesktopServices, QShortcut
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QFileDialog, QFrame, QGridLayout, QHBoxLayout, QLineEdit,
    QListWidget, QListWidgetItem, QPushButton, QScrollArea, QSizePolicy, QStackedWidget,
    QVBoxLayout, QWidget,
)

from .result_view import caption
from .shape_dialog import parse_axes
from .table_analysis import InvalidMeasurements, Options, analyze
from .table_charts import make_charts
from .table_curves import CurveData
from .table_editor import ColumnEditor, combo, spin
from .table_input import EXAMPLE, FORMATS, detect, pasted_table, read_tables, sheet_names, split_curves
from .table_output import default_folder, destination, export_tables
from .table_views import CurveResults, TableResults, omissions
from .window_frame import SurfaceDialog, WindowBar
from .workbench import run_task


def _button(text, callback, style=""):
    btn = QPushButton(text, objectName=style, autoDefault=False)
    btn.clicked.connect(callback)
    return btn


def _pick_sheets(parent, path, names):
    if len(names) < 2:
        return names or None
    dialog = SurfaceDialog(parent)
    dialog.resize(500, 395)
    layout = QVBoxLayout(dialog)
    bar = WindowBar(dialog)
    bar.title("选择含测量数据或 CSD 分箱的工作表")
    layout.addWidget(bar)
    layout.addWidget(caption(path.name, "fileTitle"))
    layout.addWidget(caption("每张表作为独立来源，可分别设置列和单位。请跳过汇总表、拟合表和计算区。"))
    items = QListWidget()
    preferred = next((i for i, name in enumerate(names) if name.lower() in ("input", "data in", "颗粒测量")), 0)
    for i, name in enumerate(names):
        item = QListWidgetItem(name, items)
        item.setCheckState(Qt.CheckState.Checked if i == preferred else Qt.CheckState.Unchecked)
    layout.addWidget(items, 1)
    buttons = QHBoxLayout()
    buttons.addWidget(_button("全选", lambda: [items.item(i).setCheckState(Qt.CheckState.Checked)
                                             for i in range(items.count())]))
    buttons.addStretch()
    buttons.addWidget(_button("取消", dialog.reject))
    buttons.addWidget(_button("读取选中表", dialog.accept, "primary"))
    layout.addLayout(buttons)
    accepted = dialog.exec()
    chosen = tuple(s for i, s in enumerate(names) if items.item(i).checkState() == Qt.CheckState.Checked)
    dialog.deleteLater()
    return chosen if accepted else ()


def _help(owner):
    dialog = SurfaceDialog(owner)
    dialog.resize(625, 570)
    layout = QVBoxLayout(dialog)
    layout.setContentsMargins(20, 16, 20, 16)
    bar = WindowBar(dialog)
    bar.title("从测量表到粒度曲线")
    layout.addWidget(bar)
    for heading, content in (
        ("01   先选测量列",
         "每行一颗。ImageJ 请选择 Fit Ellipse 的 Major 和 Minor，确认是完整轴长。"
         "仅有粒径可选「单列粒径」。只有截面积可换算等效圆直径。两者都可以画二维图。"),
        ("02   核对单位与有效面积",
         "测量尺寸与视野面积可用不同单位。若一个像素代表 1.324 µm，选 px 后填 1.324。"
         "有效分析面积是实际测量区域扣除无效部分后的面积，不要填入颗粒面积之和。"),
        ("03   选对合并方式",
         "两个独立视野分别测了 2.4 和 1.6 mm²，填不同视野编号，总面积为 4 mm²。"
         "同一视野分两次测不同颗粒，用相同编号或选「同一视野」，只计一次面积。"
         "有重叠时请先去掉重叠颗粒，选「指定总面积」并填实测并集面积。"),
        ("04   检查纳入范围",
         "勾选要画图的表。触边等状态自动排除。同一视野的重复编号和无效行会列出原行号。"
         "请先核对，再决定是否跳过。没有编号时，请自行确认各来源没有重复颗粒。"),
        ("05   分开理解二维分布与 CSD",
         "D50 是按颗数计算的中位尺寸。对比图按各来源颗数分别归一。"
         "合并 CSD 使用一个总体和同一套晶形假设。不同总体可分别勾选重算。"),
        ("06   已有分箱结果时直接作图",
         "选「已有 CSD 分箱表」，指定粒级中点与 ln(nV) 列。只叠加原曲线，不合并各档密度。"
         "原表中的空值和 Over 会保留为断点。"),
    ):
        layout.addWidget(caption(heading, "fileTitle"))
        layout.addWidget(caption(content, "welcome"))
    layout.addStretch()
    layout.addWidget(_button("知道了", dialog.accept, "primary"))
    dialog.exec()
    dialog.deleteLater()


class TableDialog(SurfaceDialog):
    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle("测量表作图")
        area = self.screen().availableGeometry()
        self.resize(min(1220, area.width()-48), min(768, area.height()-50))
        self.setAcceptDrops(True)
        self.items = []
        self.report = self.output_view = self.problem_view = self.output_path = None
        self._counter = 0
        self._sample_loaded = False
        layout = QVBoxLayout(self)
        layout.setContentsMargins(15, 12, 15, 14)
        layout.setSpacing(10)
        bar = WindowBar(self)
        bar.title("测量表作图")
        layout.addWidget(bar)
        self.import_button = _button("导入表格…", self.browse, "primary")
        self.paste_button = _button("粘贴数据", self.paste)
        self.paste_button.setToolTip("先在 Excel 中复制列名及对应的数据行。")
        self.save = _button("导出图表与数据…", self._save, "primary")
        self.save.setEnabled(False)
        self.save.setToolTip("保存可编辑 SVG、PNG、合并表、分箱结果和排除记录。")
        for btn in (self.import_button, self.paste_button, _button("另存示例表…", self._template),
                    _button("操作说明", lambda: _help(self)), self.save):
            bar.actions.addWidget(btn)
        content = QHBoxLayout()
        content.setSpacing(12)
        layout.addLayout(content, 1)
        content.addWidget(self._settings())
        self.panel = QFrame(objectName="inspector")
        view = QVBoxLayout(self.panel)
        view.setContentsMargins(14, 12, 14, 12)
        self.nav = QFrame(objectName="layers")
        nav = QHBoxLayout(self.nav)
        nav.setContentsMargins(3, 3, 3, 3)
        self.setup_btn = _button("01  核对列与单位", self._setup, "layer")
        self.results_btn = _button("02  图表与结果", self._results, "layer")
        for btn in (self.setup_btn, self.results_btn):
            btn.setCheckable(True)
            nav.addWidget(btn)
        self.results_btn.setEnabled(False)
        self.setup_btn.setChecked(True)
        self.nav.hide()
        view.addWidget(self.nav, 0, Qt.AlignmentFlag.AlignLeft)
        self.stack = QStackedWidget()
        view.addWidget(self.stack, 1)
        self.intro = self._intro()
        self.editor = ColumnEditor()
        self.editor.changed.connect(self._mapped)
        self.editor.copy_requested.connect(self._copy_mapping)
        self.stack.addWidget(self.intro)
        self.stack.addWidget(self.editor)
        content.addWidget(self.panel, 1)
        footer = QHBoxLayout()
        self.notice = caption("可一次拖入多张表，也可复制 Excel 单元格后点「粘贴数据」。", "fileTitle")
        self.notice.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        footer.addWidget(self.notice, 1)
        self.open_dir = _button("打开结果目录", self._open_dir, "vectorLink")
        self.open_dir.hide()
        footer.addWidget(self.open_dir)
        self.skip = QCheckBox("跳过异常行并记录")
        self.skip.setToolTip("核对后勾选将排除异常行。同一视野的重复编号仅保留首条有效记录。")
        footer.addWidget(self.skip)
        footer.addSpacing(8)
        self.run_button = _button("计算并作图", self.calculate, "primary")
        self.run_button.setMinimumWidth(145)
        self.run_button.setEnabled(False)
        footer.addWidget(self.run_button)
        layout.addLayout(footer)
        self.sources.currentRowChanged.connect(self._select)
        self.sources.itemClicked.connect(self._setup)
        self.sources.itemChanged.connect(self._modified)
        for w in (self.mode, self.measure_axis, self.display_unit, self.shape):
            w.currentIndexChanged.connect(self._modified)
        for w in (self.bins, self.intervals):
            w.valueChanged.connect(self._modified)
        for w in (self.edges, self.axes, self.total_area):
            w.textChanged.connect(self._modified)
        self.skip.toggled.connect(self._modified)
        QShortcut("F1", self, activated=lambda: _help(self))
        QShortcut("Ctrl+Return", self, activated=self.calculate)
        self._state()

    def _intro(self):
        body = QWidget()
        box = QVBoxLayout(body)
        box.setContentsMargins(30, 14, 30, 14)
        box.setSpacing(15)
        box.addStretch()
        box.addWidget(caption("已有逐颗测量结果？", "brand"))
        box.addWidget(caption("直接拖入测量表，或从 Excel 复制数据。无需打开原图。", "instruction"))
        box.addWidget(caption("Excel 工作簿  ·  ImageJ 结果  ·  CSV / TSV / TXT  ·  PetroContour 测量表"))
        box.addSpacing(8)
        box.addWidget(caption("每行一颗，先选尺寸列", "fileTitle"))
        box.addWidget(caption("一列粒径或颗粒面积就能查看二维分布。提供长短轴、标尺和有效分析面积，还可以计算三维 CSD。", "welcome"))
        box.addWidget(caption("希望合并多个视野？", "fileTitle"))
        box.addWidget(caption("勾选多个文件或工作表，分别核对单位和视野范围。可看合并曲线，也可逐表对比。", "welcome"))
        row = QHBoxLayout()
        row.addWidget(_button("选择测量表…", self.browse, "primary"))
        self.example_button = _button("试算两张示例表", self.example)
        row.addWidget(self.example_button)
        row.addStretch()
        box.addLayout(row)
        box.addStretch()
        return body

    def _settings(self):
        scroll = QScrollArea(objectName="inspectorScroll")
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setFixedWidth(318)
        card = QFrame(objectName="rail")
        side = QVBoxLayout(card)
        side.setContentsMargins(12, 12, 12, 12)
        side.setSpacing(7)
        head = QHBoxLayout()
        self.count = caption("来源", "section")
        head.addWidget(self.count, 1)
        self.remove = _button("移除", self._remove)
        self.clear = _button("清空", self._clear)
        head.addWidget(self.remove)
        head.addWidget(self.clear)
        side.addLayout(head)
        self.sources = QListWidget()
        self.sources.setAccessibleName("勾选参与计算的测量表")
        self.sources.setMinimumHeight(96)
        self.sources.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)
        self.sources.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.sources.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        side.addWidget(self.sources, 1)
        side.addWidget(caption("勾选参与计算的表，单击表名核对列。"))
        self.curve_hint = caption("已有 CSD 分箱结果可直接作图。多表仅叠加曲线，请先核对各表单位。", "guideNote")
        side.addWidget(self.curve_hint)
        self.calculation = QWidget()
        side.addWidget(self.calculation)
        side = QVBoxLayout(self.calculation)
        side.setContentsMargins(0, 0, 0, 0)
        side.setSpacing(7)
        side.addWidget(QFrame(objectName="rule"))
        side.addWidget(caption("视野合并方式", "fileTitle"))
        self.mode = combo((("按视野编号累加面积", "fields"), ("同一视野，只计一次面积", "shared"),
                           ("指定有效总面积", "total")))
        self.total_area = QLineEdit(placeholderText="有效总面积 (mm²)")
        self.area_hint = caption("")
        side.addWidget(self.mode)
        side.addWidget(self.total_area)
        side.addWidget(self.area_hint)
        side.addWidget(QFrame(objectName="rule"))
        side.addWidget(caption("二维粒度分布", "fileTitle"))
        self.measure_axis = combo((("长轴 / 粒径", False), ("短轴", True)))
        self.display_unit = combo((("µm", "um"), ("mm", "mm"), ("cm", "cm"), ("nm", "nm")))
        self.display_unit.setToolTip("二维图的物理单位。未标定时按原表单位绘图，CSD 仍统一用 mm。")
        self.intervals = spin(0, 80, 0, "自动")
        self.intervals.setToolTip("二维等宽直方图分箱数。自动分箱按样本量计算。")
        grid = QGridLayout()
        for i, (name, w) in enumerate((("指标", self.measure_axis), ("显示单位", self.display_unit), ("分箱数", self.intervals))):
            w.setAccessibleName(name)
            grid.addWidget(caption(name), 0, i)
            grid.addWidget(w, 1, i)
            grid.setColumnStretch(i, (4, 3, 3)[i])
        side.addLayout(grid)
        side.addWidget(QFrame(objectName="rule"))
        side.addWidget(caption("三维 CSD", "fileTitle"))
        self.shape = combo((("自动拟合三轴比", "auto"), ("球形", "sphere"), ("指定三轴比", "fixed")))
        self.axes = QLineEdit(placeholderText="短轴 ∶ 中轴 ∶ 长轴")
        side.addWidget(self.shape)
        side.addWidget(self.axes)
        bins = QHBoxLayout()
        self.bins = spin(1, 16, 4)
        bins.addWidget(caption("每十倍粒径分档数"), 1)
        bins.addWidget(self.bins)
        side.addLayout(bins)
        self.edges = QLineEdit(placeholderText="固定边界 mm，留空自动")
        self.edges.setToolTip("用逗号分隔，例如 0.01, 0.02, 0.04, 0.08。仅改变 CSD 分档。")
        side.addWidget(self.edges)
        scroll.setWidget(card)
        return scroll

    def _inputs(self):
        return [item for i, item in enumerate(self.items) if self.sources.item(i).checkState() == Qt.CheckState.Checked]

    def _state(self):
        inputs = self._inputs()
        n = len(inputs)
        curves = bool(n) and all(m.kind == "curve" for _, m in inputs)
        self.calculation.setVisible(not curves)
        self.curve_hint.setVisible(curves)
        self.count.setText(f"来源  {n} / {len(self.items)}")
        self.remove.setEnabled(self.sources.currentRow() >= 0)
        self.clear.setEnabled(bool(self.items))
        self.run_button.setEnabled(bool(n))
        self.run_button.setText("合并计算并作图" if n > 1 else "计算并作图")
        if curves:
            self.run_button.setText("叠加曲线" if n > 1 else "直接作图")
        self.nav.setVisible(bool(self.items))
        self.editor.copy.setEnabled(n > 1)
        mode = self.mode.currentData()
        curve = self.editor.mapping is not None and self.editor.mapping.kind == "curve"
        self.editor.field.setEnabled(not curve and mode != "shared")
        self.total_area.setVisible(mode == "total")
        self.editor.area.setEnabled(not curve and mode != "total")
        self.editor.area_unit.setEnabled(not curve and mode != "total")
        self.area_hint.setText({
            "fields": "独立视野用不同编号。同编号只计一次面积。",
            "shared": "同视野分开测量。各表面积应相同，只填一张也可以。",
            "total": "填重叠区去重后的并集面积。请自行去除重复测量的颗粒。",
        }[mode])
        self.axes.setVisible(self.shape.currentData() == "fixed")
        self.bins.setEnabled(not self.edges.text().strip())

    def _screen(self, widget):
        self.stack.setCurrentWidget(widget)
        self.setup_btn.setChecked(widget is self.editor)
        self.results_btn.setChecked(widget is self.output_view)

    def _setup(self, *_):
        self._screen(self.editor if self.items else self.intro)

    def _results(self):
        if self.output_view is not None:
            self._screen(self.output_view)

    def _discard(self):
        for widget in (self.output_view, self.problem_view):
            if widget is not None:
                self.stack.removeWidget(widget)
                widget.deleteLater()
        self.report = self.output_view = self.problem_view = None
        self.output_path = None
        self.save.setEnabled(False)
        self.results_btn.setEnabled(False)
        self.open_dir.hide()
        self.notice.setToolTip("")

    def _modified(self, *_):
        if self.output_view or self.problem_view:
            self._discard()
            self._setup()
        self._state()
        self.notice.setText("设置已更新，请重新计算。" if self.items else "请选择文件或粘贴测量数据。")

    def _select(self, i):
        if 0 <= i < len(self.items):
            self.editor.load(*self.items[i])
        self._setup()
        self._state()

    def _mapped(self, mapping):
        i = self.sources.currentRow()
        self.items[i] = self.items[i][0], mapping
        self._modified()

    def _copy_mapping(self):
        src, m = self.items[self.sources.currentRow()]
        count = 0
        for i, (tab, old) in enumerate(self.items):
            if (tab is not src and self.sources.item(i).checkState() == Qt.CheckState.Checked
                    and src.headers(m.header) == tab.headers(old.header)):
                self.items[i] = tab, replace(m, header=old.header, area=old.area, area_unit=old.area_unit,
                                             area_source=old.area_source, field=old.field)
                count += 1
        if count:
            self._modified()
        self.notice.setText(f"已同步 {count} 张同列名表的列与标尺。各表视野编号和面积保持不变。")

    def _remove(self):
        i = self.sources.currentRow()
        if len(self.items) == 1:
            self._clear()
        elif i >= 0:
            with QSignalBlocker(self.sources):
                self.items.pop(i)
                self.sources.takeItem(i)
                self.sources.setCurrentRow(min(i, len(self.items)-1))
            self._select(self.sources.currentRow())
            self._modified()

    def _clear(self):
        with QSignalBlocker(self.sources):
            self.sources.clear()
        self.items.clear()
        self._sample_loaded = False
        self._counter = 0
        self.editor.clear()
        self.skip.setChecked(False)
        self.mode.setCurrentIndex(0)
        self.total_area.clear()
        self.measure_axis.setCurrentIndex(0)
        self.display_unit.setCurrentIndex(0)
        self.intervals.setValue(0)
        self.bins.setValue(4)
        self.edges.clear()
        self.axes.clear()
        self.shape.setCurrentIndex(0)
        self._modified()
        self._setup()

    def add_tables(self, tables, *, example=False):
        if not tables:
            return
        replacing_sample = self._sample_loaded and not example
        new = []
        keys = set() if replacing_sample else {t.identity for t, _ in self.items}
        counter = 0 if replacing_sample else self._counter
        for tab in tables:
            key = tab.identity
            if key not in keys:
                keys.add(key)
                counter += 1
                new.append((tab, detect(tab, f"V{counter:02}")))
        if new:
            if replacing_sample:
                self._clear()
            self._counter = counter
            i = len(self.items)
            self.items.extend(new)
            with QSignalBlocker(self.sources):
                for tab, _ in new:
                    item = QListWidgetItem(tab.name, self.sources)
                    item.setToolTip(str(tab.path or tab.name) + (f"\n{tab.sheet}" if tab.sheet else ""))
                    item.setCheckState(Qt.CheckState.Checked)
                self.sources.setCurrentRow(i)
            self.skip.setChecked(False)
            self._sample_loaded = example
            self._modified()
            self._select(i)
        info = f"读取 {len(new)} 张表。请确认视野编号、单位及测量列。"
        if len(new) != len(tables):
            info += f"已忽略 {len(tables)-len(new)} 张重复表。"
        self.notice.setText(info)

    def browse(self):
        paths, _ = QFileDialog.getOpenFileNames(self, "导入测量结果或 CSD 分箱表（可多选）", "",
                                                "测量表 (*.xlsx *.xls *.xlsm *.csv *.tsv *.txt)")
        if paths:
            self.read_files(paths)

    def read_files(self, paths):
        choices = []
        try:
            for path in map(Path, paths):
                names = ()
                if path.suffix.lower().startswith(".xls"):
                    names = run_task(self, "正在读取工作表目录…", lambda: sheet_names(path), error_title=None)
                chosen = _pick_sheets(self, path, names)
                if chosen == ():
                    continue
                choices.append((path, chosen))

            def load():
                tables = []
                for p, names in choices:
                    try:
                        tables.extend(read_tables(p, names))
                    except Exception as exc:
                        raise ValueError(f"无法读取「{p.name}」。{exc}") from exc
                return tables

            if choices:
                self.add_tables(run_task(self, "正在读取所选测量表…", load, error_title=None))
        except ValueError as exc:
            self.notice.setText(str(exc))

    def paste(self):
        text = QApplication.clipboard().text()
        if not text.strip():
            self.notice.setText("剪贴板没有文本。请在 Excel 中复制表头和数据行。")
            return
        try:
            tab = run_task(self, "正在读取剪贴板…", lambda: pasted_table(text, f"粘贴表 {self._counter+1}"),
                           error_title=None)
            self.add_tables(split_curves(tab))
        except ValueError as exc:
            self.notice.setText(str(exc))

    def example(self):
        if self.items:
            return
        try:
            self.add_tables(run_task(self, "正在读取两张示例表…", lambda: read_tables(EXAMPLE), error_title=None),
                            example=True)
            self.calculate()
        except ValueError as exc:
            self.notice.setText(str(exc))

    def _template(self):
        name, _ = QFileDialog.getSaveFileName(self, "另存模拟数据表", "PetroContour-测量表导入示例.xlsx",
                                              "Excel 工作簿 (*.xlsx)")
        if name:
            try:
                shutil.copyfile(EXAMPLE, name)
                self.notice.setText("已保存含两个模拟视野的工作簿。替换为实测数据时，请一并修改单位和面积。")
            except OSError as exc:
                self.notice.setText(f"无法保存示例。{exc}")

    def dragEnterEvent(self, event):
        if any(url.isLocalFile() and Path(url.toLocalFile()).suffix.lower() in FORMATS
               for url in event.mimeData().urls()):
            event.acceptProposedAction()

    def dropEvent(self, event):
        paths = [url.toLocalFile() for url in event.mimeData().urls() if url.isLocalFile()]
        if paths:
            event.acceptProposedAction()
            self.read_files(paths)

    def _options(self):
        mode, shape = self.mode.currentData(), self.shape.currentData()
        axes = {"auto": (), "sphere": (1., 1., 1.)}.get(shape)
        if axes is None:
            axes = parse_axes(self.axes.text())
        try:
            edges = tuple(float(x) for x in re.split(r"[,，\s;；]+", self.edges.text().strip()) if x)
        except ValueError:
            raise ValueError("CSD 固定边界请填写逗号分隔的毫米数值。") from None
        try:
            total = float(self.total_area.text()) if mode == "total" else None
        except ValueError:
            raise ValueError("请填写合并后的有效总面积（mm²）。") from None
        return Options(mode, total, self.display_unit.currentData(), self.measure_axis.currentData(),
                       self.intervals.value(), self.bins.value(), edges, axes, self.skip.isChecked())

    def calculate(self):
        self._discard()
        self._setup()
        inputs = self._inputs()
        try:
            opts = (Options(skip_errors=self.skip.isChecked()) if any(m.kind == "curve" for _, m in inputs)
                    else self._options())

            def compute():
                try:
                    report = analyze(inputs, opts)
                    return report, make_charts(report)
                except InvalidMeasurements as exc:
                    return exc.with_traceback(None)

            result = run_task(self, "正在核对颗粒并计算分布…", compute, error_title=None)
        except ValueError as exc:
            self.notice.setText(str(exc))
            return
        if isinstance(result, InvalidMeasurements):
            self.problem_view = QWidget()
            problems = QVBoxLayout(self.problem_view)
            problems.addWidget(caption("请检查异常行", "section"))
            problems.addWidget(caption("只列出需要处理的异常。触边等已知排除状态另行记录。点击「核对列与单位」返回原表。"))
            problems.addWidget(omissions(inputs, [row for row in result.issues if row.invalid]))
            self.stack.addWidget(self.problem_view)
            self._screen(self.problem_view)
            self.notice.setText(str(result))
            return
        self.report, charts = result
        result = self.report
        view = CurveResults if isinstance(result, CurveData) else TableResults
        self.output_view = view(result, charts)
        self.stack.addWidget(self.output_view)
        self._results()
        self.results_btn.setEnabled(True)
        self.save.setEnabled(True)
        if isinstance(result, CurveData):
            self.notice.setText(f"原表作图，共 {len(result.curves)} 条曲线，{sum(s.count for s in result.sources)} 个有效点。"
                                f"断点和排除记录 {len(result.omitted)} 行。")
            return
        prefix = "模拟数据。导入实测表将替换示例。 " if self._sample_loaded else ""
        self.notice.setText(prefix + f"{len(inputs)} 张表，纳入 {result.total.count:,} 颗。"
                            f"排除 {len(result.omitted):,} 行，其中异常 {sum(x.invalid for x in result.omitted):,} 行。")

    def _save(self):
        if self.report is None:
            return
        hint = default_folder(self.report)
        parent = QFileDialog.getExistingDirectory(self, "选择保存位置，同组数据更新原目录，其他组合另建目录", str(hint.parent))
        if parent:
            try:
                self.save_to(destination(self.report, parent))
            except (ValueError, OSError) as exc:
                self.notice.setText(str(exc))

    def save_to(self, folder):
        report = self.report
        try:
            self.output_path = run_task(self, "正在保存合并表、可编辑 SVG 和统计结果…",
                                        lambda: export_tables(report, folder, png=True), error_title=None)
        except ValueError as exc:
            self.notice.setText(str(exc))
            return
        self.open_dir.show()
        self.notice.setText(f"已保存至 {self.output_path.name}。可编辑 SVG、PNG、数据表和排除记录已生成。")
        self.notice.setToolTip(str(self.output_path))

    def _open_dir(self):
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.output_path)))
