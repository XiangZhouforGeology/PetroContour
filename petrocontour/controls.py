"""Small, keyboard-accessible controls for the analysis workspace."""

from PySide6.QtCore import QEvent, QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QActionGroup, QIcon, QPainter, QPen, QPixmap, QPolygonF
from PySide6.QtWidgets import (
    QAbstractButton, QButtonGroup, QComboBox, QFrame, QHBoxLayout, QLabel, QLayout,
    QMenu, QPushButton, QSizePolicy, QStyle, QStyledItemDelegate, QToolButton, QToolTip,
    QVBoxLayout, QWidget,
)

from .mineral_notes import MINERAL_NOTES, OBSERVATION_NOTES, Entry
from .theme import THEMES, tone
from .window_frame import SurfaceDialog, WindowBar


class FileLabel(QLabel):
    def paintEvent(self, event):
        if self.width() < 36:
            return
        text = self.fontMetrics().elidedText(self.text(), Qt.TextElideMode.ElideMiddle, self.width())
        p = QPainter(self)
        p.setPen(tone(self, "ink" if self.objectName() == "fileTitle" else "muted"))
        p.drawText(self.rect(), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, text)


class BrandMark(QWidget):
    def __init__(self):
        super().__init__()
        self.setFixedSize(34, 34)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(tone(self, "action"))
        p.drawRoundedRect(QRectF(0, 0, 34, 34), 9, 9)
        p.setPen(QPen(tone(self, "on_action"), 1.4))
        p.drawPolygon(QPolygonF([QPointF(x, y) for x, y in
                                 [(6, 18), (11, 8), (21, 6), (28, 13), (26, 23), (16, 28), (8, 25)]]))
        p.drawLine(11, 8, 18, 16)
        p.drawLine(18, 16, 28, 13)
        p.drawLine(18, 16, 16, 28)


def _paint_info(painter):
    painter.drawEllipse(QPointF(), 7, 7)
    painter.drawLine(0, 0, 0, 3)
    painter.drawPoint(QPointF(0, -3))


