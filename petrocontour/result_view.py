"""In-app plots and numerical tables backed by the same rows as the export."""

from collections import Counter
import math

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QPointF, QRectF, Qt
from PySide6.QtGui import QIcon, QPainter, QPen, QPixmap, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QFrame, QHBoxLayout, QHeaderView,
    QLabel, QLineEdit, QListWidget, QListWidgetItem, QPlainTextEdit, QPushButton,
    QScrollArea, QSizePolicy, QSpinBox, QStackedWidget, QTableView, QTabWidget,
    QVBoxLayout, QWidget,
)

from .canvas import AnnotationCanvas
from .csd_export import COLUMNS
from .guides import guide_button, show_guide
from .window_frame import SurfaceDialog, WindowBar
from .theme import tone
from .project import ResultOptions
from .project_output import colors_for


def fmt(value, digits=5):
    if value is None:
        return "—"
    if isinstance(value, float):
        return f"{value:.{digits}g}"
    return str(value)


def axes_text(values):
    return " : ".join(fmt(v, 4) for v in values)


def caption(text, style="subtle"):
    item = QLabel(objectName=style)
    item.setTextFormat(Qt.TextFormat.PlainText)
    item.setWordWrap(True)
    item.setText(text)
    return item


class Records(QAbstractTableModel):
    def __init__(self, header, rows, parent):
        super().__init__(parent)
        self.header, self.rows = header, list(rows)

    def rowCount(self, parent=QModelIndex()):
        return len(self.rows)

    def columnCount(self, parent=QModelIndex()):
        return len(self.header)

    def data(self, index, role):
        if not index.isValid():
            return None
        value = self.rows[index.row()][index.column()]
        if role == Qt.ItemDataRole.DisplayRole:
            return fmt(value, 5)
        if role == Qt.ItemDataRole.ToolTipRole:
            return fmt(value, 15)
        if role == Qt.ItemDataRole.TextAlignmentRole:
            return Qt.AlignmentFlag.AlignCenter

    def headerData(self, index, orientation, role):
        if role == Qt.ItemDataRole.DisplayRole:
            return self.header[index] if orientation == Qt.Orientation.Horizontal else str(index + 1)


def table(headers, rows, *, stretch=False):
    view = QTableView()
    view.setModel(Records(headers, rows, view))
    view.setAlternatingRowColors(True)
    view.verticalHeader().setDefaultSectionSize(28)
    view.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    view.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
    view.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
    header = view.horizontalHeader()
    header.setResizeContentsPrecision(100)
    if stretch:
        header.setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
    else:
        view.resizeColumnsToContents()
        for i in range(len(headers)):
            view.setColumnWidth(i, max(85, view.columnWidth(i) + 15))
        header.setStretchLastSection(True)
    return view


