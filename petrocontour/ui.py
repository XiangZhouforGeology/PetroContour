from dataclasses import replace
import math
from pathlib import Path

from PIL import Image
from PySide6.QtCore import QRectF, Qt, QSignalBlocker, QTimer
from PySide6.QtGui import QAction, QColor, QIcon, QKeySequence, QPainter, QPen
from PySide6.QtWidgets import (
    QButtonGroup, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox,
    QFileDialog, QFormLayout, QFrame, QGridLayout, QHBoxLayout, QLabel, QLayout, QLineEdit,
    QMainWindow, QMessageBox, QPushButton, QScrollArea, QSizePolicy, QSpinBox, QSplitter,
    QTableWidget, QVBoxLayout, QWidget,
)

from . import __version__
from .canvas import AnnotationCanvas
from .core import Calibration, Polygon, analyze, open_image, suggest_grains
from .project import Project, export_analysis, load_project, photo_sha256, save_project
from .review_candidates import plan_candidates
from .review_edit import ReviewEditMixin
from .review_export import ReviewExportMixin
from .review_history import ReviewHistoryMixin
from .review_marks import ReviewMarksMixin
from .review_queue import ReviewQueueMixin
from .review_view import ReviewViewMixin
from .theme import STYLESHEET


ASSETS = Path(__file__).resolve().parent / "assets"
IMAGE_FILTER = "二维岩相图像 (*.jpg *.jpeg *.png *.tif *.tiff *.bmp);;所有文件 (*)"
STATUSES = {"complete": "完整", "edge": "触边", "pending": "待复核", "outside": "区外", "empty": "空轮廓"}
TOOLS = {
    "select": ("选择 / 修订", "V", "选择颗粒后，拖动轮廓顶点可修订。"),
    "pan": ("平移视野", "H", "拖动图像平移，滚轮缩放。"),
    "calibrate": ("比例尺标定", "S", "依次点选图中标尺的两个端点。"),
    "roi": ("圈定分析区", "R", "点击添加顶点，双击或按 Enter 闭合。"),
    "grain": ("描绘颗粒", "G", "沿颗粒边界点击，双击或按 Enter 闭合。"),
}


def label(text, style=None, wrap=False):
    widget = QLabel(text)
    if style:
        widget.setObjectName(style)
    widget.setWordWrap(wrap)
    return widget


def button(text, callback, style=None, tip=None):
    widget = QPushButton(text)
    if style:
        widget.setObjectName(style)
    if tip:
        widget.setToolTip(tip)
    widget.clicked.connect(callback)
    return widget


def frame(name):
    widget = QFrame()
    widget.setObjectName(name)
    return widget


def display(value, digits=4):
    if value is None or not math.isfinite(value):
        return "—"
    if value == 0:
        return "0"
    if 10_000 <= abs(value) < 10_000_000:
        precision = digits - int(math.log10(abs(value))) - 1
        return f"{round(value, precision):,.0f}"
    return f"{value:.{digits}g}"


class SizeHistogram(QWidget):
    def __init__(self):
        super().__init__()
        self.setMinimumHeight(92)
        self.values = []
        self.unit = "px"

    def set_data(self, values, unit):
        self.values = sorted(values)
        self.unit = unit
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#131f1b"))
        painter.drawRoundedRect(self.rect().adjusted(0, 0, -1, -1), 6, 6)
        painter.setPen(QColor("#93b2a5"))
        if not self.values:
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "确认完整颗粒后显示粒径分布")
            return
        low, high = self.values[0], self.values[-1]
        count = min(8, max(1, int(math.sqrt(len(self.values)) + 0.5))) if high > low else 1
        bins = [0] * count
        for value in self.values:
            index = min(count - 1, int((value - low) * count / (high - low))) if count > 1 else 0
            bins[index] += 1
        left, right = 11, self.width() - 11
        top, bottom = 12, self.height() - 25
        painter.setPen(QPen(QColor("#415c51"), 1))
        painter.drawLine(left, bottom, right, bottom)
        step = (right - left) / count
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#82c4ad"))
        for index, number in enumerate(bins):
            height = (bottom - top) * number / max(bins)
            painter.drawRect(QRectF(left + index * step + 3, bottom - height, max(1, step - 6), height))
        painter.setPen(QColor("#a1bfb2"))
        painter.drawText(QRectF(left, bottom + 3, right - left, 19), Qt.AlignmentFlag.AlignLeft, display(low))
        painter.drawText(QRectF(left, bottom + 3, right - left, 19), Qt.AlignmentFlag.AlignRight, f"{display(high)} {self.unit}")