class GlyphButton(QAbstractButton):
    """Paint inside the hit area, independent of font glyphs and Qt button padding."""

    def __init__(self, title, parent=None, *, clear=False):
        super().__init__(parent)
        self.clear = clear
        self.on_primary = False
        self.setFixedSize(22, 22)
        self.setAccessibleName(title)
        self.setToolTip(title)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        active = self.underMouse() or self.hasFocus() or self.isDown()
        p.translate(self.width() / 2, self.height() / 2)
        if active:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(tone(self, "hover"))
            p.drawEllipse(QPointF(), 8.5, 8.5)
        role = "accent" if active or not self.clear else "muted"
        if self.on_primary and not active and self.parentWidget().field.isEnabled():
            role = "on_action"
        p.setPen(QPen(tone(self, role),
                      1.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        if self.clear:
            p.drawLine(-4, -4, 4, 4)
            p.drawLine(-4, 4, 4, -4)
        else:
            _paint_info(p)


class LayerSwitch(QFrame):
    currentIndexChanged = Signal(int)
    choices = (("原图", "original", "隐藏轮廓，查看照片"),
               ("叠加复核", "overlay", "在照片上检查颗粒边界"),
               ("分割图", "mask", "在深色背景上查看分割结果"))

    def __init__(self):
        super().__init__(objectName="layers")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(3, 3, 3, 3)
        layout.setSpacing(2)
        self.group = QButtonGroup(self)
        for index, (name, _, tip) in enumerate(self.choices):
            tab = QPushButton(name, objectName="layer", checkable=True)
            tab.setToolTip(tip)
            tab.setCursor(Qt.CursorShape.PointingHandCursor)
            self.group.addButton(tab, index)
            layout.addWidget(tab)
        self.group.idToggled.connect(self._changed)
        self.setCurrentIndex(1)

    def _changed(self, index, checked):
        if checked:
            self.currentIndexChanged.emit(index)

    def currentData(self):
        return self.choices[self.group.checkedId()][1]

    def setCurrentIndex(self, index):
        self.group.button(index).setChecked(True)


class ImageToolbar(QFrame):
    """Keep layer selection and viewport controls on a single responsive line."""

    def __init__(self, canvas, pan):
        super().__init__(objectName="canvasBar")
        self.setMinimumWidth(374)
        self.setFixedHeight(54)
        self.row = QHBoxLayout(self)
        self.row.setSizeConstraint(QLayout.SizeConstraint.SetNoConstraint)
        self.layer = LayerSwitch()
        self.row.addWidget(self.layer)
        self.title = FileLabel("图像视野", objectName="fileTitle")
        self.title.setTextFormat(Qt.TextFormat.PlainText)
        self.title.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.row.addWidget(self.title, 1)
        self.pan = pan
        self.pan.setObjectName("pan")
        self.pan.setAccessibleName("平移视野")
        self.pan.setToolTip("平移视野 · H。按住空格可临时平移。")
        self.row.addWidget(pan)
        self.zoom = QLabel("—", objectName="zoomValue")
        self.zoom.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.zoom.setAccessibleName("当前缩放比例")
        canvas.zoom_changed.connect(lambda value: self.zoom.setText(f"{value:.0%}"))
        self.buttons = []
        for text, slot, tip in (
            ("−", canvas.zoom_out, "缩小"), ("＋", canvas.zoom_in, "放大"),
            ("适合", canvas.fit_image, "适合窗口"), ("1:1", canvas.original_size, "原始像素尺寸"),
        ):
            action = QPushButton(text, objectName="zoom")
            action.setToolTip(tip)
            action.setAccessibleName(tip)
            action.clicked.connect(slot)
            self.buttons.append(action)
            self.row.addWidget(action)
            if len(self.buttons) == 1:
                self.row.addWidget(self.zoom)
        self._compact = None
        self._arrange()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._arrange()

    def _arrange(self):
        compact = self.width() < 625
        if compact == self._compact:
            return
        self._compact = compact
        gap, margin = (2, 4) if compact else (6, 10)
        self.row.setSpacing(gap)
        self.row.setContentsMargins(margin, 6, margin, 6)
        self.layer.setFixedWidth(140 if compact else 190)
        self.pan.setText("平移" if compact else "平移视野  H")
        self.pan.setFixedWidth(36 if compact else 94)
        self.zoom.setFixedWidth(max(37 if compact else 43, self.zoom.fontMetrics().horizontalAdvance('2400%')))
        widths = (22, 22, 32, 40) if compact else (30, 30, 46, 40)
        for action, width in zip(self.buttons, widths):
            action.setFixedWidth(width)


class ThemeButton(QToolButton):
    chosen = Signal(str)

    def __init__(self):
        super().__init__(objectName="themes")
        self.setText("主题")
        self.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        menu = QMenu(self)
        self.setMenu(menu)
        self.group = QActionGroup(self)
        self.items = {}
        for key, palette in THEMES.items():
            swatch = QPixmap(16, 16)
            swatch.fill(palette["action"])
            action = menu.addAction(QIcon(swatch), palette["name"])
            action.setCheckable(True)
            action.triggered.connect(lambda _, value=key: self.chosen.emit(value))
            self.group.addAction(action)
            self.items[key] = action

    def select(self, key):
        self.items[key].setChecked(True)
        self.setIcon(self.items[key].icon())
        self.setToolTip("切换界面主题 · 当前为" + THEMES[key]["name"])


HELP = {
    "target": ("目标矿物与元素", (
        ("记录研究对象", "在下拉列表选常见矿物，输入“辉石”筛选，或直接填“普通辉石·斑晶”。点 × 清空名称。"),
        ("如果研究的是元素", "例如研究 Fe 富集区，可以自填“Fe 富集区”。已有与原图对齐的二值图时，点“导入类别或元素掩膜”，零值为背景。"),
        ("怎样让结果只统计某一类？", "目标名称只写入工程和结果说明。分割后选颗粒，在右侧“设置类别”，再在“查看结果”中勾选所需类别。"),
    ), "灰度相近或同一元素富集的区域可能属于不同矿物。请结合观测资料复核。"),
    "spacing": ("每像素长度", (
        ("已有仪器标定", "输入图像中 1 个像素对应的实际长度。例如 200 px 对应 100 µm，填写 0.5，单位选 µm。"),
        ("像素宽高不同", "取消“横纵比例相同”，按同一单位分别填写横向和纵向数值。"),
        ("照片只有刻线", "改用“点两端标定比例尺”，在图中点刻线两端，输入整段实际长度。"),
    ), "裁切通常不改变每像素长度。若图像经过缩放，请用缩放后的标尺重新核定。"),
    "automatic": ("一键分割并计算", (
        ("先选范围", "整图含文字、标尺或黑边时，先圈定分析区。未标定仍能得到像素测量和轴比。"),
        ("检查自动选择的明暗", "软件按灰度将画面分为两组，提取占比较小的一组。若选中了基质，请改用“按明暗或颜色分割”。"),
        ("小颗粒为什么少了？", "初始最小面积为 20 px²。候选密集时自动提高下限，分割栏会显示实际条件。研究细粒时建议缩小分析区，手动指定面积。"),
    ), "自动轮廓均待复核。计算 CSD 前，请核对类别、最小粒径与标尺。"),
    "mask": ("导入类别或元素掩膜", (
        ("准备掩膜", "用与原图同尺寸、同朝向、位置对齐的单通道整数图。背景为 0，目标区域用非零值。"),
        ("一张图有多个类别", "例如 1 代表斜长石，2 代表辉石，勾选“按不同非零整数值区分类别”。普通二值图不必勾选。"),
        ("有多张元素图", "请先确定各元素的目标区域并转为掩膜。多图重叠时先明确重叠像素的归属，或分别分析。"),
    ), "连续灰度原图请用“点取多组灰度”，避免把每个灰度级都当作一个类别。"),
}


class FieldHelp(SurfaceDialog):
    """Read-only browsing has a separate selector and never emits project edits."""

    def __init__(self, owner, key, value, *, from_list=False):
        super().__init__(owner, objectName="fieldHelp")
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        mineral = key == "target"
        observation = key == "illumination"
        title = "观测方式" if observation else HELP[key][0]
        self.setWindowTitle(title)
        self.setFixedWidth(470 if mineral or observation else 430)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 12, 18, 16)
        layout.setSpacing(7)
        bar = WindowBar(self, resizable=False)
        bar.title(title)
        layout.addWidget(bar)
        if mineral:
            _, steps, note = HELP[key]
            custom = value and value not in MINERAL_NOTES
            label = "自定义 · " + value if custom else "如何填写研究目标"
            subtitle = "自定义名称没有预设的镜下特征。" if custom else "从上方列表选择矿物，查阅对应的镜下特征。"
            self.entries = {label: Entry(subtitle, steps, note), **MINERAL_NOTES}
        elif observation:
            self.entries = OBSERVATION_NOTES
        else:
            _, steps, note = HELP[key]
            self.entries = {title: Entry("", steps, note)}
        self.browser = QComboBox(objectName="helpBrowser")
        self.browser.setAccessibleName("查阅矿物" if mineral else "查阅观测方式")
        self.browser.setMaxVisibleItems(12)
        self.browser.addItems(list(self.entries))
        self.browser.setCurrentIndex(max(0, self.browser.findText(value)))
        self.browser.setVisible(mineral or observation)
        layout.addWidget(self.browser)
        self.subtitle = QLabel(objectName="helpSubtitle")
        self.subtitle.setWordWrap(True)
        layout.addWidget(self.subtitle)
        self.sections = []
        for _ in range(3):
            heading = QLabel(objectName="fileTitle")
            paragraph = QLabel(objectName="welcome", wordWrap=True)
            self.sections.append((heading, paragraph))
            layout.addWidget(heading)
            layout.addWidget(paragraph)
            layout.addSpacing(3)
        self.note = QLabel(objectName="guideNote", wordWrap=True)
        layout.addWidget(self.note)
        footer = QHBoxLayout()
        if mineral or observation:
            footer.addWidget(QLabel("在这里查阅不会更改工程中的选择。", objectName="subtle"))
        footer.addStretch()
        done = QPushButton("返回列表" if from_list else "知道了", objectName="primary")
        done.clicked.connect(self.accept)
        footer.addWidget(done)
        layout.addLayout(footer)
        self.browser.currentTextChanged.connect(self._display)
        self._display(self.browser.currentText())

    def _display(self, name):
        entry = self.entries[name]
        self.subtitle.setText(entry.subtitle)
        self.subtitle.setVisible(bool(entry.subtitle))
        for (title, body), (heading, paragraph) in zip(self.sections, entry.sections, strict=True):
            title.setText(heading)
            body.setText(paragraph)
        self.note.setText(entry.note)
        self.layout().activate()
        self.adjustSize()


class _OptionDelegate(QStyledItemDelegate):
    """The name selects an item. The right-hand column only opens its notes."""

    info_width = 34

    def __init__(self, view, field, key):
        super().__init__(view)
        self.field = field
        self.key = key
        self.dropdown = view is field.view()
        self.pressed = None
        view.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        view.setMouseTracking(True)
        view.viewport().setCursor(Qt.CursorShape.PointingHandCursor)
        view.setItemDelegate(self)
        # QComboBox and QCompleter both commit on release, before editorEvent.
        view.installEventFilter(self)
        view.viewport().installEventFilter(self)

    def sizeHint(self, option, index):
        return QSize(160, max(32, option.fontMetrics.height() + 12))

    def paint(self, painter, option, index):
        row = option.rect
        active = option.state & (QStyle.StateFlag.State_Selected | QStyle.StateFlag.State_MouseOver)
        painter.save()
        painter.fillRect(row, tone(self.field, "soft" if active else "panel"))
        text = row.adjusted(10, 0, -self.info_width, 0)
        painter.setPen(tone(self.field, "accent" if active else "ink"))
        name = option.fontMetrics.elidedText(index.data(), Qt.TextElideMode.ElideRight, text.width())
        painter.drawText(text, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, name)
        painter.translate(row.right() + 1 - self.info_width / 2, row.y() + row.height() / 2)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(tone(self.field, "accent"), 1.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        _paint_info(painter)
        painter.restore()

    def _show_notes(self, index):
        view = self.parent()
        row, name = index.row(), index.data()
        scroll = view.verticalScrollBar().value()
        if self.dropdown:
            self.field.hidePopup()
        else:
            view.hide()

        def resume():
            if not self.field.isVisible() or not self.field.isEnabled():
                return
            if self.dropdown:
                self.field.showPopup()
            else:
                self.field.completer().complete()
            # Restore the highlight and scroll position, not the field value.
            view.setCurrentIndex(view.model().index(row, 0))
            view.verticalScrollBar().setValue(scroll)

        dialog = FieldHelp(self.field.window(), self.key, name, from_list=True)
        dialog.accepted.connect(resume)
        dialog.open()

    def eventFilter(self, source, event):
        kind = event.type()
        view = self.parent()
        if kind == QEvent.Type.Show and source is view and self.dropdown:
            # A cancelled hover or keyboard preview is not the next selection.
            current = view.model().index(max(0, self.field.currentIndex()), 0)
            view.setCurrentIndex(current)
            view.scrollTo(current)
        if kind == QEvent.Type.Hide:
            self.pressed = None
        if kind in (QEvent.Type.ShortcutOverride, QEvent.Type.KeyPress) and event.key() == Qt.Key.Key_F1:
            event.accept()
            if kind == QEvent.Type.KeyPress and view.currentIndex().isValid():
                self._show_notes(view.currentIndex())
            return True
        if kind not in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonRelease,
                        QEvent.Type.MouseButtonDblClick, QEvent.Type.ToolTip) or source is view:
            return False
        pos = event.pos() if kind == QEvent.Type.ToolTip else event.position().toPoint()
        index = view.indexAt(pos)
        hit = index.isValid() and pos.x() > view.visualRect(index).right() - self.info_width
        if kind == QEvent.Type.ToolTip:
            if hit:
                QToolTip.showText(event.globalPos(), f"查看「{index.data()}」的说明 · F1",
                                  source, view.visualRect(index))
            return hit
        if event.button() != Qt.MouseButton.LeftButton:
            return False
        if kind != QEvent.Type.MouseButtonRelease:
            # Native combo popups can ignore a quick release just after opening.
            # Only commit a full press and release on the same name. Completion
            # text is still handled by QCompleter using its filtered model.
            if index.isValid() and (hit or self.dropdown):
                self.pressed = (index.data(), hit)
                return True
            return False
        pressed, self.pressed = self.pressed, None
        if pressed == (index.data(), hit):
            if hit:
                self._show_notes(index)
            else:
                row, name = index.row(), index.data()
                self.field.hidePopup()
                self.field.setCurrentIndex(row)
                self.field.activated.emit(row)
                self.field.textActivated.emit(name)
        return hit or pressed is not None


class WithHelp(QWidget):
    """Overlay a separate accessible click target inside a button or combo border."""

    def __init__(self, owner, field, key):
        super().__init__()
        self.field = field
        self._combo = isinstance(field, QComboBox)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        field.setProperty("inlineHelp", True)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(field)
        title = "观测方式" if key == "illumination" else HELP[key][0]
        self.info = GlyphButton("了解" + title, self)
        self.info.on_primary = field.objectName() == "primary"
        self.info.setObjectName("info_" + key)
        self.info.clicked.connect(lambda: self._show_help(owner, key))
        if self._combo:
            def describe(value):
                tip = "了解" + (value if value in MINERAL_NOTES or value in OBSERVATION_NOTES else title)
                self.info.setAccessibleName(tip)
                self.info.setToolTip(tip)
            field.currentTextChanged.connect(describe)
            describe(field.currentText())

            field.setAccessibleDescription("在下拉列表按 F1 查看当前行的说明，按回车选择。")
            _OptionDelegate(field.view(), field, key)
            if field.completer():
                _OptionDelegate(field.completer().popup(), field, key)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        inset = 26 if self._combo else 6
        self.info.move(self.width() - self.info.width() - inset, (self.height() - self.info.height()) // 2)
        self.info.raise_()

    def _show_help(self, owner, key):
        value = self.field.currentText().strip() if self._combo else ""
        dialog = FieldHelp(owner, key, value)
        dialog.open()
