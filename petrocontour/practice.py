"""NJU-094 practice project and read-only views in the original XPL coordinate system."""

from pathlib import Path

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen, QPixmap, QTransform
from PySide6.QtWidgets import QCheckBox, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from .canvas import _path
from .core import open_image
from .project import load_project, photo_sha256
from .window_frame import SurfaceDialog, WindowBar


ASSETS = Path(__file__).resolve().parent / "assets"
PHOTO = ASSETS / "demo-thin-section.jpg"

# Original XPL pixel edges -> reference pixel edges. Measured from these exact
# photographs, not a general rotation about the image centre. See docs/PRACTICE.md.
VIEWS = (
    ("正交偏光 · 原图", PHOTO,
     "8a6e4d4365d593a408a0b5cfef0dc40717594661607606915863b8c8b6a739e4", QTransform()),
    ("单偏光", ASSETS / "demo-ppl.jpg",
     "8c0888b55c387bdb7941d1a90b2e679b070812debfe5dab40889a8f38f7d2215",
     QTransform(0.99889355, 0.00112002, -0.00119512, 0.99917125, 8.20169, -3.17258)),
    ("正交偏光 · 转台 45°", ASSETS / "demo-xpl45.jpg",
     "d7a8cc5b9ddffd0049255690c5efb7d3d309df850ed0373fd9ae849c36a185ea",
     QTransform(0.70726927, -0.70694473, 0.70735586, 0.70714583, -212.41971, 618.93096)),
)


def load_practice():
    project = load_project(PHOTO.with_suffix(".pcproj"))
    if project.image_path != PHOTO or project.sha256 != VIEWS[0][2] or photo_sha256(PHOTO) != project.sha256:
        raise ValueError("练习轮廓与内置薄片不匹配，请重新安装完整的示例文件。")
    photo = open_image(PHOTO)
    if photo.image.size != project.image_size or photo.orientation != project.orientation:
        raise ValueError("练习薄片的尺寸或方向不匹配。")
    return photo, project


class _ComparisonPane(QWidget):
    def __init__(self, reference, outline):
        super().__init__()
        title, path, digest, projection = reference
        self.setAccessibleName(title)
        if photo_sha256(path) != digest:
            raise ValueError(f"{title}照片与配准记录不匹配。")
        self.photo = QPixmap(str(path))
        if self.photo.isNull():
            raise ValueError(f"无法读取{title}照片。")
        self.to_original = projection.inverted()[0]
        self.outline = outline
        self.show_outline = True
        # Exclude the printed scale. Clip in the reference frame so a contour
        # never appears over a region absent from the rotated photograph.
        self.coverage = QPainterPath()
        self.coverage.addRect(QRectF(self.photo.rect()))
        self.coverage.addRect(QRectF(1116, 957, 123, 60))
        self.partial = not self.coverage.contains(projection.map(outline))

    def toggle_outline(self, visible):
        self.show_outline = visible
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor("#252b39"))
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        bounds = self.outline.boundingRect()
        zoom = 0.80 * min(self.width() / max(1, bounds.width()), self.height() / max(1, bounds.height()))
        p.translate(self.width() / 2, self.height() / 2)
        p.scale(zoom, zoom)
        p.translate(-bounds.center())
        p.setClipPath(self.to_original.map(self.coverage))
        p.save()
        p.setWorldTransform(self.to_original, True)
        p.drawPixmap(0, 0, self.photo)
        p.restore()
        if self.show_outline:
            for color, width in (("#b2131c26", 3.4), ("#ffe474", 1.65)):
                pen = QPen(QColor(color), width)
                pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
                pen.setCosmetic(True)
                p.setPen(pen)
                p.drawPath(self.outline)
        p.end()


class PracticeComparison(SurfaceDialog):
    def __init__(self, owner, grain):
        super().__init__(owner, objectName="practiceComparison")
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle("练习薄片 · 偏光对照")
        self.setMinimumSize(740, 385)
        screen = owner.screen().availableGeometry()
        self.resize(min(1140, screen.width() - 48), min(570, screen.height() - 64))
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 10, 16, 15)
        layout.setSpacing(10)
        bar = WindowBar(self)
        bar.title(f"偏光对照    /    NJU-094    ·    {grain.id}").setTextFormat(Qt.TextFormat.PlainText)
        self.toggle = QCheckBox("显示当前轮廓", checked=True)
        bar.actions.addWidget(self.toggle)
        layout.addWidget(bar)
        row = QHBoxLayout()
        row.setSpacing(10)
        layout.addLayout(row, 1)
        outline = _path(grain.polygon.points, grain.polygon.rings[1:])
        self.panes = []
        for reference in VIEWS:
            pane = _ComparisonPane(reference, outline)
            self.panes.append(pane)
            self.toggle.toggled.connect(pane.toggle_outline)
            column = QVBoxLayout()
            caption = reference[0] + ("  ·  部分在视野外" if pane.partial else "")
            column.addWidget(QLabel(caption, objectName="fileTitle"))
            column.addWidget(pane, 1)
            row.addLayout(column, 1)
        layout.addWidget(QLabel(
            "三张照片已按原图近似对齐，灰色区域没有对应影像。隐藏轮廓检查外缘，留意内部裂隙和邻近晶体。"
            "测量始终使用原图坐标。", objectName="guideNote", wordWrap=True))
