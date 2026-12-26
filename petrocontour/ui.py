from bisect import bisect_left, insort
from dataclasses import dataclass, replace
import math
from pathlib import Path

from PySide6.QtCore import QRectF, Qt, QSignalBlocker, QTimer
from PySide6.QtGui import QAction, QIcon, QKeySequence, QPainter, QPen
from PySide6.QtWidgets import (
    QApplication, QButtonGroup, QCheckBox, QComboBox, QDialog, QDoubleSpinBox,
    QFileDialog, QFrame, QGridLayout, QHBoxLayout, QLabel, QLayout, QLineEdit,
    QMainWindow, QMenu, QMessageBox, QPushButton, QScrollArea, QSizePolicy, QSpinBox, QSplitter,
    QStackedWidget, QTableView, QToolButton, QVBoxLayout, QWidget,
)

from . import __version__
from .canvas import AnnotationCanvas, PreparedPaths, prepare_paths, prepare_preview
from .core import Calibration, Photo, Polygon, ReviewCache, analyze, open_image, suggest_grains
from .project_output import colors_for, open_photo_project
from .workbench import WorkbenchMixin, run_task
from .tasks import TaskRunner
from .desktop import DesktopMixin, FindButton, ToolLink
from .vector_review import VectorReviewMixin
from .minerals import choose_targets, mineral_picker
from .mineral_notes import OBSERVATION_NOTES
from .guides import form_dialog, guide_button, show_guide
from .window_frame import SurfaceDialog, WindowBar
from .project import Project, export_analysis, load_project, photo_sha256, save_project, target_names
from .practice import PHOTO, PracticeComparison, load_practice
from .review_edit import ReviewEditMixin
from .review_export import ReviewExportMixin
from .review_history import ReviewHistoryMixin
from .review_marks import ReviewMarksMixin
from .review_queue import PreparedReview, ReviewQueueMixin, prepare_review
from .review_view import ReviewViewMixin
from .area_review import AreaReviewMixin
from .theme import current_theme, remember_theme, stylesheet, tone
from .controls import BrandMark, FileLabel, ImageToolbar, ThemeButton, WithHelp, option_help


ASSETS = Path(__file__).resolve().parent / "assets"
IMAGE_FILTER = "二维岩相图像 (*.jpg *.jpeg *.png *.tif *.tiff *.bmp);;所有文件 (*)"
STATUSES = {"complete": "完整", "edge": "触边", "pending": "待复核", "outside": "区外", "empty": "空轮廓"}
TOOLS = {
    "select": ("点选颗粒 / 拖动顶点", "V", "Shift + 点选多颗 · 右击边线加点，右击顶点删除。"),
    "pan": ("平移视野", "H", "拖动图像平移，滚轮缩放。"),
    "calibrate": ("点两端标定比例尺", "S", "点图中标尺两端，输入这段线代表的实际长度。"),
    "roi": ("圈定分析区", "R", "点击添加顶点，双击或按 Enter 闭合。"),
    "grain": ("补画漏掉的颗粒", "G", "沿颗粒边界点击，双击或按 Enter 闭合。"),
}


@dataclass
class _PreparedPhoto:
    display: object
    preview: object
    paths: PreparedPaths
    cache: ReviewCache
    review: PreparedReview | None


def _prepare_photo(photo: Photo, project: Project) -> _PreparedPhoto:
    display = photo.image
    if photo.source_mode in {"I", "F"} or photo.source_mode.startswith("I;16"):
        from .gray_dialog import _display_image
        from .gray_sampling import open_gray

        display = _display_image(photo, open_gray(photo.path))
    cache = ReviewCache()
    review = None
    if project.grains:
        try:
            measured = cache.measure_all(project.grains, photo.image.size, project.roi, project.calibration)
            review = prepare_review(project, photo.image.size, cache, measured)
        except ValueError:
            # Keep invalid ROIs editable. recalculate() shows the reason.
            pass
    return _PreparedPhoto(display, prepare_preview(display), prepare_paths(project.grains, photo.image.size),
                          cache, review)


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

    def revise(self, before, after):
        if before == after:
            return
        if before is not None:
            self.values.pop(bisect_left(self.values, before))
        if after is not None:
            insort(self.values, after)
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(tone(self, "field"))
        painter.drawRoundedRect(self.rect().adjusted(0, 0, -1, -1), 6, 6)
        painter.setPen(tone(self, "muted"))
        if not self.values:
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "确认完整颗粒后显示粒径分布")
            return
        low, high = self.values[0], self.values[-1]
        count = min(8, max(1, int(math.sqrt(len(self.values)) + 0.5))) if high > low else 1
        cuts = [0] + [bisect_left(self.values, low + i*(high-low)/count) for i in range(1, count)]
        bins = [b-a for a, b in zip(cuts, [*cuts[1:], len(self.values)])]
        left, right = 11, self.width() - 11
        top, bottom = 12, self.height() - 25
        painter.setPen(QPen(tone(self, "edge"), 1))
        painter.drawLine(left, bottom, right, bottom)
        step = (right - left) / count
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(tone(self, "action"))
        for index, number in enumerate(bins):
            height = (bottom - top) * number / max(bins)
            painter.drawRect(QRectF(left + index * step + 3, bottom - height, max(1, step - 6), height))
        painter.setPen(tone(self, "muted"))
        painter.drawText(QRectF(left, bottom + 3, right - left, 19), Qt.AlignmentFlag.AlignLeft, display(low))
        painter.drawText(QRectF(left, bottom + 3, right - left, 19), Qt.AlignmentFlag.AlignRight, f"{display(high)} {self.unit}")


