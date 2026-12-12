"""Client-side title bars with Qt's platform-native move and resize operations."""

from PySide6.QtCore import QEvent, QRect, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (
    QApplication, QDialog, QFrame, QHBoxLayout, QLabel, QPushButton, QSizePolicy, QWidget,
)

from .theme import tone


class SurfaceDialog(QDialog):
    """Paint the dialog surface explicitly on the translucent native window."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.setWindowFlag(Qt.WindowType.FramelessWindowHint, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(QPen(tone(self, "edge"), 1))
        p.setBrush(tone(self, "bg"))
        radius = 0 if self.isMaximized() or self.isFullScreen() else 12
        p.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), radius, radius)


def _rounded(widget, value):
    if widget is None or widget.property("roundedWindow") == value:
        return
    widget.setProperty("roundedWindow", value)
    if widget.isVisible():
        widget.style().unpolish(widget)
        widget.style().polish(widget)
        widget.update()


class _WindowButton(QPushButton):
    def __init__(self, title, role, slot):
        super().__init__(title)
        self.role = role
        self.setObjectName("windowClose" if role == "close" else "windowControl")
        self.setFixedSize(40, 34)
        self.setAutoDefault(False)
        self.setToolTip(title)
        self.setAccessibleName(title)
        self.clicked.connect(slot)

    def paintEvent(self, event):
        p = QPainter(self)
        active = self.underMouse() or self.isDown() or self.hasFocus()
        if active:
            p.setBrush(QColor("#bd3445") if self.role == "close" else tone(self, "hover"))
            p.setPen(Qt.PenStyle.NoPen)
            p.drawRoundedRect(self.rect(), 5, 5)
        p.setPen(QPen(QColor("#ffffff") if active and self.role == "close" else tone(self, "ink"), 1.2))
        p.translate(self.width() // 2, self.height() // 2)
        if self.role == "min":
            p.drawLine(-6, 0, 6, 0)
        elif self.role == "max":
            if self.window().isMaximized():
                p.drawLine(-3, -6, 6, -6)
                p.drawLine(6, -6, 6, 3)
                p.drawLine(6, 3, 4, 3)
                p.drawLine(-3, -6, -3, -4)
                p.drawRect(-6, -3, 9, 9)
            else:
                p.drawRect(-5, -5, 10, 10)
        else:
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            p.drawLine(-5, -5, 5, 5)
            p.drawLine(-5, 5, 5, -5)
        p.end()


class _ResizeEdge(QWidget):
    def __init__(self, parent, edges, cursor):
        super().__init__(parent)
        self.edges = edges
        self.setCursor(cursor)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.window().windowHandle().startSystemResize(self.edges)
            event.accept()


class WindowBar(QFrame):
    """Space on the left belongs to the document. Controls on the right keep their own input."""

    def __init__(self, owner, *, main=False, resizable=True):
        if main:
            owner.setWindowFlag(Qt.WindowType.FramelessWindowHint, True)
            owner.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        super().__init__(owner)
        self._main = main
        self.setObjectName("header" if main else "dialogBar")
        if main:
            _rounded(owner.centralWidget(), True)
            _rounded(self, True)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.row = QHBoxLayout(self)
        self.row.setContentsMargins(16 if main else 0, 9 if main else 0, 9 if main else 0, 9 if main else 2)
        self.row.setSpacing(7)
        self.actions = QHBoxLayout()
        self.actions.setSpacing(7)
        self.row.addLayout(self.actions, 1)
        self.row.addSpacing(6)
        self._press = None
        self._edges = []
        self.max_button = None
        if main:
            self.min_button = _WindowButton("最小化", "min", owner.showMinimized)
            self.row.addWidget(self.min_button)
        if resizable:
            self.max_button = _WindowButton("最大化", "max", self._toggle)
            self.row.addWidget(self.max_button)
            edge, cursor = Qt.Edge, Qt.CursorShape
            left, right, top, bottom = edge.LeftEdge, edge.RightEdge, edge.TopEdge, edge.BottomEdge
            for sides, shape in (
                (top, cursor.SizeVerCursor), (bottom, cursor.SizeVerCursor),
                (left, cursor.SizeHorCursor), (right, cursor.SizeHorCursor),
                (top | left, cursor.SizeFDiagCursor), (bottom | right, cursor.SizeFDiagCursor),
                (top | right, cursor.SizeBDiagCursor), (bottom | left, cursor.SizeBDiagCursor),
            ):
                self._edges.append(_ResizeEdge(owner, sides, shape))
        self.close_button = _WindowButton("关闭", "close", owner.close)
        self.row.addWidget(self.close_button)
        owner.installEventFilter(self)

    def title(self, text):
        label = QLabel(text, objectName="section")
        label.setTextFormat(Qt.TextFormat.PlainText)
        label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.actions.addWidget(label, 1)
        return label

    def _toggle(self):
        if self.max_button:
            window = self.window()
            if window.isMaximized():
                window.showNormal()
            else:
                window.showMaximized()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._press = event.globalPosition().toPoint()
            event.accept()

    def mouseMoveEvent(self, event):
        if self._press is not None and event.buttons() & Qt.MouseButton.LeftButton:
            if (event.globalPosition().toPoint() - self._press).manhattanLength() >= QApplication.startDragDistance():
                self._press = None
                self.window().windowHandle().startSystemMove()

    def mouseReleaseEvent(self, event):
        self._press = None

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._press = None
            self._toggle()
            event.accept()

    def eventFilter(self, obj, event):
        if event.type() in (QEvent.Type.Show, QEvent.Type.WindowStateChange, QEvent.Type.Resize):
            maximized = obj.isMaximized()
            rounded = not (maximized or obj.isFullScreen())
            if self._main:
                _rounded(obj.centralWidget(), rounded)
                _rounded(self, rounded)
            if self.max_button:
                title = "还原" if maximized else "最大化"
                self.max_button.setAccessibleName(title)
                self.max_button.setToolTip(title)
                self.max_button.update()
            w, h, edge, corner = obj.width(), obj.height(), 5, 9
            boxes = (
                (corner, 0, w - 2*corner, edge), (corner, h-edge, w - 2*corner, edge),
                (0, corner, edge, h - 2*corner), (w-edge, corner, edge, h - 2*corner),
                (0, 0, corner, corner), (w-corner, h-corner, corner, corner),
                (w-corner, 0, corner, corner), (0, h-corner, corner, corner),
            )
            for grip, box in zip(self._edges, boxes):
                grip.setGeometry(QRect(*box))
                grip.setVisible(not maximized and not obj.isFullScreen())
                grip.raise_()
        return False
