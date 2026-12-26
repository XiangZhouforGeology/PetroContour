"""Desktop entry for running a calibrated CSD analysis."""

from __future__ import annotations

import csv
import json
import math
from pathlib import Path

from PySide6.QtCore import QLocale, QThread, Qt, QUrl, Signal, Slot
from PySide6.QtGui import QDesktopServices, QDoubleValidator
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFileDialog, QFormLayout, QFrame, QHBoxLayout,
    QLabel, QLineEdit, QProgressBar, QPushButton, QSpinBox, QTabWidget, QVBoxLayout, QWidget,
)

from .guides import dialog_bar
from .window_frame import SurfaceDialog


_KINDS = (
    ("自动识别", "auto"), ("原图 · 转到工程", "image"), ("二值或标签掩膜", "mask"),
    ("二维颗粒测量表", "table"), ("CSDCorrections 数据文件", "csd"), ("PetroContour 项目", "project"),
)
_IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".tif", ".tiff", ".bmp"}
_OTHER_KINDS = {".csd": "csd", ".pcproj": "project"}
_RESULT_NAMES = ("csd_table.csv", "csd_curve.svg", "csd_metadata.json", "observed_grains.csv")
_FILE_FILTER = (
    "支持的输入 (*.jpg *.jpeg *.png *.tif *.tiff *.bmp *.csv *.tsv *.txt *.xlsx *.zip *.csd *.pcproj);;"
    "显微图像与掩膜 (*.jpg *.jpeg *.png *.tif *.tiff *.bmp);;"
    "二维测量表 (*.csv *.tsv *.txt *.xlsx *.zip);;CSDCorrections (*.csd);;"
    "PetroContour 项目 (*.pcproj);;所有文件 (*)"
)


class _Worker(QThread):
    succeeded = Signal(object)
    failed = Signal(str)

    def __init__(self, source: Path, output: Path, options: dict):
        super().__init__()
        self.source, self.output, self.options = source, output, options

    @Slot()
    def run(self):
        try:
            from .csd_workflow import run_csd_job

            from .project import photo_sha256
            from .project_output import publish

            result = {}

            def render(stage):
                files = run_csd_job(self.source, stage, **self.options)
                result.update({key: self.output / path.name for key, path in files.items()})

            publish(self.output, photo_sha256(self.source), render, set(_RESULT_NAMES))
        except Exception as error:
            self.failed.emit(str(error) or type(error).__name__)
        else:
            self.succeeded.emit(result)


def _combo(items):
    field = QComboBox()
    for text, value in items:
        field.addItem(text, value)
    return field


def _integer(minimum, maximum, value):
    field = QSpinBox()
    field.setRange(minimum, maximum)
    field.setValue(value)
    return field


def _number(placeholder):
    field = QLineEdit()
    field.setPlaceholderText(placeholder)
    validator = QDoubleValidator(0, 1e100, 16, field)
    validator.setLocale(QLocale.c())
    validator.setNotation(QDoubleValidator.Notation.ScientificNotation)
    field.setValidator(validator)
    return field


def _heading(text):
    heading = QLabel(text)
    heading.setObjectName("section")
    return heading


def _subtle(text):
    label = QLabel(text)
    label.setObjectName("subtle")
    label.setWordWrap(True)
    return label


def _existing(field, name, *, required=False):
    value = field.text().strip()
    if not value and not required:
        return None
    if not value:
        raise ValueError(f"请选择{name}。")
    path = Path(value).expanduser().resolve()
    if not path.is_file():
        raise ValueError(f"{name}不存在或不是文件。")
    return path


def _positive(field, name):
    value = field.text().strip()
    if not value:
        return None
    try:
        number = float(value)
    except ValueError:
        number = math.nan
    if not math.isfinite(number) or number <= 0:
        raise ValueError(f"{name}须为有限的正数。")
    return number


def _series(field, label, separators):
    try:
        return tuple(float(value) for value in field.text().translate(separators).split(","))
    except ValueError as error:
        raise ValueError(f"{label}需要一组有效数字。") from error