class MainWindow(
    ReviewEditMixin, ReviewExportMixin, ReviewHistoryMixin, ReviewMarksMixin, ReviewQueueMixin, ReviewViewMixin,
    QMainWindow,
):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("PetroContour")
        self.setWindowIcon(QIcon(str(ASSETS / "petrocontour.ico")))
        self.setStyleSheet(STYLESHEET)
        self.resize(1480, 920)
        self.setMinimumSize(1050, 700)
        self.project = None
        self.photo = None
        self.project_path = None
        self.analysis = None
        self.selection = None
        self.dirty = False
        self.history = []
        self.redo_history = []
        self.tools = {}
        self.metrics = {}
        self.update_timer = QTimer(self, interval=45, singleShot=True)
        self.update_timer.timeout.connect(self.recalculate)
        self._create_shell()
        self._create_menu()
        self._sync_project()

    def _create_shell(self):
        workspace = QWidget(objectName="workspace")
        self.setCentralWidget(workspace)
        layout = QVBoxLayout(workspace)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        header = frame("header")
        header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(18, 11, 16, 10)
        icon = label("")
        icon.setPixmap(self.windowIcon().pixmap(39, 39))
        header_layout.addWidget(icon)
        identity = QVBoxLayout()
        identity.setSpacing(0)
        identity.addWidget(label("PetroContour", "brand"))
        identity.addWidget(label("岩相颗粒测量工作台", "subtle"))
        header_layout.addLayout(identity)
        header_layout.addSpacing(15)
        header_layout.addStretch(1)
        self.open_btn = button("导入原图", self.choose_image)
        self.project_btn = button("打开项目", self.choose_project)
        self.save_btn = button("保存项目", self.save_current)
        self.export_btn = button("导出分析", self.export_current, "primary")
        for widget in (self.open_btn, self.project_btn, self.save_btn, self.export_btn):
            header_layout.addWidget(widget)
        layout.addWidget(header)

        content = QVBoxLayout()
        content.setContentsMargins(12, 10, 12, 8)
        layout.addLayout(content, 1)
        self.splitter = QSplitter(Qt.Orientation.Horizontal)
        self.splitter.setChildrenCollapsible(False)
        self.splitter.addWidget(self._build_left())
        self.splitter.addWidget(self._build_center())
        self.splitter.addWidget(self._build_right())
        self.splitter.setStretchFactor(1, 1)
        self.splitter.setSizes([224, 920, 310])
        content.addWidget(self.splitter, 1)

        footer = QHBoxLayout()
        footer.setContentsMargins(3, 6, 2, 0)
        self.message = label("就绪", "statusBarText")
        self.cursor_position = label("", "statusBarText")
        footer.addWidget(self.message)
        footer.addStretch(1)
        footer.addWidget(self.cursor_position)
        content.addLayout(footer)
        self.set_mode("select")

    def _build_left(self):
        panel = frame("rail")
        panel.setMinimumWidth(192)
        panel.setMaximumWidth(260)
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(13, 11, 13, 11)
        layout.setSpacing(7)
        layout.addWidget(label("标本", "section"))
        self.image_info = label("未导入图像", "subtle", True)
        layout.addWidget(self.image_info)
        self.specimen = QLineEdit(placeholderText="样品编号")
        self.target = QLineEdit(placeholderText="目标矿物或颗粒")
        self.illumination = QComboBox()
        self.illumination.addItems(["观测方式未注明", "单偏光（PPL）", "正交偏光（XPL）", "反射光", "背散射电子（BSE）", "其他"])
        layout.addWidget(self.specimen)
        layout.addWidget(self.target)
        layout.addWidget(self.illumination)
        self.specimen.editingFinished.connect(self._metadata_edited)
        self.target.editingFinished.connect(self._metadata_edited)
        self.illumination.currentTextChanged.connect(self._metadata_edited)
        layout.addSpacing(4)
        layout.addWidget(frame("rule"))
        layout.addWidget(label("分析工具", "section"))
        self.tool_group = QButtonGroup(self)
        self.tool_group.setExclusive(True)
        for mode, (name, shortcut, hint) in TOOLS.items():
            widget = button(f"{name}   {shortcut}", lambda checked=False, k=mode: self.set_mode(k), "tool", hint)
            widget.setCheckable(True)
            self.tools[mode] = widget
            self.tool_group.addButton(widget)
            layout.addWidget(widget)
        self.suggest_btn = button("阈值候选…", self.suggest, tip="按灰度生成待复核轮廓，由研究者确认。")
        self.gray_sampling_btn = button("灰度取样识别…", self.open_gray_sampling)
        self.undo_btn = button("撤销上一步", self.undo, tip="Ctrl+Z")
        layout.addWidget(self.suggest_btn)
        layout.addWidget(self.gray_sampling_btn)
        layout.addWidget(self.undo_btn)
        layout.addStretch(1)
        layout.addWidget(frame("rule"))
        layout.addWidget(button("打开岩相示例", self.open_demo, tip="橄榄玄武岩薄片 · 正交偏光"))
        return panel

    def _build_center(self):
        panel = frame("canvasShell")
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(1, 1, 1, 1)
        layout.setSpacing(0)
        bar = frame("canvasBar")
        toolbar = QHBoxLayout(bar)
        toolbar.setContentsMargins(10, 6, 7, 6)
        self.image_title = label("图像视野", "fileTitle")
        self.image_title.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        toolbar.addWidget(self.image_title, 1)
        self.zoom_label = label("—", "subtle")
        toolbar.addWidget(self.zoom_label)
        self.canvas = AnnotationCanvas()
        for text, slot, tip in [
            ("−", self.canvas.zoom_out, "缩小"), ("＋", self.canvas.zoom_in, "放大"),
            ("适合", self.canvas.fit_image, "适合窗口"), ("1:1", self.canvas.original_size, "原始像素尺寸"),
        ]:
            toolbar.addWidget(button(text, slot, tip=tip))
        layout.addWidget(bar)
        layout.addWidget(self.canvas, 1)
        canvas_footer = frame("canvasFooter")
        footer = QHBoxLayout(canvas_footer)
        footer.setContentsMargins(10, 5, 10, 5)
        self.mode_hint = label("", "subtle")
        footer.addWidget(self.mode_hint, 1)
        self.show_labels = QCheckBox("颗粒编号")
        self.show_labels.setChecked(True)
        footer.addWidget(self.show_labels)
        layout.addWidget(canvas_footer)
        self.show_labels.toggled.connect(self.canvas.set_show_labels)
        self.canvas.zoom_changed.connect(lambda v: self.zoom_label.setText(f"{v:.0%}"))
        self.canvas.cursor_changed.connect(self._cursor)
        self.canvas.image_open_requested.connect(self.choose_image)
        self.canvas.image_file_dropped.connect(lambda path: self._open_photo(Path(path)))
        self.canvas.polygon_drawn.connect(self._accept_polygon)
        self.canvas.polygon_edited.connect(self._edit_polygon)
        self.canvas.calibration_drawn.connect(self._accept_calibration)
        self.canvas.selection_changed.connect(self._select)
        self.canvas.deletion_requested.connect(self.delete_grain)
        return panel

    def _build_right(self):
        panel = frame("inspector")
        layout = QVBoxLayout(panel)
        layout.setSizeConstraint(QLayout.SizeConstraint.SetMinimumSize)
        layout.setContentsMargins(12, 11, 12, 11)
        layout.setSpacing(7)
        layout.addWidget(label("测量与统计", "section"))
        scale = frame("scaleCard")
        scale_layout = QVBoxLayout(scale)
        scale_layout.setContentsMargins(9, 6, 9, 6)
        scale_layout.setSpacing(3)
        self.scale_value = label("未标定 · 像素单位", "attention", True)
        self.roi_value = label("分析区未设置", "subtle", True)
        scale_layout.addWidget(self.scale_value)
        scale_layout.addWidget(self.roi_value)
        layout.addWidget(scale)
        grid = QGridLayout()
        grid.setSpacing(6)
        for index, (key, title) in enumerate([("complete", "完整颗粒"), ("edge", "触边颗粒"), ("fraction", "面积占比"), ("pending", "待复核")]):
            tile = frame("metric")
            box = QVBoxLayout(tile)
            box.setContentsMargins(9, 4, 9, 5)
            box.setSpacing(0)
            self.metrics[key] = label("—", "metricValue")
            box.addWidget(self.metrics[key])
            box.addWidget(label(title, "metricLabel"))
            grid.addWidget(tile, index // 2, index % 2)
        layout.addLayout(grid)
        layout.addWidget(label("等效圆直径分布", "smallTitle"))
        self.histogram = SizeHistogram()
        layout.addWidget(self.histogram)
        layout.addWidget(label("颗粒测量表", "smallTitle"))
        self.grain_table = QTableWidget(0, 4)
        self.grain_table.setHorizontalHeaderLabels(["编号", "状态", "面积", "等效径"])
        self.grain_table.verticalHeader().hide()
        self.grain_table.verticalHeader().setDefaultSectionSize(23)
        self.grain_table.horizontalHeader().setSectionResizeMode(self.grain_table.horizontalHeader().ResizeMode.Stretch)
        self.grain_table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.grain_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.grain_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.grain_table.setAlternatingRowColors(True)
        self.grain_table.itemSelectionChanged.connect(self._table_selection)
        self.grain_table.setMinimumHeight(103)
        self._build_review_controls(layout, display, STATUSES)
        layout.addWidget(self.grain_table, 1)
        self.grain_detail = label("从图像或表中选择颗粒查看测量值。", "subtle", True)
        self.grain_detail.setMinimumHeight(35)
        layout.addWidget(self.grain_detail)
        actions = QHBoxLayout()
        self.confirm_btn = button("确认颗粒", self.confirm_selected)
        self.delete_btn = button("删除颗粒", lambda: self.delete_grain(self.selection))
        actions.addWidget(self.confirm_btn)
        actions.addWidget(self.delete_btn)
        self._build_review_edit(actions)
        layout.addLayout(actions)
        self._build_review_marks(layout)
        scroll = QScrollArea(objectName="inspectorScroll")
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setMinimumWidth(340)
        scroll.setMaximumWidth(396)
        scroll.viewport().setAutoFillBackground(False)
        scroll.setWidget(panel)
        return scroll

    def _create_menu(self):
        def action(menu, title, callback, shortcut=None):
            item = QAction(title, self)
            if shortcut:
                item.setShortcut(shortcut)
            item.triggered.connect(callback)
            menu.addAction(item)
            return item

        file = self.menuBar().addMenu("文件")
        action(file, "导入原图…", self.choose_image, QKeySequence.StandardKey.Open)
        action(file, "打开项目…", self.choose_project, QKeySequence("Ctrl+Shift+O"))
        action(file, "保存项目", self.save_current, QKeySequence.StandardKey.Save)
        action(file, "项目另存为…", lambda: self.save_current(save_as=True), QKeySequence.StandardKey.SaveAs)
        action(file, "导出分析包…", self.export_current, QKeySequence("Ctrl+E"))
        file.addSeparator()
        action(file, "退出", self.close, QKeySequence.StandardKey.Quit)
        edit = self.menuBar().addMenu("分析")
        action(edit, "撤销上一步", self.undo, QKeySequence.StandardKey.Undo)
        self.redo_action = action(edit, "恢复撤销操作", self.redo, QKeySequence.StandardKey.Redo)
        for key, (title, shortcut, _) in TOOLS.items():
            action(edit, title, lambda checked=False, mode=key: self.set_mode(mode), QKeySequence(shortcut))
        edit.addSeparator()
        action(edit, "输入设备标定…", self.device_calibration)
        action(edit, "清除比例尺", self.clear_calibration)
        action(edit, "使用整图作分析区", self.clear_roi)
        action(edit, "阈值候选…", self.suggest)
        self.gray_sampling_action = action(edit, "灰度取样识别…", self.open_gray_sampling)
        edit.addSeparator()
        action(edit, "自动 CSD…", self.open_csd, QKeySequence("Ctrl+Shift+D"))
        self.review_workspace_menu = self.menuBar().addMenu("复核")
        self.build_review_view_menu(self.review_workspace_menu)
        self.review_workspace_menu.addSeparator()
        self._add_review_mark_filters(self.review_workspace_menu)
        self.history_action = action(self.review_workspace_menu, "编辑记录…", self._open_review_history)
        self._add_review_exports(self.review_workspace_menu)
        self._sync_history_controls()
        help_menu = self.menuBar().addMenu("帮助")
        action(help_menu, "打开岩相示例", self.open_demo)
        action(help_menu, "关于 PetroContour", self.about)

    def notice(self, text):
        self.message.setText(text)

    def open_gray_sampling(self):
        if self.photo is None or self.project is None:
            return
        from .gray_dialog import GraySamplingDialog

        try:
            dialog = GraySamplingDialog(self.photo, self.project.roi, self)
        except (OSError, ValueError) as error:
            self.fail("无法读取灰度图像", error)
            return
        dialog.exec()
        if dialog.exported_path:
            self.notice(f"灰度掩膜已导出：{dialog.exported_path.name}")

    def open_csd(self):
        from .csd_dialog import CsdDialog

        source = self.photo.path if self.photo is not None else None
        dialog = CsdDialog(self, source)
        dialog.exec()
        if dialog.result_paths:
            self.notice("CSD 结果已导出。")

    def fail(self, title, error):
        self.notice(title)
        QMessageBox.warning(self, title, str(error))

    def _cursor(self, position):
        self.cursor_position.setText("" if position is None else f"x {position[0]:.1f}  ·  y {position[1]:.1f} px")

    def set_mode(self, mode):
        if mode != "select" and self.project is None:
            return
        self.tools[mode].setChecked(True)
        self.canvas.set_mode(mode)
        self.mode_hint.setText(TOOLS[mode][2] if self.project else "导入二维显微图像或打开岩相示例开始分析。")

    def _allow_replace(self):
        if not self.dirty:
            return True
        answer = QMessageBox.question(
            self, "保存项目", "当前标注有未保存的修改。",
            QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Discard | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Save,
        )
        if answer == QMessageBox.StandardButton.Save:
            return self.save_current()
        return answer == QMessageBox.StandardButton.Discard

    def choose_image(self):
        path, _ = QFileDialog.getOpenFileName(self, "导入二维原图", "", IMAGE_FILTER)
        if path:
            self._open_photo(Path(path))

    def _open_photo(self, path):
        if not self._allow_replace():
            return False
        try:
            photo = open_image(path)
            project = Project(photo.path, photo_sha256(photo.path), photo.image.size, photo.source_size, photo.orientation,
                              specimen=photo.path.stem)
            self._activate(photo, project)
            self.notice("原图已导入。可先标定比例尺，再圈定有效分析区。")
            return True
        except (OSError, ValueError, RuntimeError, Image.DecompressionBombError) as error:
            self.fail("无法导入图像", error)
            return False

    def choose_project(self):
        path, _ = QFileDialog.getOpenFileName(self, "打开 PetroContour 项目", "", "PetroContour 项目 (*.pcproj)")
        if not path or not self._allow_replace():
            return
        try:
            project = load_project(Path(path))
            relinked = False
            if not project.image_path.is_file():
                replacement, _ = QFileDialog.getOpenFileName(self, "重新关联项目原图", str(Path(path).parent), IMAGE_FILTER)
                if not replacement:
                    return
                project.image_path = Path(replacement)
                relinked = True
            photo = open_image(project.image_path)
            if project.image_size and photo.image.size != project.image_size:
                raise ValueError("原图尺寸与项目记录不一致。")
            if project.sha256 and photo_sha256(project.image_path) != project.sha256:
                raise ValueError("原图校验值与项目记录不一致。请关联同一张原图。")
            self._activate(photo, project, Path(path), dirty=relinked)
            self.notice("项目已打开。")
        except (OSError, ValueError, RuntimeError, Image.DecompressionBombError) as error:
            self.fail("无法打开项目", error)

    def open_demo(self):
        if not self._allow_replace():
            return
        photo = open_image(ASSETS / "demo-thin-section.jpg")
        line = ((1122, 1004), (1234, 1004))
        project = Project(
            photo.path, photo_sha256(photo.path), photo.image.size, photo.source_size, photo.orientation,
            specimen="NJU-094 · 橄榄玄武岩", target="演示颗粒", illumination="正交偏光（XPL）",
            notes="演示轮廓为手工示意。南京大学岩石教学薄片数据，CC BY 4.0。",
            roi=Polygon(((29, 44), (1224, 46), (1258, 938), (849, 965), (35, 956))),
            calibration=Calibration.from_segment(*line, 200, "µm"), calibration_line=line,
        )
        project.add_grain(Polygon(((547, 356), (733, 326), (820, 384), (863, 454), (795, 533),
                                   (757, 618), (648, 688), (582, 766), (511, 748), (482, 656), (510, 561))))
        project.add_grain(Polygon(((174, 414), (219, 403), (239, 440), (213, 476), (165, 466), (148, 435))))
        project.add_grain(Polygon(((76, 633), (123, 632), (146, 673), (113, 707), (67, 688), (57, 661))))
        project.add_grain(Polygon(((926, 346), (960, 324), (989, 354), (974, 394), (935, 397))))
        self._activate(photo, project)
        self._select("G0001")
        self.notice("示例已打开。图中轮廓用于演示编辑和测量。")

    def _activate(self, photo, project, path=None, dirty=False):
        self.update_timer.stop()
        self.photo = photo
        self.project = project
        self.project_path = path
        self.selection = None
        self.history.clear()
        self.redo_history.clear()
        self.dirty = dirty
        self.canvas.set_image(photo.image)
        self._sync_project()
        self.set_mode("select")
        self._refresh_annotations()
        self.update_timer.stop()
        self.recalculate()

    def _sync_project(self):
        project = self.project
        for widget in (self.specimen, self.target, self.illumination):
            widget.setEnabled(project is not None)
        if project:
            with QSignalBlocker(self.specimen), QSignalBlocker(self.target), QSignalBlocker(self.illumination):
                self.specimen.setText(project.specimen)
                self.target.setText(project.target)
                self.illumination.setCurrentIndex(max(0, self.illumination.findText(project.illumination)))
            name = "橄榄玄武岩薄片 · XPL" if project.image_path == ASSETS / "demo-thin-section.jpg" else project.image_path.name
            self.image_title.setText(name)
            self.image_title.setToolTip(str(project.image_path))
            self.image_info.setText(f"{self.photo.width} × {self.photo.height} px")
        for widget in [
            *self.tools.values(), self.suggest_btn, self.gray_sampling_btn, self.gray_sampling_action,
            self.save_btn, self.export_btn,
        ]:
            widget.setEnabled(project is not None)
        self._title()
        self._refresh_details()

    def _title(self):
        stem = self.project_path.stem if self.project_path else (self.project.specimen if self.project else "")
        parts = [text for text in (stem, "PetroContour") if text]
        self.setWindowTitle(" · ".join(parts) + (" *" if self.dirty else ""))

    def _metadata_edited(self, *_):
        if not self.project:
            return
        data = (self.specimen.text().strip(), self.target.text().strip(), self.illumination.currentText() if self.illumination.currentIndex() else "")
        if data != (self.project.specimen, self.project.target, self.project.illumination):
            self.project.specimen, self.project.target, self.project.illumination = data
            self.dirty = True
            self._title()

    def _refresh_annotations(self):
        p = self.project
        if p:
            self.canvas.set_annotations(
                p.roi.points if p.roi else None,
                [(g.id, g.polygon.points, g.polygon.holes, g.confirmed) for g in p.grains],
                p.calibration_line,
                roi_holes=p.roi.holes if p.roi else (),
            )
            if self.selection not in {g.id for g in p.grains}:
                self.selection = None
            self.canvas.set_selected(self.selection)
            self.update_timer.start()
        self._sync_history_controls()

    def _accept_polygon(self, mode, points):
        if not self.project:
            return
        if mode == "review_cut":
            self._apply_review_cut(points)
            return
        if mode == "review_hole":
            self._apply_review_hole(points)
            return
        try:
            polygon = Polygon(points)
        except ValueError as error:
            self.fail("轮廓无效", error)
            return
        self._record_revision("圈定有效分析区" if mode == "roi" else "描绘颗粒")
        if mode == "roi":
            self.project.roi = polygon
            self.notice("已设置有效分析区。")
        else:
            self.selection = self.project.add_grain(polygon).id
            self.notice(f"已记录颗粒 {self.selection}。")
        self._refresh_annotations()

    def _edit_polygon(self, grain_id, points):
        for i, grain in enumerate(self.project.grains):
            if grain.id == grain_id:
                try:
                    corrected = Polygon(points, grain.polygon.holes)
                except ValueError as error:
                    self.fail("轮廓无效", error)
                    self._refresh_annotations()
                    return
                self._record_revision(f"修订 {grain_id} 顶点")
                self.project.grains[i] = replace(grain, polygon=corrected)
                self._refresh_annotations()
                return

    def _accept_calibration(self, points):
        dialog, form = self._form("比例尺标定")
        distance = self._positive(200)
        unit = self._unit_box()
        form.addRow("标尺实际长度", distance)
        form.addRow("单位", unit)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            self._refresh_annotations()
            return
        try:
            calibration = Calibration.from_segment(*points, distance.value(), unit.currentText())
        except ValueError as error:
            self.fail("比例尺无效", error)
            self._refresh_annotations()
            return
        self._record_revision()
        self.project.calibration, self.project.calibration_line = calibration, tuple(points)
        self._refresh_annotations()
        self.set_mode("select")
        self.notice("已应用比例尺。")

    def device_calibration(self):
        if not self.project:
            return
        dialog, form = self._form("设备标定")
        x_scale, y_scale = self._positive(1), self._positive(1)
        unit = self._unit_box()
        form.addRow("X 方向实际长度 / px", x_scale)
        form.addRow("Y 方向实际长度 / px", y_scale)
        form.addRow("单位", unit)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self._record_revision()
            self.project.calibration = Calibration(x_scale.value(), y_scale.value(), unit.currentText())
            self.project.calibration_line = None
            self._refresh_annotations()
            self.notice("已应用设备标定。")

    def clear_calibration(self):
        if self.project and self.project.calibration:
            self._record_revision()
            self.project.calibration = self.project.calibration_line = None
            self._refresh_annotations()
            self.notice("比例尺已清除，测量使用像素单位。")

    def clear_roi(self):
        if self.project and self.project.roi:
            self._record_revision()
            self.project.roi = None
            self._refresh_annotations()
            self.notice("当前分析区为整张图像。")

    def _form(self, title):
        dialog = QDialog(self)
        dialog.setWindowTitle(title)
        dialog.setMinimumWidth(325)
        layout = QVBoxLayout(dialog)
        form = QFormLayout()
        layout.addLayout(form)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("应用")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        return dialog, form

    @staticmethod
    def _positive(value):
        widget = QDoubleSpinBox(decimals=8, minimum=0.00000001, maximum=1000000)
        widget.setValue(value)
        return widget

    @staticmethod
    def _unit_box():
        widget = QComboBox()
        widget.addItems(["µm", "mm", "cm"])
        return widget

    def suggest(self):
        if not self.project:
            return
        dialog, form = self._form("生成待复核候选")
        threshold = QSpinBox(minimum=0, maximum=255, value=128)
        polarity = QComboBox()
        polarity.addItems(["亮颗粒", "暗颗粒"])
        minimum = QSpinBox(minimum=1, maximum=1000000, value=50)
        keep_pending = QCheckBox("保留现有待复核候选", checked=True)
        duplicate_cutoff = QSpinBox(minimum=50, maximum=100, value=90, suffix="%")
        duplicate_cutoff.setToolTip("新轮廓被单个已保留轮廓覆盖达此比例时，视为重复。")
        form.addRow("灰度阈值", threshold)
        form.addRow("目标对比", polarity)
        form.addRow("最小面积（px²）", minimum)
        form.addRow("重复覆盖阈值", duplicate_cutoff)
        form.addRow(keep_pending)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        try:
            candidates = suggest_grains(
                self.photo.image, self.project.roi, threshold.value(),
                ["bright", "dark"][polarity.currentIndex()], minimum.value(), limit=30,
            )
        except (ValueError, RuntimeError) as error:
            self.fail("候选提取失败", error)
            return
        self._apply_review_candidates(candidates, keep_pending.isChecked(), duplicate_cutoff.value() / 100)

    def _apply_review_candidates(self, candidates, keep_pending, duplicate_coverage):
        if not candidates:
            self.notice("未找到满足条件的候选。")
            return
        plan = plan_candidates(
            self.project.grains, candidates, self.photo.width, self.photo.height,
            keep_pending=keep_pending, duplicate_coverage=duplicate_coverage,
        )
        if plan.changed:
            self._record_revision("更新待复核候选")
            self.project.grains = list(plan.retained)
            for polygon in plan.additions:
                self.project.add_grain(polygon, confirmed=False)
            self._refresh_annotations()
            self.set_mode("select")
        self.notice(
            f"新增 {len(plan.additions)} 个候选，跳过 {plan.duplicate_count} 个重复项、"
            f"{plan.empty_count} 个空轮廓，替换 {plan.removed_pending} 个旧候选。"
        )

    def confirm_selected(self):
        if not self.project or not self.selection:
            return
        for i, grain in enumerate(self.project.grains):
            if grain.id == self.selection and not grain.confirmed:
                self._record_revision(f"确认 {grain.id}")
                self.project.grains[i] = replace(grain, confirmed=True)
                self._refresh_annotations()
                self.notice(f"{grain.id} 已确认。")
                return

    def delete_grain(self, grain_id):
        if not self.project or not any(g.id == grain_id for g in self.project.grains):
            return
        self._record_revision(f"删除 {grain_id}")
        self.project.grains = [g for g in self.project.grains if g.id != grain_id]
        if self.selection == grain_id:
            self.selection = None
        self._refresh_annotations()
        self.notice(f"{grain_id} 已删除。可撤销恢复。")

    def recalculate(self):
        if not self.project:
            return
        p, photo = self.project, self.photo
        try:
            self.analysis = analyze(photo.width, photo.height, p.grains, p.roi, p.calibration)
        except ValueError as error:
            self.analysis = None
            self.notice(str(error))
        if p.calibration:
            calibration = p.calibration
            self.scale_value.setText(f"已标定 · X {display(calibration.x_per_pixel)} / Y {display(calibration.y_per_pixel)} {calibration.unit}/px")
        else:
            self.scale_value.setText("未标定 · 像素单位")
        if self.analysis:
            summary = self.analysis.summary
            self.roi_value.setText(f"{'圈定区域' if p.roi else '全图'}  {display(summary.roi_area)} {summary.unit}²")
            values = {"complete": str(summary.complete_count), "edge": str(summary.edge_count),
                      "fraction": f"{summary.area_fraction:.2%}", "pending": str(summary.pending_count)}
            for key, value in values.items():
                self.metrics[key].setText(value)
            self.histogram.set_data(
                [m.equivalent_diameter for m in self.analysis.measurements
                 if m.status == "complete" and m.equivalent_diameter is not None],
                summary.unit,
            )
        else:
            self.roi_value.setText("分析区无有效像素")
            for widget in self.metrics.values():
                widget.setText("—")
            self.histogram.set_data([], "px")
        self._render_table()

    def _render_table(self):
        self._render_review_rows()
        self._refresh_details()

    def _select(self, grain_id):
        self.selection = grain_id
        self.canvas.set_selected(grain_id)
        self._select_review_row(grain_id)
        self._refresh_details()

    def _table_selection(self):
        self.selection = self._review_focus_id()
        self.canvas.set_selected(self.selection)
        self._refresh_details()

    def _refresh_details(self):
        measurement = next((m for m in self.analysis.measurements if m.grain_id == self.selection), None) if self.analysis else None
        self.confirm_btn.setEnabled(bool(measurement and measurement.status == "pending"))
        self.delete_btn.setEnabled(bool(self.selection))
        self.review_button.setEnabled(self._review_grain() is not None)
        self._sync_review_marks()
        if not measurement:
            self.grain_detail.setText("从图像或表中选择颗粒查看测量值。")
        elif measurement.status == "pending":
            self.grain_detail.setText(f"{measurement.grain_id} · 待复核。确认后参与统计。")
        else:
            unit = self.analysis.summary.unit
            self.grain_detail.setText(
                f"{measurement.grain_id}  ·  {STATUSES[measurement.status]}\n"
                f"长 / 短轴 {display(measurement.major)} / {display(measurement.minor)} {unit}   "
                f"方向 {display(measurement.angle_deg)}°"
            )

    def save_current(self, checked=False, save_as=False):
        if not self.project:
            return False
        self._metadata_edited()
        path = self.project_path
        if path is None or save_as:
            name, _ = QFileDialog.getSaveFileName(self, "保存 PetroContour 项目", f"{self.project.specimen}.pcproj", "PetroContour 项目 (*.pcproj)")
            if not name:
                return False
            path = self._destination(name, ".pcproj")
            if path is None:
                return False
        try:
            save_project(path, self.project)
        except (OSError, ValueError) as error:
            self.fail("无法保存项目", error)
            return False
        self.project_path = path
        self.dirty = False
        self._title()
        self.notice(f"项目已保存 · {path.name}")
        return True

    def export_current(self):
        if not self.project:
            return
        self._metadata_edited()
        self.update_timer.stop()
        self.recalculate()
        if not self.analysis:
            self.fail("无法导出", "请先设置有有效像素的分析区。")
            return
        path, _ = QFileDialog.getSaveFileName(self, "导出分析包", f"{self.project.specimen}-分析.zip", "分析包 (*.zip)")
        if not path:
            return
        path = self._destination(path, ".zip")
        if path is None:
            return
        try:
            export_analysis(path, self.project, self.photo.image, self.analysis)
            self.notice(f"已导出叠加图、逐粒测量表、区域汇总与轮廓数据 · {path.name}")
        except (OSError, ValueError, RuntimeError) as error:
            self.fail("导出失败", error)

    def _destination(self, name, suffix):
        chosen = Path(name)
        if chosen.suffix.lower() == suffix:
            return chosen
        target = chosen.with_name(chosen.name + suffix)
        if target.exists() and QMessageBox.question(
            self, "确认覆盖", f"{target.name} 已存在。要替换此文件吗？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        ) != QMessageBox.StandardButton.Yes:
            return None
        return target

    def about(self):
        QMessageBox.about(
            self, "关于 PetroContour",
            f"PetroContour {__version__}\n\n火成岩薄片二维颗粒测量。"
            "\n\n示例照片：南京大学岩石教学薄片显微图像数据集，CC BY 4.0。"
            "\nhttps://doi.org/10.11922/sciencedb.j00001.00097"
            "\n\n使用 Qt / PySide6（LGPL-3.0）。许可与源码位置见安装目录中的第三方说明。",
        )

    def closeEvent(self, event):
        if self._allow_replace():
            event.accept()
        else:
            event.ignore()
