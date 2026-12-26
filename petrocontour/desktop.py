"""Workspace navigation, the guided start page and per-window task activity."""

from pathlib import Path
from time import perf_counter

from PySide6.QtCore import QEvent, QPointF, QRectF, QSize, Qt, QTimer
from PySide6.QtGui import (
    QColor, QFont, QImageReader, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap, QPolygonF,
)
from PySide6.QtWidgets import (
    QAbstractButton, QAbstractItemView, QDialog, QFrame, QGridLayout, QHBoxLayout, QHeaderView, QLabel,
    QLineEdit, QListWidget, QListWidgetItem, QProgressBar, QPushButton, QScrollArea, QSizePolicy,
    QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from .guides import show_guide
from .practice import PHOTO
from .theme import tone
from .window_frame import SurfaceDialog


def _stroke(p, name, color, left, top, side):
    """Draw scalable, theme-aware symbols without depending on an installed icon font."""
    p.save()
    p.translate(left, top)
    p.scale(side / 24, side / 24)
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.setPen(QPen(color, 1.75, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))

    def line(*points):
        p.drawPolyline(QPolygonF([QPointF(*xy) for xy in points]))

    def rect(x, y, w, h, r=1.5):
        p.drawRoundedRect(QRectF(x, y, w, h), r, r)

    if name == "home":
        for x in (3, 14):
            for y in (3, 14):
                rect(x, y, 7, 7)
    elif name == "tasks":
        p.drawArc(QRectF(3, 3, 18, 18), 162*16, -322*16)
        line((2, 4), (2, 10), (8, 10))
        line((12, 7), (12, 12), (16, 14))
    elif name == "project":
        line((2, 19), (2, 5), (9, 5), (11, 8), (20, 8), (20, 11))
        line((2, 19), (6, 11), (22, 11), (19, 19), (2, 19))
    elif name == "table":
        rect(2.5, 3.5, 19, 17)
        line((3, 9), (21, 9))
        line((9, 9), (9, 20))
        line((3, 15), (21, 15))
    elif name == "chart":
        line((3, 3), (3, 21), (21, 21))
        line((6, 16), (11, 10), (15, 13), (21, 5))
        line((16, 5), (21, 5), (21, 10))
    elif name == "sample":
        line((2, 8), (12, 3), (22, 8), (12, 13), (2, 8))
        line((2, 12), (12, 17), (22, 12))
        line((2, 16), (12, 21), (22, 16))
    elif name == "image":
        rect(2, 3, 20, 18, 3)
        p.drawEllipse(QPointF(15.5, 8), 1.7, 1.7)
        line((2, 17), (8, 11), (14, 17), (18, 13), (22, 17))
    elif name in ("settings", "inspector"):
        rect(2, 4, 20, 16, 2)
        x = 9 if name == "settings" else 15
        line((x, 4), (x, 20))
    elif name == "search":
        p.drawEllipse(QPointF(10.5, 10.5), 7.5, 7.5)
        line((16, 16), (21, 21))
    elif name == "shape":
        line((12, 2), (21, 7), (21, 17), (12, 22), (3, 17), (3, 7), (12, 2))
        line((3, 7), (12, 12), (21, 7))
        line((12, 12), (12, 22))
    elif name == "save":
        line((12, 3), (12, 15))
        line((6, 9), (12, 15), (18, 9))
        line((3, 14), (3, 21), (21, 21), (21, 14))
    elif name == "focus":
        for x, u in ((3, 8), (21, 16)):
            for y, v in ((3, 8), (21, 16)):
                line((x, v), (x, y), (u, y))
    elif name == "guide":
        line((12, 20), (8, 18), (2, 18), (2, 4), (8, 4), (12, 6),
             (16, 4), (22, 4), (22, 18), (16, 18), (12, 20), (12, 6))
    elif name == "about":
        p.drawEllipse(QPointF(12, 12), 9.5, 9.5)
        line((12, 11), (12, 17))
        p.drawPoint(12, 7)
    elif name == "chevron":
        line((9, 6), (15, 12), (9, 18))
    p.restore()


class ToolLink(QAbstractButton):
    """Compact rail buttons and larger task cards share keyboard and focus behaviour."""

    def __init__(self, title, glyph, callback, *, detail="", color="", tip=""):
        super().__init__()
        self.setText(title)
        self.setAccessibleName(title)
        self.setToolTip(tip or detail or title)
        self.setAccessibleDescription(self.toolTip())
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setFixedHeight(94 if detail else 42)
        self.glyph, self.detail, self.tint = glyph, detail, color
        self.compact = False
        self.clicked.connect(lambda: callback())

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        active = self.isChecked() or self.isDown()
        card = bool(self.detail)
        hover = self.isEnabled() and self.underMouse()
        ink = tone(self, "ink" if self.isEnabled() else "muted")
        color = tone(self, "muted")
        if self.tint and self.isEnabled():
            color = QColor(self.tint).lighter(132 if ink.lightness() > 160 else 100)
        if active or card or hover or self.hasFocus():
            p.setPen(QPen(tone(self, "accent" if hover or self.hasFocus() else "border"), 1)
                     if card or self.hasFocus() else Qt.PenStyle.NoPen)
            p.setBrush(tone(self, "action" if active else "soft" if hover else "panel"))
            p.drawRoundedRect(QRectF(self.rect()).adjusted(.6, .6, -.6, -.6), 13 if card else 9, 13 if card else 9)
        if active:
            ink = color = tone(self, "on_action")
        p.setOpacity(1 if self.isEnabled() else .55)
        w, h = self.width(), self.height()
        compact = self.compact or w < 70
        x = (w-20)/2 if compact else 12
        if card:
            fill = QColor(color)
            fill.setAlpha(30)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(fill)
            p.drawRoundedRect(QRectF(15, h/2-22, 44, 44), 12, 12)
            _stroke(p, self.glyph, color, 24, h/2-13, 26)
            _stroke(p, "chevron", ink if active else tone(self, "muted"), w-27, h/2-8, 16)
        else:
            _stroke(p, self.glyph, color, x, h/2-10, 20)
        if not compact:
            offset = 72 if card else 43
            available = w-offset-(29 if card else 4)
            p.setPen(ink)
            font = QFont(self.font())
            font.setPixelSize(15 if card else 13)
            font.setBold(bool(card or active))
            p.setFont(font)
            align = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
            p.drawText(QRectF(offset, -11 if card else 0, available, h), align,
                       p.fontMetrics().elidedText(self.text(), Qt.TextElideMode.ElideRight, available))
            if card:
                font.setPixelSize(12)
                font.setBold(False)
                p.setFont(font)
                p.setPen(ink if active else tone(self, "muted"))
                p.drawText(QRectF(offset, 12, available, h), align,
                           p.fontMetrics().elidedText(self.detail, Qt.TextElideMode.ElideRight, available))


class FindButton(QPushButton):
    def __init__(self, owner):
        super().__init__("搜索操作与颗粒", objectName="finder")
        self.setAccessibleName(self.text())
        self.setToolTip("搜索操作或输入编号定位颗粒 · Ctrl+K")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedHeight(34)
        self.clicked.connect(owner.find_command)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        active = self.underMouse() or self.hasFocus()
        color = tone(self, "accent" if active else "muted")
        p.setBrush(tone(self, "soft" if self.isDown() else "field"))
        p.setPen(QPen(tone(self, "accent" if active else "border")))
        p.drawRoundedRect(QRectF(self.rect()).adjusted(.5, .5, -.5, -.5), 9, 9)
        _stroke(p, "search", color, 10, 8.5, 17)
        if self.width() > 150:
            p.setPen(color)
            p.drawText(QRectF(34, 0, self.width()-99, 34), Qt.AlignmentFlag.AlignVCenter, self.text())
        key = QRectF(self.width()-59, 6, 51, 22)
        p.setPen(QPen(tone(self, "border")))
        p.setBrush(tone(self, "panel"))
        p.drawRoundedRect(key, 5, 5)
        p.setPen(color)
        font = QFont(self.font())
        font.setPixelSize(11)
        p.setFont(font)
        p.drawText(key, Qt.AlignmentFlag.AlignCenter, "Ctrl K")


class Banner(QFrame):
    """Draw the bundled, attributed NJU-094 section, cropped inside the hero."""

    def __init__(self, owner):
        super().__init__()
        reader = QImageReader(str(PHOTO), b"jpeg")
        reader.setScaledSize(reader.size().scaled(QSize(1024, 720), Qt.AspectRatioMode.KeepAspectRatio))
        self._photo = QPixmap.fromImage(reader.read())
        self.setMinimumHeight(208)
        self.setMaximumHeight(282)
        column = QVBoxLayout(self)
        column.setContentsMargins(28, 24, 28, 18)
        column.setSpacing(5)
        column.addStretch()
        column.addWidget(QLabel("薄片分析    /    PETROGRAPHY", objectName="bannerLabel"))
        column.addWidget(QLabel("从岩相照片到粒度分布", objectName="bannerTitle"))
        column.addWidget(QLabel("分割与复核颗粒，生成测量表和 CSD 曲线", objectName="bannerText"))
        column.addSpacing(12)
        row = QHBoxLayout()
        row.setSpacing(10)
        self.start = QPushButton("导入原图", objectName="startPhoto")
        self.start.clicked.connect(owner.choose_image)
        row.addWidget(self.start)
        example = QPushButton("打开练习工程", objectName="startExample")
        example.clicked.connect(owner.open_example)
        row.addWidget(example)
        row.addStretch()
        column.addLayout(row)
        column.addStretch()
        credit = QLabel("NJU-094    橄榄玄武岩  ·  正交偏光", objectName="bannerCaption")
        credit.setToolTip("南京大学岩石教学薄片显微图像数据集 · CC BY 4.0")
        column.addWidget(credit, 0, Qt.AlignmentFlag.AlignRight)

    def pixmap(self):
        return self._photo

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        path = QPainterPath()
        path.addRoundedRect(QRectF(self.rect()), 19, 19)
        p.setClipPath(path)
        w, h = self.width(), self.height()
        p.fillRect(self.rect(), QColor("#081b37"))
        width = max(w * .75, h * 1.55)
        crop = self._photo.width() * h / width
        p.drawPixmap(QRectF(w-width, 0, width, h), self._photo,
                     QRectF(0, (self._photo.height()-crop)*.48, self._photo.width(), crop))
        gradient = QLinearGradient(0, 0, w, 0)
        for stop, value in ((0, "#ff06152f"), (.26, "#ff0a2148"), (.44, "#d60d2f5a"),
                            (.7, "#33032648"), (1., "#06031b3b")):
            gradient.setColorAt(stop, QColor(value))
        p.fillRect(self.rect(), gradient)
        fade = QLinearGradient(0, h*.6, 0, h)
        fade.setColorAt(0, QColor("#0004132b"))
        fade.setColorAt(1, QColor("#9904132b"))
        p.fillRect(self.rect(), fade)


def _heading(title):
    return QLabel(title, objectName="pageTitle")


class Landing(QScrollArea):
    def __init__(self, owner):
        super().__init__()
        self.owner = owner
        self.setWidgetResizable(True)
        self.setAcceptDrops(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        page = QWidget()
        self.setWidget(page)
        column = QVBoxLayout(page)
        column.setContentsMargins(24, 16, 24, 20)
        column.setSpacing(14)
        owner.welcome_preview = Banner(owner)
        column.addWidget(owner.welcome_preview, 2)
        column.addSpacing(4)
        row = QHBoxLayout()
        row.addWidget(_heading("开始分析"), 1)
        row.addWidget(QLabel("也可以拖入照片、工程或测量表", objectName="pageHint"))
        column.addLayout(row)
        grid = QGridLayout()
        grid.setSpacing(14)
        owner.welcome_tables = ToolLink("测量表作图", "table", owner.open_tables,
                                         detail="合并多表，绘制 CSD", color="#7652d2")
        self.resume = ToolLink("打开工程", "project", owner.choose_project,
                               detail="继续上次复核", color="#207be2")
        actions = (self.resume, owner.welcome_tables,
                   ToolLink("独立文件分析", "chart", owner.open_csd, detail="标签图与粒度数据", color="#078489"))
        for i, widget in enumerate(actions):
            grid.addWidget(widget, 0, i)
            grid.setColumnStretch(i, 1)
        column.addLayout(grid)
        column.addSpacing(4)
        column.addWidget(_heading("操作示例"))
        lessons = QGridLayout()
        lessons.setSpacing(14)
        for i, (title, note, topic, glyph, color) in enumerate((
            ("设置标尺", "换算实际长度", "scale", "image", "#cb7025"),
            ("灰度取样", "按矿物分别识别", "gray", "sample", "#276ac5"),
            ("分区复核", "逐区检查颗粒边界", "areas", "focus", "#b84f81"),
            ("分组晶形", "按灰度或所选颗粒分组", "groups", "shape", "#7652d2"),
            ("计算范围", "选择纳入统计的颗粒", "scope", "chart", "#078489"),
            ("保存结果", "导出可编辑的 SVG", "save", "save", "#4775b5"),
        )):
            tile = ToolLink(title, glyph, lambda key=topic: show_guide(owner, key), detail=note, color=color)
            tile.setFixedHeight(80)
            lessons.addWidget(tile, i//3, i%3)
            lessons.setColumnStretch(i%3, 1)
        column.addLayout(lessons)
        column.addStretch(1)

    def dragEnterEvent(self, event):
        self.owner.canvas.dragEnterEvent(event)

    def dropEvent(self, event):
        files = [url.toLocalFile() for url in event.mimeData().urls() if url.isLocalFile()]
        if len(files) == 1 and files[0].lower().endswith(".pcproj"):
            event.acceptProposedAction()
            self.owner._open_project(Path(files[0]))
        else:
            self.owner.canvas.dropEvent(event)

class Navigation(QFrame):
    def __init__(self, owner):
        super().__init__(objectName="navigation")
        self.owner = owner
        column = QVBoxLayout(self)
        column.setContentsMargins(10, 12, 10, 8)
        column.setSpacing(4)
        self.buttons = {}
        self.headers = []

        def entry(key, name, slot, color="", tip=""):
            item = ToolLink(name, key, slot, color=color, tip=tip)
            self.buttons[key] = item
            column.addWidget(item)

        def section(name):
            label = QLabel(name, objectName="navTitle")
            self.headers.append(label)
            column.addWidget(label)

        entry("home", "工作台", lambda: owner.page("home"))
        entry("image", "图像工程", owner.show_project)
        entry("tasks", "任务记录", lambda: owner.page("tasks"))
        for key in ("home", "image", "tasks"):
            self.buttons[key].setCheckable(True)
        section("分析工具")
        entry("table", "测量表作图", owner.open_tables, "#7851ca")
        entry("chart", "独立文件分析", owner.open_csd, "#068792")
        entry("sample", "练习工程", owner.open_example, "#297ce1")
        self.preset = QWidget()
        presets = QVBoxLayout(self.preset)
        presets.setContentsMargins(2, 0, 2, 0)
        presets.setSpacing(5)
        presets.addWidget(QLabel("导入预设", objectName="navTitle"))
        presets.addWidget(owner.observations)
        owner.target.lineEdit().setPlaceholderText("矿物或元素")
        column.addWidget(self.preset)
        self.resume = ToolLink("继续复核", "image", owner.show_project, detail="当前工程", color="#297ce1")
        self.resume.setFixedHeight(76)
        column.addWidget(self.resume)
        self.toggles = []
        for key, text, fn, shortcut in (
            ("settings", "切换左侧工具", owner.toggle_workflow, "F4"),
            ("inspector", "切换颗粒详情", owner.toggle_inspector, "F8"),
            ("focus", "专注复核", owner.toggle_focus, "F11"),
        ):
            entry(key, text, fn, tip=text + "  ·  " + shortcut)
            self.toggles.append(self.buttons[key])
        column.addStretch(1)
        column.addWidget(QFrame(objectName="rule"))
        entry("guide", "使用指南", owner._guide_for_tool, tip="查看当前步骤的操作示例  ·  F1")
        entry("about", "关于", owner.about)

    def sync(self, current, narrow):
        compact = current == "image"
        self.setVisible(not (compact and narrow))
        self.setFixedWidth(60 if compact else 214)
        for key, item in self.buttons.items():
            item.compact = compact
            item.setFixedHeight(38 if compact or self.owner.height() < 720 else 42)
            if item.isCheckable():
                item.setChecked(key == current)
            item.update()
        for button in self.toggles:
            button.setVisible(compact)
        for heading in self.headers:
            heading.setVisible(not compact)
        self.preset.setVisible(not self.owner.project and not compact)
        self.resume.setVisible(bool(self.owner.project) and not compact)
        if self.owner.project:
            self.resume.detail = self.owner.project.specimen or self.owner.project.image_path.name
            self.resume.setToolTip("返回当前工程  ·  " + self.resume.detail)
        self.buttons["image"].setToolTip("返回当前工程" if self.owner.project else "导入二维岩相照片")


class Activity(QFrame):
    """Inline, non-modal progress and cancellation for the current analysis."""

    def __init__(self, owner):
        super().__init__(objectName="activity")
        self.runner = owner.runner
        row = QHBoxLayout(self)
        row.setContentsMargins(12, 4, 8, 4)
        self.stage = QLabel("", objectName="smallTitle")
        self.bar = QProgressBar()
        self.bar.setTextVisible(False)
        self.bar.setObjectName("taskBar")
        self.count = QLabel("", objectName="pageHint")
        self.duration = QLabel("", objectName="pageHint")
        self.cancel = QPushButton("取消任务", objectName="vectorLink")
        self.cancel.clicked.connect(self.runner.cancel)
        row.addWidget(self.stage)
        row.addWidget(self.bar, 1)
        for widget in (self.count, self.duration, self.cancel):
            row.addWidget(widget)
        self.timer = QTimer(self, interval=250)
        self.timer.timeout.connect(self._tick)
        self.runner.progress.connect(self._progress)
        self.runner.changed.connect(self._sync)
        self.hide()

    def _tick(self):
        self.duration.setText(f"{perf_counter()-self.runner.start_time:.1f} 秒")

    def _sync(self):
        self.setVisible(self.runner.active)
        if self.runner.active:
            self.timer.start()
            self._tick()
        else:
            self.timer.stop()

    def _progress(self, stage, done, total):
        self.cancel.setEnabled(bool(self.runner.worker and not self.runner.worker.stop.is_set()))
        self.stage.setText(stage)
        self.bar.setRange(0, total)
        self.bar.setValue(done)
        self.count.setText(f"{done:,} / {total:,}" if total else "")


class RecordPage(QWidget):
    def __init__(self, owner):
        super().__init__()
        self.owner = owner
        self.runner = owner.runner
        column = QVBoxLayout(self)
        column.setContentsMargins(28, 24, 28, 20)
        column.setSpacing(12)
        row = QHBoxLayout()
        row.addWidget(_heading("任务记录"), 1)
        self.back = QPushButton("返回工作台", objectName="primary")
        self.back.clicked.connect(lambda: owner.page("image" if owner.project else "home"))
        row.addWidget(self.back)
        column.addLayout(row)
        column.addWidget(QLabel("仅保留本窗口最近 80 次操作。选中记录可查看结果摘要。", objectName="pageHint"))
        table = self.table = QTableWidget(0, 5)
        table.setHorizontalHeaderLabels(["时间", "任务", "样品", "状态", "用时"])
        table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        table.verticalHeader().hide()
        table.verticalHeader().setDefaultSectionSize(46)
        table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        for i, w in ((0, 108), (3, 100), (4, 100)):
            table.horizontalHeader().setSectionResizeMode(i, QHeaderView.ResizeMode.Fixed)
            table.setColumnWidth(i, w)
        table.setShowGrid(False)
        table.setAlternatingRowColors(True)
        column.addWidget(table, 1)
        self.note = QLabel("", objectName="detail", wordWrap=True)
        self.note.setTextFormat(Qt.TextFormat.PlainText)
        self.note.setMinimumHeight(70)
        self.note.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        column.addWidget(self.note)
        table.itemSelectionChanged.connect(self._selection)

    def refresh(self):
        self.back.setText("返回图像工程" if self.owner.project else "返回工作台")
        table = self.table
        records = self.runner.records
        table.setRowCount(0)
        table.setRowCount(len(records))
        for i, record in enumerate(records):
            for j, value in enumerate((record.time, record.title, record.specimen or "—",
                                       record.status, f"{record.seconds:.2f} 秒")):
                field = QTableWidgetItem(value)
                field.setToolTip(value)
                table.setItem(i, j, field)
        if records:
            table.selectRow(0)
        self._selection()

    def _selection(self):
        row = self.table.currentRow()
        if 0 <= row < len(self.runner.records):
            item = self.runner.records[row]
            self.note.setText(item.detail or f"{item.title} · {item.status}")
        else:
            self.note.setText("当前任务运行中。" if self.runner.active else "打开照片或开始分割后，任务记录会显示在这里。")


class Finder(SurfaceDialog):
    """Keyboard-first command search with an exact particle lookup for the active project."""

    def __init__(self, owner):
        super().__init__(owner)
        self.owner = owner
        self.setWindowTitle("搜索操作与颗粒")
        self.setWindowModality(Qt.WindowModality.WindowModal)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.resize(530, 422)
        column = QVBoxLayout(self)
        column.setContentsMargins(14, 14, 14, 14)
        column.setSpacing(10)
        self.field = QLineEdit(placeholderText="搜索操作，或输入颗粒编号（如 G0023）")
        self.field.setObjectName("commandInput")
        self.field.setAccessibleName("搜索操作与颗粒")
        self.field.setClearButtonEnabled(True)
        column.addWidget(self.field)
        self.list = QListWidget(objectName="commands")
        self.list.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.list.setAccessibleName("匹配操作")
        column.addWidget(self.list, 1)
        column.addWidget(QLabel("↑ ↓  选择    ·    Enter  执行    ·    Esc  返回", objectName="pageHint"))
        self.field.installEventFilter(self)
        self.field.textChanged.connect(self._filter)
        self.field.returnPressed.connect(self._apply)
        self.list.itemClicked.connect(self._apply)
        self._filter("")

    def _filter(self, text):
        w = self.owner
        query = text.strip().casefold()
        self.list.clear()
        items = [
            ("导入原图", w.choose_image, "Ctrl+O"), ("打开工程", w.choose_project, "Ctrl+Shift+O"),
            ("工作台", lambda: w.page("home"), ""), ("任务记录", lambda: w.page("tasks"), ""),
            ("测量表作图  ·  Excel / ImageJ", w.open_tables, ""), ("独立文件分析  ·  CSD", w.open_csd, ""),
            ("打开练习工程", w.open_example, ""), ("操作示例", w._guide_for_tool, "F1"),
        ]
        if w.project:
            project_actions = [
                ("返回图像工程", w.show_project, ""), ("自动分割与计算", w.auto_btn.click, ""),
                ("灰度取样分割", w.open_gray_sampling, ""), ("设置每像素长度", w.device_calibration, ""),
                ("框选复核区", w._begin_area, "B"), ("查看结果  ·  CSD", w._view_results, "Ctrl+Shift+D"),
                ("保存工程", w.save_current, "Ctrl+S"), ("保存结果  ·  SVG", w._save_current_results, "Ctrl+E"),
                ("切换左侧工具", w.toggle_workflow, "F4"), ("切换颗粒详情", w.toggle_inspector, "F8"),
                ("专注复核", w.toggle_focus, "F11"), ("编辑记录", w._open_review_history, ""),
            ]

            def in_project(callback):
                def invoke():
                    w.show_project()
                    callback()
                return invoke

            items = [(name, in_project(fn), hotkey) for name, fn, hotkey in project_actions] + items
            candidate = query.upper()
            if candidate.isdecimal() and len(candidate) < 12:
                candidate = f"G{int(candidate):04d}"
            if candidate in w._review_positions:
                items.insert(0, (f"定位颗粒  ·  {candidate}", lambda: w.locate_grain(candidate), ""))
        self.callbacks = []
        for title, fn, shortcut in items:
            if query and query not in (title+" "+shortcut).casefold() and not title.startswith("定位颗粒"):
                continue
            item = QListWidgetItem(title + ("     " + shortcut if shortcut else ""))
            self.list.addItem(item)
            self.callbacks.append(fn)
        if self.callbacks:
            self.list.setCurrentRow(0)
        else:
            self.list.addItem("没有匹配的操作或颗粒")

    def eventFilter(self, field, event):
        if field is self.field and event.type() == QEvent.Type.KeyPress and event.key() in (Qt.Key.Key_Up, Qt.Key.Key_Down):
            move = 1 if event.key() == Qt.Key.Key_Down else -1
            self.list.setCurrentRow((self.list.currentRow()+move) % self.list.count())
            return True
        return super().eventFilter(field, event)

    def _apply(self, *_):
        i = self.list.currentRow()
        if 0 <= i < len(self.callbacks):
            action = self.callbacks[i]
            self.accept()
            action()

class DesktopMixin:
    def _build_navigation(self, body, content):
        from PySide6.QtWidgets import QStackedWidget

        self._focus_panels = None
        self._page = "home"
        self.navigation = Navigation(self)
        body.insertWidget(0, self.navigation)
        self.deck = QStackedWidget()
        self.home = Landing(self)
        self.deck.addWidget(self.home)
        self.deck.addWidget(self.splitter)
        self.records = None
        self.activity = Activity(self)
        self.runner.changed.connect(self._sync_task)
        content.addWidget(self.deck, 1)
        content.addWidget(self.activity)
        self.page("home")

    def _sync_task(self):
        self.navigation.buttons["tasks"].setText("任务运行中" if self.runner.active else "任务记录")
        self.navigation.buttons["tasks"].update()
        if self._page == "tasks":
            self.records.refresh()
        for field in (self.auto_btn, self.suggest_btn, self.mask_btn, self.gray_sampling_btn):
            field.setEnabled(self.project is not None and not self.runner.active)

    def page(self, key):
        if key == "image" and self.project is None:
            key = "home"
        self._page = key
        if key == "tasks":
            if self.records is None:
                self.records = RecordPage(self)
                self.deck.addWidget(self.records)
            self.records.refresh()
            self.deck.setCurrentWidget(self.records)
        elif key == "image":
            self.deck.setCurrentWidget(self.splitter)
        else:
            self.deck.setCurrentWidget(self.home)
        for widget in (self.open_btn, self.project_btn, self.save_btn, self.export_btn, self.results_btn,
                       self.more_button, self.document_title):
            widget.setVisible(key == "image")
        self.home_button.setVisible(key != "home")
        self.page_title.setText({"home": "工作台", "tasks": "任务记录", "image": ""}[key])
        self.page_title.setVisible(key != "image")
        self._adjust_shell()

    def _adjust_shell(self):
        w = self.width()
        editing = self._page == "image"
        self.navigation.sync(self._page, w < 1120)
        self.settings_button.setVisible(editing and w < 1120)
        self.inspector_button.setVisible(editing and w < 1120)
        self.project_btn.setVisible(editing and w >= 1250)
        self.home_button.setVisible(self._page != "home" and (w < 1120 or not editing))
        self.open_btn.setVisible(editing and w >= 1140)
        full = not editing or w >= 1360
        self.finder_button.setFixedWidth(205 if full else 94)
        if hasattr(self, "_queue_expanded"):
            self._fit_queue_options()
        self.workspace_layout.setContentsMargins(12 if editing else 0, 12 if editing else 0,
                                                14 if editing else 0, 6)
        self.navigation.updateGeometry()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "deck"):
            self._adjust_shell()

    def show_project(self):
        if self.project:
            self.page("image")
        else:
            self.choose_image()
            self.navigation.sync(self._page, self.width() < 1120)

    def _enter_project(self):
        if self.observations.parentWidget() is self.navigation.preset:
            self.metadata_layout.addWidget(self.observations)
            self.target.lineEdit().setPlaceholderText("目标矿物或元素")
            self.observations.show()
        self.page("image")
        self._sync_task()

    def toggle_workflow(self):
        if self.project:
            self.page("image")
            self._focus_panels = None
            self.workflow.setVisible(self.workflow.isHidden())

    def toggle_inspector(self):
        if self.project:
            self.page("image")
            self._focus_panels = None
            self.sidebar.setVisible(self.sidebar.isHidden())

    def toggle_focus(self):
        if not self.project:
            return
        self.page("image")
        if self._focus_panels is None:
            self._focus_panels = not self.workflow.isHidden(), not self.sidebar.isHidden()
            self.workflow.hide()
            self.sidebar.hide()
            self.notice("专注复核 · 按 F11 返回，按 F8 查看颗粒详情。")
        else:
            left, right = self._focus_panels
            self.workflow.setVisible(left)
            self.sidebar.setVisible(right)
            self._focus_panels = None
            self.notice("已恢复面板布局。")

    def locate_grain(self, key):
        self.show_project()
        self.sidebar.show()
        self._select(key)
        self.review_focus_selected()

    def find_command(self):
        finder = Finder(self)
        finder.open()
        finder.field.setFocus()