class CsdDialog(SurfaceDialog):
    def __init__(self, parent=None, source=None):
        super().__init__(parent)
        self.setWindowTitle("独立文件分析")
        self.open_in_project = None
        self.setMinimumWidth(620)
        self.resize(680, 580)
        self.result_paths = {}
        self._thread = None
        self._previous_default = ""

        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 18, 22, 16)
        layout.setSpacing(12)
        self.bar = dialog_bar(self, "独立文件分析  ·  CSD", "data")
        layout.addWidget(self.bar)

        self.settings = QWidget()
        layout.addWidget(self.settings)
        settings = QVBoxLayout(self.settings)
        settings.setContentsMargins(0, 0, 0, 0)
        settings.setSpacing(10)
        files = self.files = QFormLayout()
        self.source = QLineEdit()
        self.source.setPlaceholderText("选择待分析文件")
        self.output = QLineEdit()
        self.output.setPlaceholderText("选择或输入结果目录")
        self.kind = _combo(_KINDS)
        files.addRow("输入文件", self._browse_row(self.source, self._choose_source))
        files.addRow("输入类型", self.kind)
        files.addRow("结果目录", self._browse_row(self.output, self._choose_output))
        settings.addLayout(files)

        self.pixel_section, pixels = self._section(settings)
        self.scale = _number("例如 0.0045")
        self.roi = QLineEdit()
        self.roi_label = QLabel()
        self.whole_frame = QCheckBox("使用整张图像作为有效区")
        self.labelled = QCheckBox("使用像素值表示颗粒编号")
        self.invert = QCheckBox("使用黑色作为二值掩膜前景")
        pixels.addRow("每个像素代表几毫米", self.scale)
        pixels.addRow(self.roi_label, self._browse_row(self.roi, self._choose_roi))
        pixels.addRow("", self.whole_frame)
        pixels.addRow("", self.labelled)
        pixels.addRow("", self.invert)

        self.table_section, self.table_form = self._section(settings)
        self.unit = _combo((("读取文件中的单位", None), ("mm", "mm"), ("µm", "µm"), ("cm", "cm")))
        self.area = _number("可由有效区汇总提供")
        self.area_unit = _combo((("由长度单位推定", None), ("mm²", "mm"), ("µm²", "µm"), ("cm²", "cm")))
        self.summary = QLineEdit()
        self.summary.setPlaceholderText("可选，读取有效区面积")
        self.dataset = _combo((("自动", None), ("数据组 1", 1), ("数据组 2", 2)))
        self.table_form.addRow("粒径单位", self.unit)
        self.table_form.addRow("有效分析面积", self.area)
        self.table_form.addRow("面积单位", self.area_unit)
        self.table_form.addRow("区域汇总表", self._browse_row(self.summary, self._choose_summary))
        self.table_form.addRow("CSD 数据组", self.dataset)
        self.tables_button = QPushButton("多表合并、匹配列或仅绘制二维图…")
        self.tables_button.clicked.connect(self._tables)
        self.table_form.addRow("", self.tables_button)

        self.kind_hint = _subtle("")
        settings.addWidget(self.kind_hint)
        calculation = self.calculation = QFormLayout()
        self.shape = _combo((("自动", "auto"), ("球形假设", "sphere"), ("固定轴比", "fixed")))
        self.fixed_axes = QLineEdit()
        self.fixed_axes.setPlaceholderText("短轴:中轴:长轴，例如 1:1.2:1.6")
        shape_row = QHBoxLayout()
        shape_row.addWidget(self.shape, 1)
        shape_row.addWidget(self.fixed_axes, 2)
        self.bins = _integer(1, 16, 4)
        self.fixed_edges = QLineEdit()
        self.fixed_edges.setPlaceholderText("例如 0.04, 0.08, 0.16，留空自动分箱")
        calculation.addRow("晶体形态", shape_row)
        calculation.addRow("每十倍粒径分箱数", self.bins)
        calculation.addRow("固定粒径边界 (mm)", self.fixed_edges)
        settings.addLayout(calculation)

        layout.addStretch(1)
        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(5)
        self.progress.hide()
        layout.addWidget(self.progress)
        self.status = _subtle("")
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.status)
        actions = QHBoxLayout()
        self.open_dir = QPushButton("打开结果目录")
        self.open_dir.setEnabled(False)
        self.open_dir.clicked.connect(lambda: self._open_result("directory"))
        self.open_curve = QPushButton("查看表格和曲线")
        self.open_curve.setEnabled(False)
        self.open_curve.clicked.connect(lambda: self._open_result("curve"))
        self.dismiss = QPushButton("关闭")
        self.dismiss.clicked.connect(self.reject)
        self.run_button = QPushButton("计算并导出")
        self.run_button.setObjectName("primary")
        self.run_button.setDefault(True)
        self.run_button.clicked.connect(self._start)
        actions.addWidget(self.open_dir)
        actions.addWidget(self.open_curve)
        actions.addStretch(1)
        actions.addWidget(self.dismiss)
        actions.addWidget(self.run_button)
        layout.addLayout(actions)

        self.kind.currentIndexChanged.connect(self._refresh)
        self.source.textChanged.connect(self._source_changed)
        self.labelled.toggled.connect(self._toggle_labelled)
        self.shape.currentIndexChanged.connect(self._toggle_axes)
        self.fixed_edges.textChanged.connect(lambda value: self.bins.setEnabled(not value.strip()))
        self._toggle_axes()
        if source is not None:
            self.source.setText(str(source))
        self._refresh()

    @staticmethod
    def _section(layout):
        panel = QFrame(objectName="scaleCard")
        fields = QFormLayout(panel)
        fields.setContentsMargins(12, 9, 12, 9)
        layout.addWidget(panel)
        return panel, fields

    @staticmethod
    def _browse_row(field, callback):
        row = QHBoxLayout()
        row.addWidget(field, 1)
        browse = QPushButton("浏览…")
        browse.clicked.connect(callback)
        row.addWidget(browse)
        return row

    def _tables(self):
        from .table_dialog import TableDialog
        from .table_input import FORMATS

        dialog = TableDialog(self)
        source = Path(self.source.text().strip())
        if source.is_file() and source.suffix.lower() in FORMATS:
            dialog.read_files([source])
        dialog.exec()
        dialog.deleteLater()

    def _choose_source(self):
        chosen, _ = QFileDialog.getOpenFileName(self, "选择输入", self.source.text(), _FILE_FILTER)
        if chosen:
            self.source.setText(chosen)

    def _choose_output(self):
        chosen = QFileDialog.getExistingDirectory(self, "选择结果目录", self.output.text())
        if chosen:
            self.output.setText(chosen)

    def _choose_roi(self):
        file_filter = (
            "二值有效区 (*.png *.tif *.tiff *.bmp);;所有文件 (*)"
            if self._effective_kind() == "mask" else "有效区 (*.json);;所有文件 (*)"
        )
        chosen, _ = QFileDialog.getOpenFileName(self, self.roi_label.text(), "", file_filter)
        if chosen:
            self.roi.setText(chosen)

    def _choose_summary(self):
        chosen, _ = QFileDialog.getOpenFileName(self, "选择区域汇总表", "", "表格 (*.csv *.tsv *.xlsx);;所有文件 (*)")
        if chosen:
            self.summary.setText(chosen)

    def _source_changed(self):
        value = self.source.text().strip()
        if value and (not self.output.text().strip() or self.output.text() == self._previous_default):
            path = Path(value)
            self._previous_default = str(path.parent / f"{path.name}-CSD")
            self.output.setText(self._previous_default)
        self.result_paths.clear()
        self.open_curve.setEnabled(False)
        self.open_dir.setEnabled(False)
        self.status.clear()
        self._refresh()

    def _effective_kind(self):
        kind = self.kind.currentData()
        if kind == "auto":
            suffix = Path(self.source.text().strip()).suffix.casefold()
            kind = "image" if suffix in _IMAGE_SUFFIXES else _OTHER_KINDS.get(suffix, "table")
        return kind

    def _refresh(self):
        kind = self._effective_kind()
        standalone = kind not in {"image", "project"}
        self.files.setRowVisible(2, standalone)
        for i in range(self.calculation.rowCount()):
            self.calculation.setRowVisible(i, standalone)
        self.fixed_axes.setVisible(standalone and self.shape.currentData() == "fixed")
        self.run_button.setText("计算并保存" if standalone else "在工作台打开")
        self.pixel_section.setVisible(kind == "mask")
        self.labelled.setVisible(kind == "mask")
        self.invert.setVisible(kind == "mask")
        self.roi_label.setText("二值有效区图像" if kind == "mask" else "有效区 JSON")
        self.roi.setPlaceholderText("灰度图像，尺寸须与掩膜一致" if kind == "mask" else "原图坐标中的有效区多边形")
        self.scale.setPlaceholderText("例如 0.0045" if kind == "mask" else "例如 0.0045，或读取有效区 JSON 中的标定")
        self.table_section.setVisible(kind in {"table", "csd", "mask"})
        self.table_form.setRowVisible(0, kind != "mask")
        self.table_form.setRowVisible(3, kind == "table")
        self.table_form.setRowVisible(4, kind == "csd")
        self.table_form.setRowVisible(5, kind == "table")
        self.kind_hint.setText({
            "image": "原图在工作台分割与复核。若输入的是分割图，请在上方选择二值或标签掩膜。",
            "mask": "例如 100 个像素代表 0.1 mm，每像素填 0.001。要叠加原图复核，请在工程内导入掩膜。",
            "table": "使用以物理单位测量的长短轴和有效分析面积。",
            "csd": "从 CSD 文件读取粒径、有效区面积与形态参数。",
            "project": "在工作台中使用已保存的分割、类别、标尺和分析区。",
        }[kind])
        self.run_button.setEnabled(self._thread is None and bool(self.source.text().strip()))

    def _toggle_labelled(self, labelled):
        if labelled:
            self.invert.setChecked(False)
        self.invert.setEnabled(not labelled)

    def _toggle_axes(self):
        self.fixed_axes.setVisible(self.shape.currentData() == "fixed")

    def _calculation_options(self):
        from .csd import _checked_edges, normalized_shape

        shape = self.shape.currentData()
        if shape == "fixed":
            axes = _series(self.fixed_axes, "固定晶体轴比", str.maketrans("：:，", ",,,"))
            normalized_shape(axes)
            shape = ":".join(map(str, axes))
        options = {"shape": shape, "bins_per_decade": self.bins.value()}
        if self.fixed_edges.text().strip():
            edges = _series(self.fixed_edges, "固定粒径边界", str.maketrans("，、", ",,"))
            _checked_edges(edges)
            options["edges"] = edges
        return options

    def _prepare(self):
        source = _existing(self.source, "输入文件", required=True)
        value = self.output.text().strip()
        if not value:
            raise ValueError("请填写结果目录。")
        output = Path(value).expanduser().resolve()
        if output.exists() and not output.is_dir():
            raise ValueError("请选择目录保存结果。")
        kind = self._effective_kind()
        options = {"kind": kind, **self._calculation_options()}
        if kind == "mask":
            roi = _existing(self.roi, self.roi_label.text())
            scale = _positive(self.scale, "每像素长度")
            if scale is None:
                raise ValueError("请填写已知的毫米/像素标定值。")
            whole = self.whole_frame.isChecked()
            area = _positive(self.area, "有效分析面积")
            if roi is None and area is None and not whole:
                raise ValueError("请提供有效区，或明确选用整张图像作为有效区。")
            options.update(mm_per_pixel=scale, roi_path=roi, whole_frame=whole and roi is None)
            options.update(
                labelled=self.labelled.isChecked(), invert=self.invert.isChecked(),
                effective_area=area, area_unit=self.area_unit.currentData(),
            )
        elif kind in {"table", "csd"}:
            options.update(
                unit=self.unit.currentData(), effective_area=_positive(self.area, "有效分析面积"),
                area_unit=self.area_unit.currentData(),
            )
            if kind == "table":
                options["summary_path"] = _existing(self.summary, "区域汇总表")
            else:
                options["dataset"] = self.dataset.currentData()
        return source, output, options

    def _start(self):
        if self._thread is not None:
            return
        try:
            kind = self._effective_kind()
            if kind in {"image", "project"}:
                self.open_in_project = (kind, _existing(self.source, "输入文件", required=True))
                self.accept()
                return
            source, output, options = self._prepare()
        except (OSError, RuntimeError, ValueError) as error:
            self.status.setText(str(error))
            return
        self.result_paths = {}
        self.settings.setEnabled(False)
        self.run_button.setEnabled(False)
        self.dismiss.setEnabled(False)
        self.open_dir.setEnabled(False)
        self.open_curve.setEnabled(False)
        self.progress.show()
        self.status.setText("正在计算晶体粒度分布并导出结果…")

        self._thread = _Worker(source, output, options)
        self._thread.succeeded.connect(self._succeeded)
        self._thread.failed.connect(self._failed)
        self._thread.finished.connect(self._idle, Qt.ConnectionType.QueuedConnection)
        self._thread.start()

    @Slot(object)
    def _succeeded(self, result):
        self.result_paths = dict(result)
        self.open_dir.setEnabled("table" in self.result_paths)
        self.open_curve.setEnabled("curve" in self.result_paths)
        self.status.setText("已导出 CSD 测量表、粒度曲线和分析参数。")

    @Slot(str)
    def _failed(self, reason):
        self.status.setText(f"计算未完成。{reason}")

    @Slot()
    def _idle(self):
        self._thread.wait()
        self._thread.deleteLater()
        self._thread = None
        self.progress.hide()
        self.settings.setEnabled(True)
        self.dismiss.setEnabled(True)
        self._refresh()

    def _open_result(self, key):
        if key == "curve":
            try:
                self._view_output()
            except (OSError, ValueError, KeyError) as error:
                self.status.setText(str(error))
            return
        path = self.result_paths.get("table")
        if path is not None:
            path = Path(path)
            target = path.parent if key == "directory" else path
            if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(target.resolve()))):
                self.status.setText(f"系统未能打开文件。{target}")

    def _view_output(self):
        from .result_view import add_csd, page, table

        meta = json.loads(self.result_paths["metadata"].read_text(encoding="utf-8"))
        with self.result_paths["table"].open(encoding="utf-8-sig", newline="") as stream:
            rows = [{k: v if k == "status" else (float(v) if v else None) for k, v in row.items()}
                    for row in csv.DictReader(stream)]
        dialog = SurfaceDialog(self)
        dialog.setWindowTitle("晶体粒度分布  ·  " + meta["name"])
        dialog.resize(980, 650)
        tabs = QTabWidget()
        layout = QVBoxLayout(dialog)
        layout.addWidget(dialog_bar(dialog, dialog.windowTitle(), "scope"))
        layout.addWidget(tabs)
        add_csd(tabs, rows, meta)
        with self.result_paths["observed_grains"].open(encoding="utf-8-sig", newline="") as stream:
            records = csv.reader(stream)
            page(tabs, "逐粒测量").addWidget(table(next(records), records))
        page(tabs, "计算说明").addWidget(_subtle("\n\n".join(meta.get("warnings", []))))
        dialog.exec()
        dialog.deleteLater()

    def reject(self):
        if self._thread is None:
            super().reject()

    def closeEvent(self, event):
        if self._thread is not None:
            event.ignore()
        else:
            super().closeEvent(event)