class Plot(QWidget):
    """Draw finite observations, preserve gaps, and restrict linear fit to fitted bins."""

    def __init__(self, x_label, y_label, x_max, series, *, intervals=(), frequency=False):
        super().__init__()
        self.x_label, self.y_label, self.x_max = x_label, y_label, x_max
        self.series = series
        self.intervals, self.frequency = intervals, frequency
        self.setMinimumHeight(175)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.fillRect(self.rect(), tone(self, "field"))
        align = Qt.AlignmentFlag.AlignCenter
        points = [y for _, _, values in self.series for _, y in values if y is not None]
        if not points:
            painter.setPen(tone(self, "ink"))
            painter.drawText(self.rect(), align, "当前没有可绘制的数据")
            return
        values = points + [v for _, start, stop in self.intervals for v in (start, stop) if v is not None]
        low, high = min(values), max(values)
        margin = max((high - low) * 0.1, 0.005 if self.frequency else 0.3)
        low = 0 if self.frequency else low - margin
        high += margin
        left, right = 68, self.width() - 40
        top, base = 38, self.height() - 46

        def xy(x, y):
            return QPointF(left + x * (right - left) / self.x_max, base - (y - low) * (base - top) / (high - low))

        painter.setPen(tone(self, "ink"))
        painter.drawText(14, 20, self.y_label)
        painter.drawText(QRectF(left, base + 23, right - left, 21), align, self.x_label)
        for i in range(6):
            x, y = i * self.x_max / 5, low + i * (high - low) / 5
            pos = xy(x, y)
            painter.setPen(QPen(tone(self, "border"), 1))
            painter.drawLine(xy(0, y), xy(self.x_max, y))
            painter.drawLine(xy(x, low), xy(x, high))
            painter.setPen(tone(self, "muted"))
            painter.drawText(QRectF(1, pos.y() - 9, left - 7, 18),
                             Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, fmt(y, 3))
            painter.drawText(QRectF(pos.x() - 38, base + 3, 76, 18), align, fmt(x, 3))
        painter.setPen(QPen(tone(self, "muted"), 1.5))
        for x, start, stop in self.intervals:
            if stop is None:
                continue
            if start is not None:
                painter.drawLine(xy(x, start), xy(x, stop))
            for bound in (start, stop):
                if bound is not None:
                    point = xy(x, bound)
                    painter.drawLine(point - QPointF(4, 0), point + QPointF(4, 0))
        key = self.width() - 15
        for name, color, values in self.series:
            pen = QPen(tone(self, color), 2.2)
            key -= painter.fontMetrics().horizontalAdvance(name) + 36
            painter.setPen(pen)
            painter.drawLine(key, 15, key + 14, 15)
            painter.drawText(key + 20, 20, name)
            previous = None
            if name == "回归线":
                pen.setStyle(Qt.PenStyle.DashLine)
                painter.setPen(pen)
            for x, y in values:
                if y is None:
                    previous = None
                    continue
                point = xy(x, y)
                if previous is not None:
                    painter.drawLine(previous, point)
                if name != "回归线":
                    painter.setBrush(tone(self, color))
                    painter.drawEllipse(point, 2.6, 2.6)
                previous = point


class AxisPlot(QWidget):
    def __init__(self, records):
        super().__init__()
        self.records = records
        self.setMinimumSize(245, 240)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.fillRect(self.rect(), tone(self, "field"))
        side = min(self.width() - 70, self.height() - 73)
        left = (self.width() - side) / 2 + 10
        bottom = (self.height() + side) / 2 - 8

        def location(x, y):
            return QPointF(left + x * side, bottom - y * side)

        center = Qt.AlignmentFlag.AlignCenter
        for i in range(6):
            value = i / 5
            painter.setPen(QPen(tone(self, "border"), 1))
            painter.drawLine(location(0, value), location(1, value))
            painter.drawLine(location(value, 0), location(value, 1))
            painter.setPen(tone(self, "muted"))
            painter.drawText(QRectF(left - 34, bottom - side * value - 10, 30, 20), center, fmt(value))
            painter.drawText(QRectF(left + value * side - 14, bottom + 5, 28, 20), center, fmt(value))
        painter.drawText(QRectF(left, bottom + 22, side, 22), center, "短轴 / 中轴   S / I")
        painter.drawText(QRectF(left, bottom - side - 27, side, 22), center, "中轴 / 长轴   I / L")
        for row in self.records:
            radius = 3 + math.sqrt(row["fraction"]) * min(23, side / 13)
            fill = tone(self, "accent")
            fill.setAlpha(155)
            painter.setBrush(fill)
            painter.setPen(QPen(tone(self, "accent"), 1.2))
            painter.drawEllipse(location(row["s_i"], row["i_l"]), radius, radius)


