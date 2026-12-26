"""Preview reversible changes against the original photo before touching the project."""

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QCheckBox, QDoubleSpinBox, QFormLayout, QFrame, QHBoxLayout, QLabel, QPushButton,
    QSpinBox, QVBoxLayout,
)

from .canvas import AnnotationCanvas
from .guides import dialog_bar
from .project_output import PALETTE
from .window_frame import SurfaceDialog


class OutlinePreview(SurfaceDialog):
    def __init__(self, owner, title, action):
        super().__init__(owner)
        self.setWindowTitle(title)
        self.setMinimumSize(760, 455)
        self.resize(min(1020, owner.screen().availableGeometry().width() - 36),
                    min(650, owner.screen().availableGeometry().height() - 54))
        self.owner = owner
        self.size_px = owner.photo.image.size
        self.items = []
        root = QVBoxLayout(self)
        root.setContentsMargins(14, 10, 14, 14)
        root.addWidget(dialog_bar(self, title, "review"))
        row = QHBoxLayout()
        root.addLayout(row, 1)
        self.preview = AnnotationCanvas()
        self.preview.show_subset(owner.canvas, ())
        self.preview.set_mode("pan")
        self.preview.set_roi_visible(False)
        row.addWidget(self.preview, 1)
        panel = QFrame(objectName="inspector")
        panel.setFixedWidth(295)
        column = QVBoxLayout(panel)
        self.form = QFormLayout()
        self.form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        column.addLayout(self.form)
        column.addStretch()
        self.status = QLabel(objectName="detail", wordWrap=True, textFormat=Qt.TextFormat.PlainText)
        column.addWidget(self.status)
        show = QCheckBox("显示预览轮廓", checked=True)
        show.toggled.connect(lambda checked: self.preview.set_layer("overlay" if checked else "original"))
        column.addWidget(show)
        fit = QPushButton("显示整图")
        fit.clicked.connect(self.preview.fit_image)
        focus = QPushButton("聚焦轮廓")
        focus.clicked.connect(self.focus)
        zoom = QHBoxLayout()
        zoom.addWidget(fit)
        zoom.addWidget(focus)
        column.addLayout(zoom)
        row.addWidget(panel)
        footer = QHBoxLayout()
        root.addLayout(footer)
        footer.addWidget(QLabel("滚轮缩放，拖动平移。取消会保留原工程。", objectName="subtle"))
        footer.addStretch()
        cancel = QPushButton("取消")
        cancel.clicked.connect(self.reject)
        footer.addWidget(cancel)
        self.apply = QPushButton(action, objectName="primary", enabled=False)
        self.apply.clicked.connect(self.accept)
        footer.addWidget(self.apply)
        self.delay = QTimer(self, interval=160, singleShot=True)
        self.delay.timeout.connect(self.refresh)

    def queue(self, *_):
        self.items = []
        self.apply.setEnabled(False)
        self.status.setText("正在更新预览…")
        self.delay.start()

    def refresh(self):
        self.delay.stop()
        self.prepared = None
        try:
            self.items, text = self.calculate()
        except (ValueError, RuntimeError, OverflowError) as error:
            self.items, text = [], str(error)
        self.status.setText(text)
        self.apply.setEnabled(bool(self.items))
        if self.prepared is not None:
            self.preview.set_annotations(None, (), prepared=self.prepared)
            return
        self.preview.set_annotations(None, [(i, p.points, p.rings[1:]) for i, (_, p) in enumerate(self.items)])
        self.preview.set_colors({i: PALETTE[i % len(PALETTE)] for i in range(len(self.items))})

    def focus(self):
        self.preview.fit_grains(range(len(self.items)))

    def showEvent(self, event):
        super().showEvent(event)
        QTimer.singleShot(0, self.focus)


class RuleDialog(OutlinePreview):
    def __init__(self, owner, grain):
        super().__init__(owner, f"矩形规则细分   /   {grain.id}", "应用细分")
        self.grain = grain
        self.calibration = owner.project.calibration
        m = next((m for m in owner._measured.measurements if m.grain_id == grain.id), None) if owner._measured else None
        self.ratio = QDoubleSpinBox(minimum=1, maximum=100, value=3, singleStep=0.25, prefix="1 ∶ ")
        self.angle = QDoubleSpinBox(minimum=-180, maximum=180, value=(m.angle_deg or 0) if m else 0, suffix=" °")
        self.columns = QSpinBox(minimum=1, maximum=100, value=1)
        self.form.addRow(QLabel("按晶体习性试分", objectName="section"))
        self.form.addRow(QLabel("例如斜长石板条边界不清时，先设宽长比 1∶3，再调整长边方向。", wordWrap=True))
        self.form.addRow("矩形宽长比", self.ratio)
        self.form.addRow("长边方向", self.angle)
        self.form.addRow("沿长边分段", self.columns)
        unit = self.calibration.unit if self.calibration else "px"
        self.form.addRow(QLabel(f"从图像向右顺时针计角，按 {unit} 计算。沿短边自动排布，边缘按原轮廓裁切，保留孔洞。"
                               "网格是假设，实际子颗粒比例会有偏差。", objectName="subtle", wordWrap=True))
        for field in (self.angle, self.ratio, self.columns):
            field.valueChanged.connect(self.queue)
        self.initializing = True
        self.refresh()
        self.initializing = False

    def description(self):
        return f"宽长 1∶{self.ratio.value():g}，方向 {self.angle.value():g}°，长边 {self.columns.value()} 段"

    def calculate(self):
        from .rule_split import SingleCell, rectangular_split

        try:
            parts = rectangular_split(self.grain.polygon, *self.size_px, ratio=self.ratio.value(),
                                      angle=self.angle.value(), columns=self.columns.value(),
                                      calibration=self.calibration)
        except SingleCell:
            if not self.initializing or self.columns.value() != 1:
                raise
            self.columns.setValue(2)
            self.delay.stop()
            return self.calculate()
        return [(self.grain.category, p) for p in parts], f"预计 {len(parts)} 颗 · 保留全部前景像素\n应用后均待复核。"

    def focus(self):
        self.preview.focus_polygon(self.grain.polygon.exterior_points, padding=32)
