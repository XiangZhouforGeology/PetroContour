"""Small, keyboard-accessible controls for the analysis workspace."""

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QActionGroup, QIcon, QPainter, QPen, QPixmap, QPolygonF
from PySide6.QtWidgets import (
    QAbstractButton, QButtonGroup, QDialog, QFrame, QHBoxLayout, QLabel,
    QMenu, QPushButton, QToolButton, QVBoxLayout, QWidget,
)

from .theme import THEMES, tone
from .window_frame import WindowBar


class FileLabel(QLabel):
    def paintEvent(self, event):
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


class GlyphButton(QAbstractButton):
    """Paint inside the hit area, independent of font glyphs and Qt button padding."""

    def __init__(self, title, parent=None, *, clear=False):
        super().__init__(parent)
        self.clear = clear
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
        p.setPen(QPen(tone(self, "accent" if active or not self.clear else "muted"),
                      1.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        if self.clear:
            p.drawLine(-4, -4, 4, 4)
            p.drawLine(-4, 4, 4, -4)
        else:
            p.drawEllipse(QPointF(), 7, 7)
            p.drawLine(0, 0, 0, 3)
            p.drawPoint(QPointF(0, -3))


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
    "illumination": ("观测方式", (
        ("单偏光（PPL）", "只有起偏镜时选这一项。可观察矿物颜色、突起、解理等特征。"),
        ("正交偏光（XPL）", "起偏镜和检偏镜正交时选这一项。可观察干涉色、消光、双晶等特征。"),
        ("反射光 / 背散射电子（BSE）", "反射光显微照片选“反射光”。扫描电镜背散射图选“背散射电子”，可用多组灰度取样。"),
    ), "以拍摄记录为准。无法确认时保留“观测方式未注明”。此项不会改变分割算法或重设标尺。"),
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


def info_row(owner, field, key):
    title, sections, note = HELP[key]

    def show():
        dialog = QDialog(owner, objectName="fieldHelp")
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.setWindowTitle(title)
        dialog.setFixedWidth(430)
        layout = QVBoxLayout(dialog)
        layout.setContentsMargins(18, 12, 18, 16)
        layout.setSpacing(7)
        bar = WindowBar(dialog, resizable=False)
        bar.title(title)
        layout.addWidget(bar)
        for heading, paragraph in sections:
            layout.addWidget(QLabel(heading, objectName="fileTitle"))
            layout.addWidget(QLabel(paragraph, objectName="welcome", wordWrap=True))
            layout.addSpacing(5)
        layout.addWidget(QLabel(note, objectName="guideNote", wordWrap=True))
        done = QPushButton("知道了", objectName="primary")
        done.clicked.connect(dialog.accept)
        layout.addWidget(done, alignment=Qt.AlignmentFlag.AlignRight)
        dialog.open()

    info = GlyphButton("了解" + title)
    info.setObjectName("info_" + key)
    info.clicked.connect(show)
    row = QHBoxLayout()
    row.setSpacing(4)
    row.addWidget(field, 1)
    row.addWidget(info)
    return row