def csd_plot(rows, metadata):
    def log_value(v):
        return math.log(v) if v is not None and v > 0 else None

    series = [("CSD", "accent", [(r["midpoint_mm"], r["ln_population_density"]) for r in rows])]
    fit = metadata.get("fit")
    if fit:
        series.append(("回归线", "warning", [(x, x * fit["slope"] + fit["intercept"]) for x in fit["size_range_mm"]]))
    intervals = [(r["midpoint_mm"], log_value(r["lower95_per_mm4"]), log_value(r["upper95_per_mm4"]))
                 for r in rows if r["ln_population_density"] is not None]
    return Plot("三维长轴粒径  (mm)", "ln [粒数密度 (mm⁻⁴)]", rows[-1]["upper_mm"], series, intervals=intervals)


def csd_table(rows):
    headers = ("下限 mm", "上限 mm", "中点 mm", "观测数", "个/mm²", "校正个/mm³", "密度 mm⁻⁴",
               "ln 密度", "95% 下限", "95% 上限", "反算颗数", "体积分数", "状态")
    status = {"low_count": "少于 3", "empty": "空档", "overcorrected": "校正置零", "ok": "有效"}
    return table(headers, ([r[c] for c in COLUMNS[:-1]] + [status.get(r["status"], r["status"])] for r in rows))


def page(tabs, title):
    body = QWidget()
    layout = QVBoxLayout(body)
    layout.setContentsMargins(12, 12, 12, 12)
    tabs.addTab(body, title)
    return layout


def add_csd(tabs, rows, meta):
    layout = page(tabs, "CSD 曲线")
    if not rows:
        layout.addWidget(caption(meta["csd_unavailable"], "attention"))
        layout.addStretch(1)
        return
    fit = meta.get("fit")
    layout.addWidget(csd_plot(rows, meta), 1)
    message = "有效连续分档不足，未拟合直线。"
    if fit:
        message = (f"斜率  {fmt(fit['slope'])} mm⁻¹       截距  {fmt(fit['intercept'])}       "
                   f"R²  {fmt(fit['r_squared'])}       特征长度  {fmt(fit['characteristic_length_mm'])} mm")
    layout.addWidget(caption(message, "fileTitle"))
    layout.addWidget(caption("竖线表示可取对数的 95% 计数区间。无有限对数的分档留空，详见分箱表。"))
    page(tabs, "CSD 分箱表").addWidget(csd_table(rows))