class MainWindow(
    DesktopMixin, WorkbenchMixin, ReviewEditMixin, ReviewExportMixin, ReviewHistoryMixin, ReviewMarksMixin, ReviewQueueMixin, ReviewViewMixin,
    AreaReviewMixin, VectorReviewMixin, QMainWindow,
):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("PetroContour")
        self.setWindowIcon(QIcon(str(ASSETS / "petrocontour.ico")))
        self.theme_key = current_theme()
        self.setStyleSheet(stylesheet(self.theme_key))
        self._initial_position = True
        available = self.screen().availableGeometry()
        self.resize(min(1480, available.width()-32), min(920, available.height()-32))
        self.setMinimumSize(1050, 575)
        self.project = None
        self._last_result = None
        self._measured = None
        self._displayed_grains = ()
        self._scene_context = None
        self._display = None
        self._is_demo = False
        self._example_windows = []
        self.photo = None
        self.project_path = None
        self.analysis = None
        self.selection = None
        self.dirty = False
        self.history = []
        self.redo_history = []
        self.tools = {}
        self.metrics = {}
        self.runner = TaskRunner(self)
        self.update_timer = QTimer(self, interval=45, singleShot=True)
        self.update_timer.timeout.connect(self.recalculate)
        self._create_shell()
        self._create_actions()
        self._sync_project()

    def showEvent(self, event):
        super().showEvent(event)
        if self._initial_position and not self.isMaximized() and not self.isFullScreen():
            self._initial_position = False
            bounds = self.screen().availableGeometry()
            self.move(bounds.center() - self.rect().center())

    def _choose_theme(self, key):
        remember_theme(key)
        for window in QApplication.topLevelWidgets():
            if isinstance(window, MainWindow):
                window.theme_key = key
                window.theme_button.select(key)
                window.setStyleSheet(stylesheet(key))

    def _create_shell(self):
        workspace = QWidget(objectName="workspace")
        self.setCentralWidget(workspace)
        layout = QVBoxLayout(workspace)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        self.bar = WindowBar(self, main=True)
        header_layout = self.bar.actions
        header_layout.addWidget(BrandMark())
        identity = QVBoxLayout()
        identity.setSpacing(0)
        brand = label("PetroContour", "brand")
        self.save_state = label("", "subtle")
        for widget in (brand, self.save_state):
            widget.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            identity.addWidget(widget)
        header_layout.addLayout(identity)
        header_layout.addSpacing(12)
        self.home_button = ToolLink("工作台", "home", lambda: self.page("home"))
        self.settings_button = ToolLink("左侧工具", "settings", self.toggle_workflow, tip="显示或隐藏左侧工具 · F4")
        self.inspector_button = ToolLink("颗粒详情", "inspector", self.toggle_inspector, tip="显示或隐藏颗粒详情 · F8")
        for control in (self.home_button, self.settings_button, self.inspector_button):
            control.setFixedSize(32, 34)
            header_layout.addWidget(control)
        self.page_title = label("工作台", "breadcrumb")
        self.page_title.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        header_layout.addWidget(self.page_title, 1)
        self.document_title = FileLabel("", objectName="document")
        self.document_title.setTextFormat(Qt.TextFormat.PlainText)
        self.document_title.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.document_title.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        header_layout.addWidget(self.document_title, 1)
        self.finder_button = FindButton(self)
        header_layout.addWidget(self.finder_button)
        self.open_btn = button("导入原图", self.choose_image)
        self.project_btn = button("打开工程", self.choose_project)
        self.save_btn = button("保存工程", self.save_current, tip="保存可继续编辑的工程文件 · Ctrl+S")
        self.export_btn = button("保存结果", self._save_current_results)
        self.results_btn = button("查看结果", self._view_results, "primary", "按当前分割计算并查看 CSD、三维晶形和测量表")
        for widget in (self.open_btn, self.project_btn, self.save_btn, self.export_btn, self.results_btn):
            header_layout.addWidget(widget)
        self.more_button = QToolButton(objectName="moreTools")
        self.more_button.setText("更多工具")
        self.more_button.setToolTip("工程另存为、读取标尺、视野定位、记录与导出")
        self.more_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        header_layout.addWidget(self.more_button)
        self.theme_button = ThemeButton()
        self.theme_button.select(self.theme_key)
        self.theme_button.chosen.connect(self._choose_theme)
        header_layout.addWidget(self.theme_button)
        layout.addWidget(self.bar)

        body = QHBoxLayout()
        body.setSpacing(0)
        layout.addLayout(body, 1)
        content = self.workspace_layout = QVBoxLayout()
        content.setSpacing(4)
        body.addLayout(content, 1)
        self.splitter = QSplitter(Qt.Orientation.Horizontal)
        self.splitter.setChildrenCollapsible(False)
        self.splitter.setHandleWidth(16)
        self.workflow = self._build_left()
        self.splitter.addWidget(self.workflow)
        self.splitter.addWidget(self._build_center())
        self.sidebar = QStackedWidget()
        self.sidebar.setMinimumWidth(352)
        self.sidebar.setMaximumWidth(405)
        self.sidebar.addWidget(QWidget())
        self.splitter.addWidget(self.sidebar)
        self.splitter.setStretchFactor(1, 1)
        self.splitter.setSizes([250, 920, 370])
        self._build_navigation(body, content)

        footer = QHBoxLayout()
        footer.setContentsMargins(14, 2, 12, 0)
        self.message = label("就绪", "statusBarText")
        self.message.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.message.setTextFormat(Qt.TextFormat.PlainText)
        self.cursor_position = label("", "statusBarText")
        footer.addWidget(self.message, 1)
        self.vector_location = button("定位 SVG", self._show_vector_location, "vectorLink")
        self.vector_location.hide()
        footer.addWidget(self.vector_location)
        footer.addWidget(self.cursor_position)
        self.author = button("中国地质大学（武汉）  周翔", self.about, "credit", "关于 PetroContour · zhouxiang@cug.edu.cn")
        footer.addSpacing(12)
        footer.addWidget(self.author)
        content.addLayout(footer)
        self.set_mode("select")

    def _section(self, title, topic):
        row = QHBoxLayout()
        row.addWidget(label(title, "section"), 1)
        row.addWidget(guide_button(self, topic))
        return row

    def _build_left(self):
        panel = frame("rail")
        layout = QVBoxLayout(panel)
        layout.setSizeConstraint(QLayout.SizeConstraint.SetMinimumSize)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(5)
        layout.addLayout(self._section("01   原图与标尺", "scale"))
        self.image_info = label("未导入图像 · 可预选矿物和观测方式", "subtle", True)
        layout.addWidget(self.image_info)
        self.specimen = QLineEdit(placeholderText="样品编号")
        self.target = mineral_picker()
        self.illumination = QComboBox()
        self.illumination.addItems(list(OBSERVATION_NOTES))
        layout.addWidget(self.specimen)
        self.metadata_layout = QVBoxLayout()
        self.metadata_layout.setContentsMargins(0, 0, 0, 0)
        layout.addLayout(self.metadata_layout)
        self.observations = QWidget()
        presets = QVBoxLayout(self.observations)
        presets.setContentsMargins(0, 0, 0, 0)
        presets.setSpacing(5)
        targets = QHBoxLayout()
        targets.setSpacing(4)
        targets.addWidget(self.target, 1)
        self.multi_btn = button("多选", lambda: choose_targets(self), tip="同时选择多种矿物或元素，用于取样分割和分类")
        targets.addWidget(self.multi_btn)
        presets.addLayout(targets)
        self.illumination.setAccessibleName("观测方式")
        self.illumination.setToolTip("点击名称选择，点行末 ⓘ 查看观测方式和分割建议。")
        presets.addWidget(option_help(self.illumination, "illumination"))
        self.specimen.editingFinished.connect(self._metadata_edited)
        self.target.currentTextChanged.connect(self._metadata_edited)
        self.illumination.currentTextChanged.connect(self._metadata_edited)
        self.tool_group = QButtonGroup(self)
        self.tool_group.setExclusive(True)
        for mode, (name, shortcut, hint) in TOOLS.items():
            widget = button(f"{name}   {shortcut}", lambda checked=False, k=mode: self.set_mode(k), "tool", hint)
            widget.setCheckable(True)
            self.tools[mode] = widget
            self.tool_group.addButton(widget)
        self.spacing_btn = button("已知每像素长度…", self.device_calibration, tip="有仪器标定值时输入实际长度，无需在图中画线")
        layout.addWidget(self.tools["calibrate"])
        layout.addWidget(WithHelp(self, self.spacing_btn, "spacing"))
        layout.addWidget(self.tools["roi"])
        layout.addWidget(frame("rule"))
        layout.addLayout(self._section("02   分割", "segment"))
        self.target_hint = label("按明暗找候选，或点取灰度样点。", "subtle", True)
        self.target_hint.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.target_hint)
        self.auto_btn = button("一键分割并计算", lambda: self._automatic(background=True), "primary",
                               "自动寻找占比较小的亮区或暗区。未标定时仅计算像素和轴比。")
        self.suggest_btn = button("按明暗或颜色分割…", self._segment_settings)
        self.gray_sampling_btn = button("点取多组灰度…", self.open_gray_sampling)
        self.gray_sampling_btn.setToolTip("每个目标可点多个灰度样点。同类连通后按颗粒测量。")
        self.mask_btn = button("导入类别或元素掩膜…", self._import_masks)
        layout.addWidget(WithHelp(self, self.auto_btn, "automatic"))
        self.segment_note = label("", "attention", True)
        layout.addWidget(self.segment_note)
        layout.addWidget(self.suggest_btn)
        layout.addWidget(self.gray_sampling_btn)
        layout.addWidget(WithHelp(self, self.mask_btn, "mask"))
        layout.addWidget(frame("rule"))
        layout.addLayout(self._section("03   复核与修订", "review"))
        for mode in ("select", "grain"):
            layout.addWidget(self.tools[mode])
        self._build_vector_tools(layout)
        history = QHBoxLayout()
        self.undo_btn = button("撤销", self.undo, tip="撤销上一步 · Ctrl+Z")
        self.redo_btn = button("恢复", self.redo, tip="恢复撤销的步骤 · Ctrl+Y")
        history.addWidget(self.undo_btn)
        history.addWidget(self.redo_btn)
        layout.addLayout(history)
        layout.addStretch(1)
        self.table_button = button("测量表作图…", self.open_tables, "vectorLink",
                                   "导入一张或多张逐颗测量表，查看粒度分布与 CSD，无需原图")
        layout.addWidget(self.table_button)
        rail = QScrollArea(objectName="workflowScroll")
        rail.setWidgetResizable(True)
        rail.setFrameShape(QFrame.Shape.NoFrame)
        rail.setMinimumWidth(240)
        rail.setMaximumWidth(255)
        rail.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        rail.setWidget(panel)
        return rail

    def _build_center(self):
        panel = frame("canvasShell")
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(1, 1, 1, 1)
        layout.setSpacing(0)
        self.canvas = AnnotationCanvas()
        self.image_bar = ImageToolbar(self.canvas, self.tools["pan"])
        self.layer = self.image_bar.layer
        self.image_title = self.image_bar.title
        self.zoom_label = self.image_bar.zoom
        self.layer.currentIndexChanged.connect(self._switch_layer)
        layout.addWidget(self.image_bar)
        layout.addWidget(self.canvas, 1)
        canvas_footer = frame("canvasFooter")
        footer = QHBoxLayout(canvas_footer)
        footer.setContentsMargins(10, 5, 10, 5)
        self.mode_hint = label("", "subtle")
        self.mode_hint.setWordWrap(True)
        footer.addWidget(self.mode_hint, 1)
        self.original_hint = label("原图仅供对照，拖动可平移。切换到叠加复核或分割图继续编辑。", "subtle", True)
        self.original_hint.hide()
        footer.addWidget(self.original_hint, 1)
        self.show_labels = QCheckBox("颗粒编号")
        self.canvas.set_show_labels(False)
        footer.addWidget(self.show_labels)
        layout.addWidget(canvas_footer)
        self.show_labels.toggled.connect(self.canvas.set_show_labels)
        self.canvas.cursor_changed.connect(self._cursor)
        self.canvas.image_open_requested.connect(self.choose_image)
        self.canvas.image_file_dropped.connect(lambda path: self._open_photo(Path(path)))
        self.canvas.tables_dropped.connect(self.open_tables)
        self.canvas.polygon_drawn.connect(self._accept_polygon)
        self.canvas.polygon_edited.connect(self._edit_polygon)
        self.canvas.ring_edited.connect(self._edit_ring)
        self.canvas.edit_hint.connect(self.notice)
        self.canvas.selection_toggled.connect(self._toggle_grain)
        self.canvas.copy_requested.connect(self._copy_vectors)
        self.canvas.paste_requested.connect(self._paste_vectors)
        self.canvas.calibration_drawn.connect(self._accept_calibration)
        self.canvas.selection_changed.connect(self._select)
        self.canvas.deletion_requested.connect(self.delete_grain)
        self.canvas.drawing_cancelled.connect(lambda: self.set_mode("select"))
        return panel

    def _switch_layer(self, _):
        chosen = self.layer.currentData()
        self.mode_hint.setVisible(chosen != "original")
        self.original_hint.setVisible(chosen == "original")
        self.canvas.set_layer(chosen)

    def _build_right(self):
        inspector = frame("inspector")
        inspector.setMinimumWidth(352)
        inspector.setMaximumWidth(405)
        pinned = layout = QVBoxLayout(inspector)
        layout.setSizeConstraint(QLayout.SizeConstraint.SetMinimumSize)
        layout.setContentsMargins(12, 11, 12, 11)
        layout.setSpacing(7)
        row = QHBoxLayout()
        row.addWidget(label("颗粒详情", "section"), 1)
        self.compare_btn = button("偏光对照", self._compare_practice, tip="在同一薄片的三张照片上对照当前轮廓")
        row.addWidget(self.compare_btn)
        self.focus_btn = button("聚焦", self.review_focus_selected)
        self.category_btn = button("设置类别", self._assign_category)
        row.addWidget(self.focus_btn)
        row.addWidget(self.category_btn)
        layout.addLayout(row)
        self.grain_detail = label("点击分割图上的颗粒查看测量值。", "detail", True)
        self.grain_detail.setTextFormat(Qt.TextFormat.PlainText)
        self.grain_detail.setMinimumHeight(55)
        layout.addWidget(self.grain_detail)
        actions = QHBoxLayout()
        self.confirm_btn = button("确认颗粒", self.confirm_selected)
        self.delete_btn = button("删除颗粒", lambda: self.delete_grain(self.selection))
        actions.addWidget(self.confirm_btn)
        actions.addWidget(self.delete_btn)
        self._build_review_edit(actions)
        layout.addLayout(actions)
        corrections = QHBoxLayout()
        self.redraw_btn = button("重新圈定", self._start_redraw, tip="画新边界替换所选颗粒的轮廓和孔洞，保留编号")
        self.split_btn = button("沿线细分", self._start_review_cut)
        self.rule_btn = button("规则细分…", self._choose_rule_split, tip="按矩形比例和方向试分，例如宽长比 1∶3 的斜长石")
        self.merge_btn = button("合并颗粒…", self._choose_review_merge, tip="Shift 点选多颗。分离的片段可保留间隙并按一颗测量。")
        for widget in (self.redraw_btn, self.split_btn, self.rule_btn, self.merge_btn):
            corrections.addWidget(widget)
        layout.addLayout(corrections)
        self._build_review_marks(layout)
        layout.addWidget(frame("rule"))
        panel = frame("overview")
        layout = QVBoxLayout(panel)
        layout.setSizeConstraint(QLayout.SizeConstraint.SetMinimumSize)
        layout.setContentsMargins(0, 0, 3, 0)
        layout.setSpacing(7)
        heading = QHBoxLayout()
        self.inspector_tabs = QButtonGroup(self)
        self.inspector_pages = QStackedWidget()
        for i, text in enumerate(("复核队列", "统计概况")):
            tab = QPushButton(text, objectName="inspectorTab", checkable=True)
            tab.setChecked(i == 0)
            tab.setCursor(Qt.CursorShape.PointingHandCursor)
            self.inspector_tabs.addButton(tab, i)
            heading.addWidget(tab, 1)
        self.inspector_tabs.idClicked.connect(self.inspector_pages.setCurrentIndex)
        self.group_settings = button("分组晶形…", self._edit_project_groups, "vectorLink",
                                     "按灰度区间、类别或选中颗粒分别设置 S、I、L 并计算")
        heading.addWidget(self.group_settings)
        pinned.addLayout(heading)
        layout.addWidget(label("工程概况  ·  全部分割", "section"))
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
        self.scope_info = label("", "attention", True)
        self.scope_info.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.scope_info)
        self.hist_title = label("等效圆直径分布", "smallTitle")
        layout.addWidget(self.hist_title)
        self.histogram = SizeHistogram()
        layout.addWidget(self.histogram)
        layout.addStretch(1)
        overview = panel
        panel = frame("overview")
        layout = QVBoxLayout(panel)
        layout.setSizeConstraint(QLayout.SizeConstraint.SetMinimumSize)
        layout.setContentsMargins(0, 0, 3, 0)
        layout.setSpacing(6)
        self.grain_table = QTableView()
        self.grain_table.verticalHeader().hide()
        self.grain_table.verticalHeader().setDefaultSectionSize(23)
        self.grain_table.horizontalHeader().setSectionResizeMode(self.grain_table.horizontalHeader().ResizeMode.Stretch)
        self.grain_table.setSelectionBehavior(QTableView.SelectionBehavior.SelectRows)
        self.grain_table.setEditTriggers(QTableView.EditTrigger.NoEditTriggers)
        self.grain_table.setAlternatingRowColors(True)
        self.grain_table.clicked.connect(self._fit_table_selection)
        self.grain_table.setToolTip("选择行可居中查看颗粒。按住 Ctrl 或 Shift 多选，可同时查看选区。")
        self.grain_table.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Ignored)
        self.grain_table.setMinimumHeight(150)
        self._build_review_controls(layout, display, STATUSES)
        layout.addWidget(self.grain_table, 1)
        for widget in (panel, overview):
            scroll = QScrollArea(objectName="inspectorScroll")
            scroll.setFrameShape(QFrame.Shape.NoFrame)
            scroll.setWidgetResizable(True)
            scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            scroll.setMinimumHeight(170)
            scroll.viewport().setAutoFillBackground(False)
            scroll.setWidget(widget)
            self.inspector_pages.addWidget(scroll)
        self.inspector = self.inspector_pages.widget(0)
        pinned.addWidget(self.inspector_pages, 1)
        return inspector

    def _create_actions(self):
        def action(menu, title, callback, shortcut=None):
            item = QAction(title, self)
            if shortcut:
                item.setShortcut(shortcut)
                self.addAction(item)
            item.triggered.connect(callback)
            if menu is not None:
                menu.addAction(item)
            return item

        action(None, "搜索操作与颗粒", self.find_command, QKeySequence("Ctrl+K"))
        action(None, "显示左侧工具", self.toggle_workflow, QKeySequence("F4"))
        action(None, "显示颗粒详情", self.toggle_inspector, QKeySequence("F8"))
        action(None, "专注复核", self.toggle_focus, QKeySequence("F11"))
        action(None, "导入原图", self.choose_image, QKeySequence.StandardKey.Open)
        action(None, "打开工程", self.choose_project, QKeySequence("Ctrl+Shift+O"))
        action(None, "保存工程", self.save_current, QKeySequence.StandardKey.Save)
        action(None, "保存结果", self._save_current_results, QKeySequence("Ctrl+E"))
        action(None, "查看结果", self._view_results, QKeySequence("Ctrl+Shift+D"))
        action(None, "撤销", self.undo, QKeySequence.StandardKey.Undo)
        self.redo_action = action(None, "恢复", self.redo, QKeySequence.StandardKey.Redo)
        for key, (title, shortcut, _) in TOOLS.items():
            action(None, title, lambda checked=False, mode=key: self.set_mode(mode), QKeySequence(shortcut))
        more = QMenu(self.more_button)
        self.more_button.setMenu(more)
        self.save_as_action = action(more, "工程另存为…", lambda: self.save_current(save_as=True),
                                     QKeySequence("Ctrl+Shift+S"))
        self.export_action = action(more, "另存已确认颗粒分析包…", self.export_current)
        self.svg_menu = more.addMenu("另存可编辑 SVG 轮廓")
        action(self.svg_menu, "无编号 · 每颗一条路径…", self._save_svg)
        action(self.svg_menu, "带编号 · 编号文字独立…", lambda: self._save_svg(labels=True))
        more.addSeparator()
        self.scale_menu = more.addMenu("标尺与区域")
        action(self.scale_menu, "读取分析区和标尺（JSON）…", self._import_roi)
        action(self.scale_menu, "清除比例尺", self.clear_calibration)
        action(self.scale_menu, "使用整图作分析区", self.clear_roi)
        self.find_action = action(more, "补找亮暗颗粒…", self.suggest)
        self.review_workspace_menu = more.addMenu("定位与图层")
        self.build_review_view_menu(self.review_workspace_menu)
        self.records_menu = more.addMenu("筛选与导出")
        self._add_review_mark_filters(self.records_menu)
        self._add_review_exports(self.records_menu)
        self.history_action = action(more, "编辑记录…", self._open_review_history)
        self._sync_history_controls()
        more.addSeparator()
        action(more, "操作示例", self._guide_for_tool, QKeySequence("F1"))
        action(more, "关于 PetroContour", self.about)

    def _guide_for_tool(self):
        mode = self.canvas._mode
        if mode in {"area_box", "area_polygon"} or (mode == "select" and self._review_scope_ids is not None):
            show_guide(self, "areas")
            return
        topic = "review" if mode in {"redraw", "grain", "review_cut", "review_hole"} or (
            mode == "select" and self.selection) else "scale"
        if mode == "select" and not self.selection and self.project and self.project.calibration:
            topic = "scope" if self.project.grains else "segment"
        show_guide(self, topic)

    def notice(self, text):
        self.message.setText(text)
        self.message.setToolTip(text)

    def open_gray_sampling(self):
        if self.photo is None or self.project is None:
            return
        from .gray_dialog import GraySamplingDialog

        try:
            dialog = GraySamplingDialog(self.photo, self.project.roi, self, apply=self._apply_samples,
                                        targets=self.project.targets)
            dialog.restore_samples(self.project.segmentation)
        except (OSError, ValueError) as error:
            self.fail("无法读取灰度图像", error)
            return
        if dialog.exec() != QDialog.DialogCode.Accepted and dialog.exported_path:
            self.notice(f"灰度掩膜已导出：{dialog.exported_path.name}")
        dialog.deleteLater()

    def open_tables(self, paths=None):
        from .table_dialog import TableDialog

        if getattr(self, "_table_dialog", None) is None:
            self._table_dialog = TableDialog(self)
        dialog = self._table_dialog
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()
        if paths:
            dialog.read_files(paths)
        return dialog

    def open_csd(self):
        from .csd_dialog import CsdDialog

        dialog = CsdDialog(self)
        dialog.exec()
        if dialog.open_in_project:
            kind, source = dialog.open_in_project
            if kind == "project":
                self._open_project(source)
            else:
                self._open_photo(source)
        elif dialog.result_paths:
            self.notice("CSD 结果已导出。")
        dialog.deleteLater()

    def fail(self, title, error):
        self.notice(title)
        QMessageBox.warning(self, title, str(error))

    def _cursor(self, position):
        self.cursor_position.setText("" if position is None else f"x {position[0]:.1f}  ·  y {position[1]:.1f} px")

    def set_mode(self, mode):
        if mode != "select" and self.project is None:
            return
        if mode not in ("select", "pan"):
            self._show_annotations()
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
        target, illumination = self._observation_fields() if self.project is None else ("", "")

        def load():
            photo = open_image(Path(path).resolve())
            project = Project(photo.path, photo_sha256(photo.path), photo.image.size, photo.source_size, photo.orientation,
                              specimen=photo.path.stem, target=target, illumination=illumination)
            project_file = error_text = None
            if photo.path == PHOTO:
                message = "已打开内置原图。请另存工程以保留修改。"
            else:
                try:
                    project, project_file, action = open_photo_project(project)
                    step = "点击颗粒查看测量与类别。" if project.grains else "可先标定比例尺，再圈定有效分析区。"
                    message = f"{action} · {project_file.name}　{step}"
                except (OSError, ValueError) as error:
                    error_text = str(error)
                    message = "原图旁无法创建工程，可继续操作。请点“保存工程”另选目录。"
            return photo, project, project_file, message, error_text, _prepare_photo(photo, project)

        loaded = run_task(self, "正在读取原图、校验工程并生成预览…", load, error_title="无法导入图像")
        if loaded is None:
            return False
        photo, project, project_file, message, error_text, prepared = loaded
        self._activate(photo, project, project_file, dirty=error_text is not None, prepared=prepared)
        self.notice(f"已恢复 {self.area_picker.currentText()} · {self.selection or '暂无选中颗粒'}"
                    if self._review_scope_ids is not None and not error_text else message)
        if error_text is not None:
            self.message.setToolTip(error_text)
        return True

    def choose_project(self):
        path, _ = QFileDialog.getOpenFileName(self, "打开 PetroContour 项目", "", "PetroContour 项目 (*.pcproj)")
        if path:
            self._open_project(Path(path))

    def _open_project(self, path):
        if not path or not self._allow_replace():
            return
        project = run_task(self, "正在读取工程轮廓…", lambda: load_project(Path(path)), error_title="无法打开项目")
        if project is None:
            return
        relinked = not project.image_path.is_file()
        if relinked:
            replacement, _ = QFileDialog.getOpenFileName(self, "重新关联项目原图", str(Path(path).parent), IMAGE_FILTER)
            if not replacement:
                return
            project.image_path = Path(replacement).resolve()

        def load():
            photo = open_image(project.image_path)
            if project.image_size and photo.image.size != project.image_size:
                raise ValueError("原图尺寸与项目记录不一致。")
            if project.sha256 and photo_sha256(project.image_path) != project.sha256:
                raise ValueError("原图校验值与项目记录不一致。请关联同一张原图。")
            return photo, _prepare_photo(photo, project)

        loaded = run_task(self, "正在校验原图并恢复颗粒测量…", load, error_title="无法打开项目")
        if loaded is None:
            return
        photo, prepared = loaded
        template = Path(path).resolve() == PHOTO.with_suffix(".pcproj")
        self._activate(photo, project, None if template else Path(path), dirty=relinked, prepared=prepared)
        self.notice(f"已恢复 {self.area_picker.currentText()} · {self.selection or '暂无选中颗粒'}"
                    if self._review_scope_ids is not None else "项目已打开。")

    def open_example(self):
        example = MainWindow()
        example.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self._example_windows.append(example)
        example.destroyed.connect(lambda: self._example_windows.remove(example))
        example.resize(self.size())
        example.show()
        example.open_demo()
        return example

    def open_demo(self):
        if self.project:
            return self.open_example()
        try:
            photo, project = load_practice()
        except (OSError, ValueError) as error:
            self.fail("无法打开练习工程", error)
            return
        self._activate(photo, project)
        self._select("G0001")
        self.notice("练习仅标出 4 个截面。点右侧“偏光对照”核对外缘，统计仅供练习。")

    def _compare_practice(self):
        grain = self._review_grain()
        if self._is_demo and grain:
            try:
                PracticeComparison(self, grain).open()
            except (OSError, ValueError) as error:
                self.fail("无法对照练习薄片", error)

    def _activate(self, photo, project, path=None, dirty=False, *, prepared=None):
        # The review panel and its models are only needed after opening a
        # project. Keep the same widgets and signal connections on later loads.
        if self.sidebar.count() == 1:
            self.sidebar.addWidget(self._build_right())
            self._build_area_controls()
        retired = []
        if len(self.canvas._grains) > 4096:
            # Only immutable values. Keep widgets, projects, photos and undo
            # histories on the GUI thread and release them at the switch.
            retired.extend(self.canvas._grains.values())
            retired.extend(self._review_cache._entries.values())
            retired.extend(self.grain_table.model().rows)
        self.update_timer.stop()
        self._last_result = None
        self.analysis = None
        self._is_demo = photo.path == PHOTO
        self.inspector_tabs.button(int(self._is_demo)).click()
        prepared = prepared or _prepare_photo(photo, project)
        self._review_cache = prepared.cache
        self._automatic_source = None
        self._measured = None
        self._displayed_grains = ()
        self._reset_filters()
        self.layer.setCurrentIndex(1)
        self.inspector.verticalScrollBar().setValue(0)
        self._display = prepared.display
        self.photo = photo
        self.project = project
        self.vector_location.hide()
        self._review_scope_ids = None
        self._track_project(path)
        self.selection = None
        self.history.clear()
        self.redo_history.clear()
        self.dirty = dirty
        self.canvas.set_image(self._display, preview=prepared.preview)
        self._sync_project()
        self.set_mode("select")
        self._refresh_annotations(prepared=prepared.paths, resume=True)
        self.update_timer.stop()
        self.recalculate(prepared=prepared.review)
        if retired:
            self.runner.retire_buffers(retired)
        if self._review_scope_ids is not None:
            self._locate_area()

    @staticmethod
    def _file_stamp(path):
        if path is None:
            return None
        try:
            stat = path.stat()
            return stat.st_ino, stat.st_size, stat.st_mtime_ns
        except OSError:
            return None

    def _track_project(self, path):
        self.project_path = path
        self._project_stamp = self._file_stamp(path)

    def _write_project(self, path):
        if path.resolve() == PHOTO.with_suffix(".pcproj"):
            raise ValueError("请另存练习工程，保留内置轮廓以便下次练习。")
        if path.is_symlink() or path.resolve() == self.photo.path.resolve():
            raise ValueError("请选择独立的工程文件，不能覆盖原图或符号链接。")
        if path == self.project_path and self._file_stamp(path) != self._project_stamp:
            raise ValueError("此工程已在其他位置修改或移动。请用“更多工具”中的“工程另存为”保留当前版本。")
        project = self.project
        run_task(self, "正在保存工程与复核轮廓…", lambda: save_project(path, project), error_title=None)
        self._track_project(path)
        self.dirty = False
        self._title()

    def _show_segment_settings(self):
        settings = self.project.segmentation if self.project else {}
        excluded = settings.get("excluded_by_capacity")
        self.segment_note.setVisible(bool(excluded))
        self.segment_note.setTextFormat(Qt.TextFormat.PlainText)
        if excluded:
            self.segment_note.setText(
                f"最小面积自动调至 {settings.get('min_area_px')} px²，另排除 {excluded:,} 个小候选。"
                "细粒研究请缩小分析区或手动分割。"
            )

    def _sync_project(self):
        project = self.project
        self._show_segment_settings()
        self.sidebar.setCurrentIndex(int(project is not None))
        if project:
            self._enter_project()
        self.specimen.setEnabled(project is not None)
        if project:
            with QSignalBlocker(self.specimen), QSignalBlocker(self.target), QSignalBlocker(self.illumination):
                self.specimen.setText(project.specimen)
                self.target.setCurrentIndex(self.target.findText(project.target))
                self.target.setEditText(project.target)
                self.target.lineEdit().setCursorPosition(0)
                self._target_summary()
                self.illumination.setCurrentIndex(max(0, self.illumination.findText(project.illumination)))
            name = "橄榄玄武岩薄片 · XPL" if self._is_demo else project.image_path.name
            self.image_title.setText(name)
            self.image_title.setToolTip(str(project.image_path))
            self.image_bar.setToolTip(str(project.image_path))
            self.image_info.setText(f"{self.photo.width} × {self.photo.height} px")
        for widget in [
            *self.tools.values(), self.suggest_btn, self.gray_sampling_btn, self.save_as_action, self.export_action,
            self.find_action, self.svg_menu, self.scale_menu, self.review_workspace_menu, self.records_menu,
            self.save_btn, self.spacing_btn, self.auto_btn, self.mask_btn, self.layer, self.vector_btn,
        ]:
            widget.setEnabled(project is not None)
        self._title()
        self._update_result_state()
        self._sync_task()
        if project:
            self._refresh_details()

    def _title(self):
        stem = self.project.specimen or self.project.image_path.name if self.project else ""
        parts = [text for text in (stem, "PetroContour") if text]
        self.setWindowTitle(" · ".join(parts) + (" *" if self.dirty else ""))
        state = "岩相粒度分析"
        if self.project:
            state = "已保存" if self.project_path else "练习工程" if self._is_demo else "未保存"
            if self.dirty:
                state = "有未保存修改" if self.project_path else "请另存工程"
        self.save_state.setText(f"v{__version__}   ·   {state}")
        self.save_state.setObjectName("attention" if self.dirty else "subtle")
        self.save_state.style().polish(self.save_state)
        self.document_title.setText(self.project_path.name if self.project_path else stem)
        self.save_btn.setToolTip("保存工程 · Ctrl+S" + (f"\n{self.project_path}" if self.project_path else ""))

    def _observation_fields(self):
        return (self.target.currentText().strip(),
                self.illumination.currentText() if self.illumination.currentIndex() > 0 else "")

    def _target_summary(self):
        names = target_names(self.target.currentText())
        self.target.setToolTip(("目标 · " + "、".join(names)) if names else "可搜索或输入矿物、元素。点多选添加多个目标。")
        self.multi_btn.setText(f"多选 {len(names)}" if len(names) > 1 else "多选")
        self.gray_sampling_btn.setText("按矿物取样分割…" if names else "点取多组灰度…")
        self.auto_btn.setText("按明暗自动分割" if names else "一键分割并计算")
        self.target_hint.setText(f"已选 {len(names)} 个目标。按矿物取样可分类，自动分割只区分明暗。"
                                 if names else "按明暗找候选，或点取灰度样点。")
        self.target_hint.setToolTip("、".join(names))

    def _metadata_edited(self, *_):
        self._target_summary()
        if not self.project:
            self.image_info.setText("已预选 · 仅用于新建工程" if any(self._observation_fields())
                                    else "未导入图像 · 可预选矿物和观测方式")
            return
        data = (self.specimen.text().strip(), *self._observation_fields())
        if data != (self.project.specimen, self.project.target, self.project.illumination):
            self.project.specimen, self.project.target, self.project.illumination = data
            self._last_result = None
            self._update_result_state()
            self.dirty = True
            self._title()

    def _rebuild_review(self):
        """Run expensive batch changes, scale changes and history restores off the UI thread."""
        self.update_timer.stop()
        project = self.project
        snapshot = replace(project, grains=list(project.grains))
        before = self._displayed_grains
        scene = self.canvas.prepared_scene()
        cache = self._review_cache.fork()
        size = self.photo.image.size

        def prepare():
            paths = scene.with_statuses(before, snapshot.grains, size)
            try:
                measured = cache.measure_all(snapshot.grains, size, snapshot.roi, snapshot.calibration)
            except ValueError:
                return paths, None  # Keep an empty/invalid ROI editable, as on load.
            return paths, prepare_review(snapshot, size, cache, measured)

        result = run_task(self, "正在更新复核队列与测量结果…", prepare)
        if self.project is not project or project != snapshot:
            return True  # A more recent project/display won the race.
        if result is None:
            return False
        paths, review = result
        self._review_cache = cache
        self._refresh_annotations(prepared=paths)
        self.update_timer.stop()
        self.recalculate(prepared=review)
        return True

    def _refresh_annotations(self, *, prepared=None, resume=False):
        self._last_result = None
        p = self.project
        self._show_segment_settings()
        if p:
            if p.options.groups:
                from .shape_groups import update_manual_groups
                update_manual_groups(p)
            if prepared is None and not resume and self._revise_collection():
                return True
            if prepared is None and not resume and len(p.grains) >= 512 and self._rebuild_review():
                return True
            self._scene_context = p.roi, p.calibration, p.calibration_line
            if prepared is None:
                palette = colors_for(p.grains)
                self.canvas.set_colors({g.id: palette[g.category] for g in p.grains})
            self.canvas.set_annotations(
                p.roi.points if p.roi else None,
                ((g.id, g.polygon.points, g.polygon.rings[1:], g.confirmed) for g in p.grains),
                p.calibration_line,
                roi_holes=p.roi.holes if p.roi else (),
                prepared=prepared,
            )
            self._review_positions = self.canvas._index.rank
            if self.selection not in self._review_positions:
                self.selection = None
            self._sync_area_scope(resume=resume)
            self.canvas.set_selected(self.selection, self._selected_review_ids() if self.selection else ())
            self.update_timer.start()
        self._sync_history_controls()
        self._update_result_state()

    def _accept_polygon(self, mode, points):
        if not self.project:
            return
        if mode in ("area_box", "area_polygon"):
            self._accept_area(points)
            return
        if mode == "review_cut":
            self._apply_review_cut(points)
            return
        if mode == "review_hole":
            self._apply_review_hole(points)
            return
        if mode == "redraw":
            self._finish_redraw(points)
            return
        try:
            polygon = Polygon(points)
        except ValueError as error:
            self.fail("轮廓无效", error)
            return
        if mode == "grain" and not self._polygon_in_area(polygon):
            self.notice("新轮廓的中心在本组之外，尚未添加。请切回「全图」后补画，或在本组内重新描边。")
            return
        self._record_revision("圈定有效分析区" if mode == "roi" else "描绘颗粒")
        if mode == "roi":
            self.project.roi = polygon
            self.notice("已设置有效分析区。")
        else:
            lead = self._review_grain()
            targets = self.project.targets
            category = lead.category if lead else (targets[0][:80] if len(targets) == 1 else "未分类")
            self.selection = self.project.add_grain(polygon, category=category).id
            self._select_review_row(self.selection)
            self.notice(f"已记录颗粒 {self.selection}。")
        self.set_mode("select")
        self._refresh_annotations()

    def _edit_polygon(self, grain_id, points):
        self._edit_ring(grain_id, 0, points)

    def _edit_ring(self, grain_id, ring_index, points):
        from .review_geometry import edit_ring

        i = self._grain_position(grain_id)
        if i is None:
            return
        grain = self.project.grains[i]
        try:
            corrected = edit_ring(grain.polygon, ring_index, points, *self.photo.image.size)
        except ValueError as error:
            self.fail("轮廓无效", error)
            self.canvas.set_selected(self.selection, self._selected_review_ids())
            return
        self._record_revision(f"修订 {grain_id} 顶点", changed_id=grain_id)
        self.project.grains[i] = replace(grain, polygon=corrected, confirmed=False)
        if not self._revise_one(i, grain):
            self._refresh_annotations()

    def _accept_calibration(self, points):
        dialog, form = self._form("比例尺标定", "scale")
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
        dialog, form = self._form("输入每个像素代表的实际长度", "scale")
        current = self.project.calibration
        x_scale = self._positive(current.x_per_pixel if current else 1)
        y_scale = self._positive(current.y_per_pixel if current else 1)
        unit = self._unit_box()
        if current:
            if unit.findText(current.unit) < 0:
                unit.addItem(current.unit)
            unit.setCurrentText(current.unit)
        form.addRow(QLabel("例如 100 个像素代表 50 µm，每像素填 0.5，单位选 µm。", wordWrap=True))
        same = QCheckBox("横纵比例相同", checked=x_scale.value() == y_scale.value())
        same.toggled.connect(y_scale.setDisabled)
        y_scale.setDisabled(same.isChecked())
        x_scale.valueChanged.connect(lambda v: y_scale.setValue(v) if same.isChecked() else None)
        same.toggled.connect(lambda checked: y_scale.setValue(x_scale.value()) if checked else None)
        form.addRow("横向每像素长度", x_scale)
        form.addRow("纵向每像素长度", y_scale)
        form.addRow(same)
        form.addRow("单位", unit)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self._record_revision()
            self.project.calibration = Calibration(x_scale.value(), y_scale.value(), unit.currentText())
            self.project.calibration_line = None
            self._refresh_annotations()
            self.notice(f"已应用标定 · 横向 {x_scale.value():g}，纵向 {y_scale.value():g} {unit.currentText()}/px。")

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

    def _import_roi(self):
        if not self.project:
            return
        from .csd_workflow import _image_roi, _scale

        path, _ = QFileDialog.getOpenFileName(self, "读取分析区和可选标尺", str(self.photo.path.parent), "分析区 (*.json)")
        if not path:
            return
        try:
            roi, scale = _image_roi(Path(path), self.photo, False)
            calibration = _scale(scale) if scale is not None else None
            analyze(self.photo.width, self.photo.height, [], roi)
        except (ValueError, TypeError, OSError, KeyError) as error:
            self.fail("无法读取分析区", error)
            return
        self._record_revision("读取分析区与标尺")
        self.project.roi = roi
        if calibration:
            self.project.calibration = calibration
            self.project.calibration_line = None
        self._refresh_annotations()
        self.notice("已读取分析区和标尺。" if calibration else "已读取分析区，保留当前标尺。")

    def _form(self, title, topic="review"):
        return form_dialog(self, title, topic)

    @staticmethod
    def _positive(value):
        widget = QDoubleSpinBox(decimals=8, minimum=0.00000001, maximum=1000000)
        widget.setValue(value)
        return widget

    @staticmethod
    def _unit_box():
        widget = QComboBox()
        widget.addItems(["µm", "mm", "cm", "nm", "m"])
        return widget

    def suggest(self):
        if not self.project:
            return
        dialog, form = self._form("补找亮暗颗粒", "segment")
        form.addRow(QLabel("在已有轮廓基础上补找，新增颗粒列为待复核。已确认颗粒始终保留。", wordWrap=True))
        resolution = QComboBox()
        resolution.addItems(["原图 · 检查全部符合条件的颗粒", "缩略图 · 快速补找至多 30 颗"])
        form.addRow("查漏方式", resolution)
        threshold = QSpinBox(minimum=0, maximum=255, value=128)
        polarity = QComboBox()
        polarity.addItems(["亮颗粒", "暗颗粒"])
        minimum = QSpinBox(minimum=1, maximum=1000000, value=50)
        keep_pending = QCheckBox("保留现有待复核候选", checked=True)
        if self._review_scope_ids is not None:
            keep_pending.setEnabled(False)
            form.addRow(QLabel("当前只追加中心在本组内的候选。替换全图候选请先切回「全图」。", wordWrap=True))
        duplicate_cutoff = QSpinBox(minimum=50, maximum=100, value=90, suffix="%")
        duplicate_cutoff.setToolTip("新轮廓被单个已保留轮廓覆盖达此比例时，视为重复。")
        form.addRow("灰度阈值", threshold)
        form.addRow("目标对比", polarity)
        form.addRow("最小面积（px²）", minimum)
        form.addRow("重复覆盖阈值", duplicate_cutoff)
        form.addRow(keep_pending)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        image, roi = self._display, self.project.roi
        cutoff, method, area = threshold.value(), ["bright", "dark"][polarity.currentIndex()], minimum.value()
        quick = resolution.currentIndex() == 1

        def find():
            if quick:
                return suggest_grains(image, roi, cutoff, method, area, limit=30)
            from .csd_segmentation import SegmentationConfig
            from .segmentation import segment_photo

            outlines, _ = segment_photo(image, roi, SegmentationConfig(method, cutoff, area))
            return [polygon for _, polygon in outlines]

        self._apply_review_candidates(find, keep_pending.isChecked(), duplicate_cutoff.value() / 100)

    def _apply_review_candidates(self, candidates, keep_pending, duplicate_coverage):
        from .review_candidates import candidates_in_group, plan_candidates

        p, size = self.project, self.photo.image.size
        state, existing = p.review_areas, tuple(p.grains)

        def check():
            proposed = candidates() if callable(candidates) else candidates
            local = candidates_in_group(proposed, state)
            if not local:
                return False
            return plan_candidates(existing, local, *size, keep_pending=keep_pending or state.active is not None,
                                   duplicate_coverage=duplicate_coverage)

        plan = run_task(self, "正在补找颗粒并核对重复范围…", check, cancellable=True)
        if plan is None:
            return
        if not plan:
            self.notice("未找到满足条件的候选。")
            return
        if self.project is not p or existing != tuple(p.grains) or state != p.review_areas:
            self.notice("工程已更新，未追加候选。请重新补找。")
            return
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
        if len(self._selected_review_ids()) > 1:
            self._batch_confirm_review_rows()
            return
        i = self._grain_position(self.selection)
        if i is not None and not self.project.grains[i].confirmed:
            grain = self.project.grains[i]
            self._record_revision(f"确认 {grain.id}", changed_id=grain.id)
            self.project.grains[i] = replace(grain, confirmed=True)
            immediate = self._revise_one(i, grain)
            if not immediate:
                self._refresh_annotations()
            self.notice(f"{grain.id} 已确认。")
            return immediate

    def delete_grain(self, grain_id):
        if not self.project or not any(g.id == grain_id for g in self.project.grains):
            return
        if grain_id == self.selection and len(self._selected_review_ids()) > 1:
            self._batch_delete_review_rows()
            return
        self._record_revision(f"删除 {grain_id}")
        self.project.grains = [g for g in self.project.grains if g.id != grain_id]
        if self.selection == grain_id:
            self.selection = None
        self._refresh_annotations()
        self.notice(f"{grain_id} 已删除。可撤销恢复。")

    def recalculate(self, *, prepared=None):
        if not self.project:
            return
        self._displayed_grains = tuple(self.project.grains)
        if prepared:
            self.analysis, self._measured = prepared.confirmed, prepared.measured
            self._refresh_summary(diameters=prepared.diameters)
            self._render_table(prepared=prepared)
            self._update_result_state()
            return
        p, photo = self.project, self.photo
        try:
            self.analysis = analyze(photo.width, photo.height, p.grains, p.roi, p.calibration, cache=self._review_cache)
            if not self.analysis.summary.pending_count:
                self._measured = self.analysis
            elif self._last_result and self._last_result.grains == tuple(p.grains):
                self._measured = self._last_result.analysis
            else:
                self._measured = self._review_cache.measure_all(p.grains, photo.image.size, p.roi, p.calibration)
        except ValueError as error:
            self.analysis = None
            self._measured = None
            self.notice(str(error))
        self._refresh_summary()
        self._render_table()
        self._update_result_state()

    def _refresh_summary(self, changed=None, *, diameters=None):
        p = self.project
        if p.calibration:
            calibration = p.calibration
            self.scale_value.setText(f"已标定 · X {display(calibration.x_per_pixel)} / Y {display(calibration.y_per_pixel)} {calibration.unit}/px")
        else:
            self.scale_value.setText("未标定 · 像素单位")
        if self.analysis:
            summary = self._measured.summary
            self.hist_title.setText("等效圆直径 · 全部分割（含待复核）" if self.analysis.summary.pending_count else "等效圆直径分布")
            self.roi_value.setText(f"{'圈定区域' if p.roi else '全图'}  {display(summary.roi_area)} {summary.unit}²")
            values = {"complete": str(summary.complete_count), "edge": str(summary.edge_count),
                      "fraction": f"{summary.area_fraction:.2%}", "pending": str(self.analysis.summary.pending_count)}
            for key, value in values.items():
                self.metrics[key].setText(value)
            if changed:
                self.histogram.revise(*changed)
            elif diameters is not None:
                self.histogram.set_data(diameters, summary.unit)
            else:
                self.histogram.set_data(
                    [m.equivalent_diameter for m in self._measured.measurements
                     if m.status == "complete" and m.equivalent_diameter is not None],
                    summary.unit,
                )
        else:
            self.roi_value.setText("分析区无有效像素")
            for widget in self.metrics.values():
                widget.setText("—")
            self.histogram.set_data([], "px")

    def _render_table(self, *, prepared=None):
        if self.project is None:
            return
        self._render_review_rows(prepared=prepared)
        self.canvas.set_selected(self.selection, self._selected_review_ids() if self.selection else ())
        self._refresh_details()

    def _select(self, grain_id):
        if grain_id:
            if self._review_scope_ids is not None and grain_id not in self._review_scope_ids:
                self._switch_area(next((k for k, group in self._area_groups.items() if grain_id in group), None))
            self._show_annotations()
            self.inspector.verticalScrollBar().setValue(0)
        self.selection = grain_id
        self.canvas.set_selected(grain_id)
        self._select_review_row(grain_id)
        self._refresh_details()

    def _toggle_grain(self, grain_id):
        if self._review_scope_ids is not None and grain_id not in self._review_scope_ids:
            return
        selected = set(self._selected_review_ids())
        if self.selection:
            selected.add(self.selection)
        selected.symmetric_difference_update({grain_id})
        if selected.difference(self._review_rows_by_id):
            self._reset_filters()
            self.update_timer.stop()
            self.recalculate()
        # The first pick remains the lead grain when merging multiple fragments.
        if self.selection not in selected:
            self.selection = next((g.id for g in self.project.grains if g.id in selected), None)
        self._select_review_row(self.selection, selected)
        self.canvas.set_selected(self.selection, selected)
        self._refresh_details()
        self.inspector.verticalScrollBar().setValue(0)

    def _table_selection(self):
        self.selection = self._review_focus_id()
        self.canvas.set_selected(self.selection, self._selected_review_ids())
        self._refresh_details()
        self._fit_table_selection()
        if self.selection:
            QTimer.singleShot(0, self._reveal_table_selection)

    def _reveal_table_selection(self):
        # The pinned details can grow after a selection and move the last visible row.
        row = self._review_rows_by_id.get(self.selection)
        if row is None:
            return
        table = self.grain_table
        index = table.model().index(row, 0)
        table.scrollTo(index)
        box = table.visualRect(index)
        center = table.viewport().mapTo(self.inspector.widget(), box.center())
        self.inspector.ensureVisible(center.x(), center.y(), 0, box.height() // 2 + 4)

    def _fit_table_selection(self):
        if self.selection:
            self._show_annotations()
            self.canvas.fit_grains(self._selected_review_ids())

    def _refresh_details(self):
        grain = self._review_grain()
        self._remember_area_position()
        selected = set(self._selected_review_ids()) if grain else set()
        multiple = len(selected) > 1
        self.confirm_btn.setText("确认所选" if multiple else "确认颗粒")
        self.delete_btn.setText("删除所选" if multiple else "删除颗粒")
        self.merge_btn.setText("合并所选…" if multiple else "合并颗粒…")
        self.compare_btn.setVisible(self._is_demo)
        self.compare_btn.setEnabled(grain is not None)
        measurement = None
        if grain and self._measured:
            i = self._grain_position(grain.id)
            rows = self._measured.measurements
            if i is not None and i < len(rows) and rows[i].grain_id == grain.id:
                measurement = rows[i]
            else:
                measurement = next((m for m in rows if m.grain_id == grain.id), None)
        self.confirm_btn.setEnabled(bool(grain and not grain.confirmed))
        for widget in (self.delete_btn, self.review_button, self.redraw_btn, self.split_btn, self.focus_btn, self.category_btn):
            widget.setEnabled(grain is not None)
        scope = self._review_scope_ids
        self.merge_btn.setEnabled(bool(grain and len(self.project.grains if scope is None else scope) > 1))
        self.rule_btn.setEnabled(bool(grain and not multiple))
        self._sync_review_marks()
        if multiple:
            pending = sum(not g.confirmed for g in self.project.grains if g.id in selected)
            self.confirm_btn.setEnabled(bool(pending))
            self.redraw_btn.setEnabled(False)
            self.split_btn.setEnabled(False)
            self.grain_detail.setText(f"已选 {len(selected)} 颗 · 主颗粒 {grain.id} · 待复核 {pending} 颗\n"
                                      "可批量设置类别、确认、删除或合并。Shift 点选可增减。")
            return
        if not grain:
            self.grain_detail.setText("点击图中任意颗粒，查看面积、轴长和类别。\n可直接调整顶点或重新圈定。")
            return
        text = f"{grain.id}  ·  {grain.category}  ·  {'已确认' if grain.confirmed else '待复核'}"
        if grain.polygon.islands:
            text += f"  ·  {len(grain.polygon.parts)} 个片段"
        if measurement:
            m, unit = measurement, self._measured.summary.unit
            text += f"  ·  {STATUSES[m.status]}"
            if m.area is not None:
                text += f"\n面积 {m.area:.6g} {unit}²   ·   中心 ({m.centroid_x_px:.1f}, {m.centroid_y_px:.1f}) px"
            if m.major:
                text += (f"\n长轴 {display(m.major)}   短轴 {display(m.minor)}   等效径 {display(m.equivalent_diameter)} {unit}"
                         f"\n宽 / 长 {display(m.minor / m.major)}   ·   方位 {display(m.angle_deg)}°")
            elif m.status == "edge":
                text += "\n触边颗粒仅计区内面积，不计入 CSD。"
        self.grain_detail.setText(text)

    def save_current(self, checked=False, save_as=False):
        if not self.project:
            return False
        self._metadata_edited()
        path = self.project_path
        if path is None or save_as:
            if save_as and path is not None:
                suggested = path.with_name(path.stem + "-副本.pcproj")
            else:
                suggested = self.photo.path.with_suffix(".pcproj") if not self._is_demo else Path("橄榄玄武岩示例.pcproj")
            name, _ = QFileDialog.getSaveFileName(self, "保存 PetroContour 工程", str(suggested), "PetroContour 工程 (*.pcproj)")
            if not name:
                return False
            path = self._destination(name, ".pcproj")
            if path is None:
                return False
        try:
            self._write_project(path)
        except (OSError, ValueError) as error:
            self.fail("无法保存项目", error)
            return False
        self.notice(f"工程已保存 · {path.name}")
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
            self.notice(f"已导出叠加图、透明 PNG、可编辑 SVG、测量表与轮廓数据 · {path.name}")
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
        dialog = SurfaceDialog(self, objectName="softwareInfo")
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.setWindowTitle("关于 PetroContour")
        dialog.setFixedWidth(420)
        layout = QVBoxLayout(dialog)
        layout.setContentsMargins(20, 14, 20, 20)
        layout.setSpacing(12)
        bar = WindowBar(dialog, resizable=False)
        bar.title("关于 PetroContour")
        layout.addWidget(bar)
        layout.addWidget(label(f"PetroContour   v{__version__}", "brand"))
        layout.addWidget(label("岩相粒度定量分析 · 二维颗粒复核与晶体粒度分布"))
        layout.addWidget(frame("rule"))
        layout.addWidget(label("中国地质大学（武汉）  周翔", "section"))
        email = label(f'<a style="color:{tone(self, "accent").name()}" '
                      'href="mailto:zhouxiang@cug.edu.cn">zhouxiang@cug.edu.cn</a>')
        email.setOpenExternalLinks(True)
        email.setTextInteractionFlags(Qt.TextInteractionFlag.TextBrowserInteraction |
                                      Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(email)
        layout.addWidget(frame("rule"))
        layout.addWidget(label("示例照片来自南京大学岩石教学薄片显微图像数据集（CC BY 4.0）。"
                               "\nhttps://doi.org/10.11922/sciencedb.j00001.00097"
                               "\n\n使用 Qt / PySide6（LGPL-3.0）。许可与源码位置见安装目录中的第三方说明。",
                               "subtle", True))
        dialog.open()

    def closeEvent(self, event):
        if self.runner.active:
            self.runner.close_pending = True
            self.runner.cancel()
            event.ignore()
            return
        if self._allow_replace():
            self.runner.drain_buffers()
            if getattr(self, "_guide", None):
                self._guide.close()
            if getattr(self, "_table_dialog", None):
                self._table_dialog.close()
            event.accept()
        else:
            event.ignore()