class ResultDialog(SurfaceDialog):
    def __init__(self, owner, result):
        super().__init__(owner)
        self.owner = owner
        self.focus_grain = None
        self.setWindowTitle("工程结果  ·  PetroContour")
        self.setMinimumSize(940, 610)
        self.resize(min(1440, max(1000, owner.width() - 20)), min(900, max(640, owner.height() - 40)))
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 14)
        self.bar = WindowBar(self)
        top = self.bar.actions
        back = QPushButton("‹  返回分割复核")
        back.clicked.connect(self.reject)
        top.addWidget(back)
        name = result.project.specimen or result.project.image_path.name
        self.bar.title(name + (f"  ·  目标 {result.project.target}" if result.project.target else ""))
        top.addWidget(guide_button(self, "scope", "分类示例"))
        top.addWidget(guide_button(self, "shape", "轴比示例"))
        QShortcut("F1", self, activated=lambda: show_guide(
            self, "shape" if self.tabs and self.tabs.currentIndex() in (2, 3, 4) else "scope"))
        self.save = QPushButton("保存本次结果", objectName="primary")
        self.save.setToolTip("同时输出有编号、无编号的透明 PNG 和可编辑 SVG 轮廓。")
        self.save.clicked.connect(self._save)
        top.addWidget(self.save)
        layout.addWidget(self.bar)
        body = QHBoxLayout()
        layout.addLayout(body, 1)
        rail = QFrame(objectName="rail")
        controls = QVBoxLayout(rail)
        controls.setContentsMargins(12, 10, 12, 10)
        controls.setSpacing(8)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(rail)
        scroll.setFixedWidth(260)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        sidebar = QVBoxLayout()
        sidebar.addWidget(scroll, 1)
        body.addLayout(sidebar)
        controls.addWidget(caption("计算范围", "section"))
        project = result.project
        options = project.options
        self.classes = QListWidget()
        self.classes.setMinimumHeight(85)
        colors = colors_for(project.grains)
        self.classes.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        for name, count in Counter(g.category for g in project.grains).items():
            item = QListWidgetItem(f"{name}   ·   {count:,}")
            item.setData(Qt.ItemDataRole.UserRole, name)
            swatch = QPixmap(12, 12)
            swatch.fill(colors[name])
            item.setIcon(QIcon(swatch))
            item.setToolTip(item.text())
            item.setCheckState(Qt.CheckState.Checked if not options.categories or name in options.categories
                               else Qt.CheckState.Unchecked)
            self.classes.addItem(item)
        controls.addWidget(self.classes, 1)
        choose = QHBoxLayout()
        for text, mode in [("全选", "all"), ("只选当前", "one")]:
            action = QPushButton(text)
            action.clicked.connect(lambda _, m=mode: self._choose_scope(m))
            choose.addWidget(action)
        controls.addLayout(choose)
        self.target_scope = QPushButton("只选目标矿物")
        self.target_scope.clicked.connect(lambda: self._choose_scope("targets"))
        self.target_scope.setEnabled(bool(set(project.targets) & colors.keys()))
        self.target_scope.setToolTip("只勾选已分配到工程目标的类别。请先用取样分割，或用“设置类别”标注颗粒。")
        self.target_scope.setVisible(bool(project.targets))
        controls.addWidget(self.target_scope)
        self.classes.setCurrentRow(0)
        self.confirmed = QCheckBox("仅使用已确认颗粒", checked=options.confirmed_only)
        controls.addWidget(self.confirmed)
        controls.addWidget(caption("多选会合并计算。面积分母始终为完整分析区。"))
        controls.addWidget(caption("三维晶形  S : I : L", "fileTitle"))
        self.shape = QComboBox()
        self.shape.addItem("从截面宽长比分布拟合", None)
        self.shape.addItem("自定短轴、中轴、长轴", "custom")
        for name, values in (
            ("球形", (1, 1, 1)), ("斜长石 · 玄武岩示例", (1, 2.8, 4)),
            ("斜长石 · 层状侵入体示例", (1, 1.5, 3)), ("橄榄石 · 示例", (1, 1.5, 2.5)),
            ("石英 · 示例", (6, 7, 9)), ("碱性长石 · 示例", (1, 3, 4)),
        ):
            self.shape.addItem(name, values)
        self.axes = QLineEdit()
        self.axes.setPlaceholderText("1 : 1.5 : 3")
        self.axes.setText(" : ".join(map(str, options.axes)))
        self.shape.setCurrentIndex(1 if options.axes else 0)
        self.axes.setVisible(bool(options.axes))
        controls.addWidget(self.shape)
        controls.addWidget(self.axes)
        controls.addWidget(caption("示例比例来自形态汇编，仅供试算。"))
        self.bins = QSpinBox(minimum=1, maximum=16, value=options.bins)
        self.bins.setPrefix("每十倍粒径分档数    ")
        controls.addWidget(self.bins)
        self.edges = QLineEdit(placeholderText="固定边界 mm · 留空自动分档")
        self.edges.setText(", ".join(map(str, options.edges)))
        self.edges.setToolTip("至少三个递增的毫米边界，如 0.01, 0.05, 0.1。拟合仅用入档截面。")
        self.bins.setEnabled(not options.edges)
        controls.addWidget(self.edges)
        self.run = QPushButton("按当前选择重算", objectName="primary")
        sidebar.addWidget(self.run)
        self.run.setDefault(True)
        self.stack = QStackedWidget()
        body.addWidget(self.stack, 1)
        self.waiting = caption("参数已改变。点击左侧“按当前选择重算”查看本次结果。", "fileTitle")
        self.waiting.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.stack.addWidget(self.waiting)
        self.status = caption("")
        layout.addWidget(self.status)
        self.classes.itemChanged.connect(self._changed)
        self.confirmed.toggled.connect(self._changed)
        self.shape.currentIndexChanged.connect(self._shape_selected)
        self.axes.textChanged.connect(self._changed)
        self.bins.valueChanged.connect(self._changed)
        self.edges.textChanged.connect(self._changed)
        self.edges.textChanged.connect(lambda text: self.bins.setEnabled(not text.strip()))
        self.run.clicked.connect(self._recompute)
        self.tabs = None
        self._show_results(result)

    def _choose_scope(self, mode):
        for index in range(self.classes.count()):
            name = self.classes.item(index).data(Qt.ItemDataRole.UserRole)
            selected = (mode == "all" or (mode == "one" and index == self.classes.currentRow())
                        or (mode == "targets" and name in self.owner.project.targets))
            self.classes.item(index).setCheckState(Qt.CheckState.Checked if selected else Qt.CheckState.Unchecked)

    def _shape_selected(self):
        choice = self.shape.currentData()
        self.axes.setVisible(choice is not None)
        if isinstance(choice, (tuple, list)):
            self.axes.setText(axes_text(choice))
        self._changed()

    def _changed(self, *_):
        self.stack.setCurrentWidget(self.waiting)
        self.status.clear()
        self.save.setEnabled(False)

    def _options(self):
        names = tuple(self.classes.item(i).data(Qt.ItemDataRole.UserRole) for i in range(self.classes.count())
                      if self.classes.item(i).checkState() == Qt.CheckState.Checked)
        if not names:
            raise ValueError("至少勾选一个颗粒类别。")
        axes = ()
        if self.shape.currentIndex():
            try:
                axes = tuple(float(v) for v in self.axes.text().translate(str.maketrans("：,，", ":::")).split(":"))
            except ValueError:
                raise ValueError("三轴比示例为 1 : 1.5 : 3。") from None
        try:
            edges = tuple(float(v) for v in self.edges.text().replace("，", ",").split(",")) if self.edges.text().strip() else ()
        except ValueError:
            raise ValueError("固定边界请填写以逗号分隔的毫米数值。") from None
        return ResultOptions(names if len(names) != self.classes.count() else (),
                             self.confirmed.isChecked(), axes, self.bins.value(), edges)

    def _recompute(self):
        try:
            options = self._options()
        except ValueError as error:
            self.status.setText(str(error))
            return
        result = self.owner._results_for(options, self)
        if result is not None:
            self._show_results(result)

    def _save(self):
        folder = self.owner._save_result(self.result, self)
        if folder is not None:
            self.status.setText(f"已保存透明轮廓 PNG、可编辑 SVG 及测量结果 · {folder}")

    def _show_results(self, result):
        self.result = result
        self.save.setEnabled(True)
        summary, meta = result.analysis.summary, result.metadata
        section = QWidget()
        layout = QVBoxLayout(section)
        layout.setContentsMargins(5, 0, 0, 0)
        metrics = QHBoxLayout()
        volume = meta.get("total_modeled_volume_fraction")
        difference = meta["volume_minus_area_pp"]
        for title, value in (
            ("完整 / 触边", f"{summary.complete_count:,} / {summary.edge_count:,}"),
            ("二维面积占比", f"{summary.area_fraction:.3%}"),
            ("模型体积占比", f"{volume:.3%}" if volume is not None else "—"),
            ("体积 − 面积（百分点）", f"{difference:+.3f}" if difference is not None else "—"),
        ):
            tile = QFrame(objectName="metric")
            box = QVBoxLayout(tile)
            box.setContentsMargins(10, 7, 10, 7)
            box.addWidget(caption(title))
            box.addWidget(caption(value, "metricValue"))
            metrics.addWidget(tile, 1)
        layout.addLayout(metrics)
        shape = meta["shape_report"]
        line = f"有效面积 {fmt(summary.roi_area)} {summary.unit}²"
        if result.rows:
            line += f"     入档 {meta['included_count']:,} 颗"
        if shape:
            line += f"      {'指定' if shape['fixed'] else '拟合'} S : I : L   {axes_text(shape['applied']['axes'])}"
        if meta["pending_in_scope"]:
            line += f"      试算含 {meta['pending_in_scope']:,} 个待复核"
        layout.addWidget(caption(line, "attention"))
        tab_index = self.tabs.currentIndex() if self.tabs else (0 if result.rows else 2)
        tabs = self.tabs = QTabWidget()
        layout.addWidget(tabs, 1)
        add_csd(tabs, result.rows, meta)
        if not result.rows:
            page(tabs, "CSD 分箱表").addWidget(caption(result.note, "attention"))
        self._shapes(tabs, meta)
        grain_page = page(tabs, "逐粒测量")
        grain_page.addWidget(caption("双击任意行回到原图。触边仅计区内面积。长度单位为 " + summary.unit + "。"))
        self.particles = table(
            ("颗粒", "类别", "复核", "位置", "面积", "等效径", "长轴", "短轴", "宽/长", "方位 °", "X px", "Y px"),
            ((g.id, g.category, "已确认" if g.confirmed else "待复核",
              {"edge": "触边", "complete": "完整", "empty": "空轮廓", "outside": "区外"}[m.status],
              m.area, m.equivalent_diameter, m.major, m.minor, m.minor / m.major if m.major else None,
              m.angle_deg, m.centroid_x_px, m.centroid_y_px) for g, m in zip(result.grains, result.analysis.measurements)),
        )
        self.particles.doubleClicked.connect(self._jump)
        grain_page.addWidget(self.particles)
        preview_page = page(tabs, "分割预览")
        bar = QHBoxLayout()
        preview_page.addLayout(bar)
        bar.addWidget(caption("点击颗粒返回原图修订。"), 1)
        self.preview = AnnotationCanvas()
        self.preview.show_subset(self.owner.canvas, (g.id for g in result.grains))
        self.preview.clip_to_roi = True
        self.preview.set_layer("mask")
        self.preview.selection_changed.connect(self._preview_pick)
        self.preview_mode = QComboBox()
        self.preview_mode.addItems(["分割图", "叠加原图", "仅轮廓线"])
        self.preview_mode.currentIndexChanged.connect(self._preview_layer)
        bar.addWidget(self.preview_mode)
        self.preview_ids = QCheckBox("编号")
        self.preview_ids.toggled.connect(self.preview.set_show_labels)
        bar.addWidget(self.preview_ids)
        fit = QPushButton("适合窗口")
        fit.clicked.connect(self.preview.fit_image)
        bar.addWidget(fit)
        preview_page.addWidget(self.preview, 1)
        preview_page.addWidget(caption("保存时同时输出有编号和无编号的透明 PNG、可编辑 SVG。轮廓线保留完整边界。"))
        warnings = page(tabs, "计算说明")
        info = QPlainTextEdit()
        info.setReadOnly(True)
        info.setPlainText("\n\n".join(filter(None, [
            result.note, "纳入类别  " + "、".join(f"{key} ({n})" for key, n in meta["categories"].items()),
            f"范围外排除 {meta['excluded_by_scope']} 颗，区外 {summary.outside_count} 颗，空轮廓 {summary.empty_count} 颗。",
            "面积占比含触边的可见部分。体积占比用完整颗粒和随机取向相似椭球模型估算。差值用于核查，未强制配平。",
            "形态拟合采用 45 组椭球和 1,024 个取向，按截面宽长比累积分布的最大差排序。"
            "频率 R² 使用 25 档，可能为负。三轴比是总体推断，无法由单个二维切面确定真实三维形状。",
            *meta["warnings"],
        ])))
        warnings.addWidget(info)
        tabs.setCurrentIndex(tab_index)
        if self.stack.count() > 1:
            old = self.stack.widget(1)
            self.stack.removeWidget(old)
            old.deleteLater()
        self.stack.addWidget(section)
        self.stack.setCurrentWidget(section)
        self.status.setText(result.note or (meta["warnings"][0] if meta["warnings"] else "计算完成。"))

    def _jump(self, index):
        self.focus_grain = self.result.grains[index.row()].id
        self.accept()

    def _preview_layer(self, index):
        self.preview.clip_to_roi = index != 2
        self.preview.set_roi_visible(index != 2)
        self.preview.set_layer(("mask", "overlay", "contours")[index])

    def _preview_pick(self, identifier):
        if identifier:
            self.focus_grain = identifier
            self.accept()

    def _shapes(self, tabs, meta):
        layout = page(tabs, "三维轴比")
        distribution = page(tabs, "轴比分布")
        grouped = page(tabs, "分粒级晶形")
        report = meta["shape_report"]
        if not report:
            for view in (layout, distribution, grouped):
                view.addWidget(caption(meta["csd_unavailable"], "attention"))
            return
        x = [(i + 0.5) / 25 for i in range(25)]
        series = [("约束模型" if report["fixed"] else "最佳模型", "warning",
                   list(zip(x, report["applied"]["frequency"]))),
                  ("样品", "accent", list(zip(x, report["observed"])))]
        layout.addWidget(Plot("截面宽 / 长", "相对频率  ·  25 档", 1, series, frequency=True), 1)
        layout.addWidget(caption("候选按累积分布差从小到大排序。双击一行可将该轴比填入左侧，重算后生效。"))
        candidates = report["candidates"]
        self.ranking = table(("排名", "短轴 S", "中轴 I", "长轴 L", "S / I", "I / L", "分布差", "频率 R²"),
                             ((i, *p["axes"], p["s_i"], p["i_l"], p["distance"], p["frequency_r_squared"])
                              for i, p in enumerate(candidates, 1)), stretch=True)
        self.ranking.setMinimumHeight(135)
        self.ranking.setMaximumHeight(178)
        self.ranking.doubleClicked.connect(lambda index: self._use_candidate(candidates[index.row()]["axes"]))
        layout.addWidget(self.ranking)
        stability = report["stability"]
        if stability:
            distribution.addWidget(caption("从完整颗粒中有放回地重复抽样 256 次，每次重新拟合。"
                                           "圆点越大，该组轴比成为最佳拟合的次数越多。", "fileTitle"))
            body = QHBoxLayout()
            body.addWidget(AxisPlot(stability), 1)
            body.addWidget(table(("S : I : L", "次数", "频率"),
                                 ((axes_text(r["axes"]), r["wins"], f"{r['fraction']:.2%}") for r in stability)), 1)
            distribution.addLayout(body, 1)
            distribution.addWidget(caption("显示自动拟合的抽样稳定性，固定轴比不影响此图。频率不能解释为矿物含量或单粒三维比例。"))
        else:
            distribution.addWidget(caption("至少需要两颗完整颗粒才能重复抽样。"))
        grouped.addWidget(caption("按二维长轴四分位分组，同值保留在同组。每组独立拟合，样本少时仅作探索。"
                                  "这些分组不参与上方总体 CSD 校正。", "fileTitle"))
        unit = meta["summary"]["unit"]
        grouped.addWidget(table((f"最小 {unit}", f"最大 {unit}", "颗数", "S", "I", "L", "S / I", "I / L", "分布差"),
                                ((p["min_major"], p["max_major"], p["n"], *p["axes"],
                                  p["s_i"], p["i_l"], p["distance"]) for p in meta["size_groups"]), stretch=True))

    def _use_candidate(self, values):
        self.shape.setCurrentIndex(1)
        self.axes.setText(" : ".join(map(str, values)))
