"""Pixel-value sampling and calibrated-coordinate masks in the desktop app."""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass
import math
from pathlib import Path

import numpy as np
from PIL import Image
from PySide6.QtCore import QPointF, QRectF, QSignalBlocker, QThread, QTimer, Qt, Signal, Slot
from PySide6.QtGui import QColor, QIcon, QImage, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView, QButtonGroup, QComboBox, QDoubleSpinBox, QFileDialog,
    QFormLayout, QFrame, QHBoxLayout, QHeaderView, QLabel, QMessageBox, QPushButton,
    QSpinBox, QSplitter, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from .canvas import AnnotationCanvas, _path
from .gray_sampling import gray_pixels, open_gray, read_gray, recognize_grays
from .guides import dialog_bar
from .window_frame import SurfaceDialog
from .project_output import PALETTE

_MAX_SAMPLES = 64
_OVERLAY_TILE = 512
_OVERLAY_TILE_LIMIT = 24
_OVERLAY_PREVIEW_EDGE = 1536
_BASE_COLORS = PALETTE[:6]


def _color(index):
    if index < len(_BASE_COLORS):
        return QColor(_BASE_COLORS[index])
    return QColor.fromHsv((137 * index) % 360, 152 + index % 4 * 18, 248)


def _level_text(value):
    return f"{value:.10g}"


def _sample_colors(samples):
    groups = {}
    return tuple(groups.setdefault(s.mineral or i, len(groups)) for i, s in enumerate(samples))


def _label(text, style="subtle"):
    field = QLabel(text, objectName=style)
    field.setTextFormat(Qt.TextFormat.PlainText)
    return field


def _display_image(photo, pixels):
    if pixels.dtype == np.uint8:
        return photo.image
    valid = np.isfinite(pixels)
    if not valid.any():
        raise ValueError("图像没有有限的灰度值。")
    if pixels.dtype.kind == "f":
        low = float(np.min(pixels, where=valid, initial=np.inf))
        high = float(np.max(pixels, where=valid, initial=-np.inf))
    else:
        low, high = float(pixels.min()), float(pixels.max())
    display = np.zeros(pixels.shape, dtype=np.uint8)
    if high > low:
        for start in range(0, pixels.shape[0], 256):
            part = pixels[start:start + 256]
            values = (part.astype(float) - low) * (255 / (high - low))
            display[start:start + 256] = np.where(np.isfinite(values), values, 0).astype(np.uint8)
    else:
        display[valid] = 127
    return Image.fromarray(display)


@dataclass(frozen=True)
class _Sample:
    level: float
    x: int
    y: int
    mineral: str = ""


class _GrayCanvas(AnnotationCanvas):
    sampled = Signal(int, int)
    outside = Signal()

    def __init__(self, image, roi, source=None):
        super().__init__()
        self._class_map = None
        self._visible_class = None
        self._overlay_preview = None
        self._overlay_tiles = OrderedDict()
        self._markers = ()
        self.setAcceptDrops(False)
        self.setAccessibleName("从原图像素取样并查看灰度匹配结果")
        if source is None:
            self.set_image(image)
        else:
            self.share_image(source)
        if roi is not None:
            self._roi = _path(roi.points, roi.holes)
        self.setCursor(Qt.CursorShape.CrossCursor)

    def _refresh_cursor(self, view=None):
        if self._mode == "select" and not self._space_down and self._pan_start is None:
            self.setCursor(Qt.CursorShape.CrossCursor)
        else:
            super()._refresh_cursor(view)

    def mousePressEvent(self, event):
        if (event.button() == Qt.MouseButton.LeftButton and self._mode == "select" and not self._space_down):
            self.setFocus(Qt.FocusReason.MouseFocusReason)
            scene = self._to_scene(event.position())
            x, y = math.floor(scene.x()), math.floor(scene.y())
            if 0 <= x < self._image_rect.width() and 0 <= y < self._image_rect.height():
                center = QPointF(x + 0.5, y + 0.5)
                if self._roi.isEmpty() or self._roi.contains(center):
                    self.sampled.emit(x, y)
                else:
                    self.outside.emit()
            return
        super().mousePressEvent(event)

    def set_markers(self, samples, active):
        self._markers = tuple(samples)
        self._active = active
        self.update()

    def set_overlay(self, class_map, class_count, visible_class=None):
        palette = _sample_colors(self._markers)
        if (class_map is self._class_map and visible_class == self._visible_class
                and getattr(self, "_color_keys", None) == palette):
            return
        self._color_keys = palette
        self._class_map = class_map
        self._visible_class = visible_class
        self._overlay_preview = None
        self._overlay_tiles.clear()
        self._palette = [0] * (class_count + 1)
        for index in range(class_count):
            if visible_class is None or index == visible_class:
                color = _color(palette[index] if palette else index)
                self._palette[index + 1] = QColor(color.red(), color.green(), color.blue(), 116).rgba()
        if class_map is not None:
            height, width = class_map.shape
            longest = max(width, height)
            if longest > _OVERLAY_PREVIEW_EDGE:
                sx = max(1, round(width * _OVERLAY_PREVIEW_EDGE / longest))
                sy = max(1, round(height * _OVERLAY_PREVIEW_EDGE / longest))
                preview = Image.fromarray(class_map).resize((sx, sy), Image.Resampling.NEAREST)
                self._overlay_preview = self._colorize(np.asarray(preview))
            else:
                self._overlay_preview = self._colorize(class_map)
        self.update()

    def _colorize(self, labels):
        # The sampling dialog has at most 64 classes. Keep the index image,
        # with alpha in its color table, instead of three RGBA intermediates.
        pixels = np.ascontiguousarray(labels, dtype=np.uint8)
        height, width = labels.shape
        image = QImage(pixels.data, width, height, width, QImage.Format.Format_Indexed8).copy()
        image.setColorTable(self._palette)
        return image

    def _overlay_tile(self, x, y):
        key = x, y
        tile = self._overlay_tiles.get(key)
        if tile is None:
            tile = self._colorize(self._class_map[y:y + _OVERLAY_TILE, x:x + _OVERLAY_TILE])
            self._overlay_tiles[key] = tile
            if len(self._overlay_tiles) > _OVERLAY_TILE_LIMIT:
                self._overlay_tiles.popitem(last=False)
        else:
            self._overlay_tiles.move_to_end(key)
        return tile

    def _paint_image(self, painter, visible):
        super()._paint_image(painter, visible)
        preview = self._overlay_preview
        if preview is not None:
            height, width = self._class_map.shape
            painter.save()
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, False)
            if preview.width() == width or self._zoom <= 1.2 * preview.width() / width:
                painter.drawImage(QRectF(0, 0, width, height), preview)
            else:
                left = max(0, math.floor(visible.left() / _OVERLAY_TILE) * _OVERLAY_TILE)
                top = max(0, math.floor(visible.top() / _OVERLAY_TILE) * _OVERLAY_TILE)
                for y in range(top, min(height, math.ceil(visible.bottom())), _OVERLAY_TILE):
                    for x in range(left, min(width, math.ceil(visible.right())), _OVERLAY_TILE):
                        painter.drawImage(QPointF(x, y), self._overlay_tile(x, y))
            painter.restore()
        for index, marker in enumerate(self._markers):
            pen = QPen(QColor("#f4f8f5") if index == self._active else QColor("#102025"), 1.5)
            pen.setCosmetic(True)
            painter.setPen(pen)
            painter.setBrush(_color(self._color_keys[index]))
            radius = (5.5 if index == self._active else 4.0) / self._zoom
            painter.drawEllipse(QPointF(marker.x + 0.5, marker.y + 0.5), radius, radius)


class _Worker(QThread):
    ready = Signal(int, object)
    failed = Signal(int, str)

    def __init__(self, revision, pixels, samples, tolerance, roi, min_area):
        super().__init__()
        self.revision = revision
        self.pixels, self.samples = pixels, samples
        self.tolerance, self.roi, self.min_area = tolerance, roi, min_area

    @Slot()
    def run(self):
        try:
            result = recognize_grays(
                self.pixels, self.samples, self.tolerance, roi=self.roi, min_area_px=self.min_area,
            )
        except Exception as error:
            self.failed.emit(self.revision, str(error) or type(error).__name__)
        else:
            self.ready.emit(self.revision, result)


class GraySamplingDialog(SurfaceDialog):
    def __init__(self, photo, roi=None, parent=None, *, apply=None, targets=()):
        super().__init__(parent)
        self.setWindowTitle("灰度取样识别")
        self.resize(1060, 690)
        self.setMinimumSize(790, 620)
        self.photo = photo
        self.roi = roi
        self._apply = apply
        self.targets = tuple(targets)
        # A displayed RGB frame has exactly Pillow's L intensities. Scalar
        # high-bit-depth TIFFs still need their original, unscaled values.
        self.pixels = (gray_pixels(photo.image) if photo.source_mode in {"RGB", "L"}
                       else open_gray(photo.path))
        if self.pixels.shape != (photo.height, photo.width):
            raise ValueError("原图灰度尺寸与工作台的定向图像不一致，请重新加载。")
        if self.pixels.dtype.kind in "iu":
            limits = np.iinfo(self.pixels.dtype)
            self._level_range = float(limits.min), float(limits.max)
        elif self.pixels.dtype.kind == "b":
            self._level_range = 0.0, 1.0
        else:
            finite = self.pixels[np.isfinite(self.pixels)]
            if not finite.size:
                raise ValueError("图像没有有限的灰度值。")
            self._level_range = float(finite.min()), float(finite.max())

        self.samples: list[_Sample] = []
        self.result = None
        self.exported_path = None
        self._thread = None
        self._revision = 0
        self._running_revision = 0
        self._closing = False
        self._timer = QTimer(self, interval=140, singleShot=True)
        self._timer.timeout.connect(self._calculate)
        self._build()

    def _build(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(15, 12, 15, 12)
        layout.setSpacing(9)
        summary = f"{self.photo.path.name}  ·  {self.photo.width} × {self.photo.height} px  ·  {self.pixels.dtype}"
        self.bar = dialog_bar(self, "灰度取样识别", "gray")
        layout.addWidget(self.bar)
        layout.addWidget(_label(summary))

        split = QSplitter()
        layout.addWidget(split, 1)
        viewport = QFrame(objectName="canvasShell")
        view = QVBoxLayout(viewport)
        view.setContentsMargins(6, 6, 6, 6)
        view.setSpacing(5)
        tools = QHBoxLayout()
        view.addLayout(tools)
        owner = self.parent()
        source = getattr(owner, "canvas", None) if getattr(owner, "photo", None) is self.photo else None
        image = None if source is not None else _display_image(self.photo, self.pixels)
        self.canvas = _GrayCanvas(image, self.roi, source)
        self.canvas.sampled.connect(self._sample)
        self.canvas.outside.connect(lambda: self.status.setText("此像素在项目有效区之外。"))
        self.canvas.cursor_changed.connect(self._cursor)
        group = QButtonGroup(self)
        for name, mode in (("取样", "select"), ("平移", "pan")):
            tool = QPushButton(name)
            tool.setCheckable(True)
            tool.setChecked(mode == "select")
            tool.clicked.connect(lambda _, mode=mode: self.canvas.set_mode(mode))
            group.addButton(tool)
            tools.addWidget(tool)
        fit = QPushButton("适合窗口")
        fit.clicked.connect(self.canvas.fit_image)
        tools.addWidget(fit)
        native = QPushButton("100%")
        native.clicked.connect(self.canvas.original_size)
        tools.addWidget(native)
        tools.addStretch(1)
        self.cursor_label = _label("")
        self.cursor_label.setMinimumHeight(17)
        view.addWidget(self.canvas, 1)
        view.addWidget(self.cursor_label)
        split.addWidget(viewport)

        inspector = QFrame(objectName="inspector")
        panel = QVBoxLayout(inspector)
        panel.setContentsMargins(11, 11, 11, 10)
        panel.addWidget(_label("色阶样点", "section"))
        instructions = _label("先选矿物，再点图。可多次取样，表中可改归属。" if self.targets
                              else "在原图点击取样。双击表中的灰度值可修订。")
        instructions.setWordWrap(True)
        panel.addWidget(instructions)
        self.target_picker = QComboBox()
        self.target_picker.addItems(self.targets)
        self.target_picker.addItem("不指定 · 按灰度")
        self.target_picker.setAccessibleName("下一样点的矿物")
        self.target_picker.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        if self.targets:
            next_sample = QFormLayout()
            next_sample.addRow("下一样点", self.target_picker)
            panel.addLayout(next_sample)
        else:
            self.target_picker.setParent(self)
            self.target_picker.hide()
        self.table = QTableWidget(0, 5 if self.targets else 4)
        headers = ["灰度值", "坐标 x,y", "匹配 px", "有效区 %"]
        self.table.setHorizontalHeaderLabels(headers + (["归属矿物"] if self.targets else []))
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setAlternatingRowColors(True)
        self.table.setMinimumWidth(392 if self.targets else 335)
        if self.targets:
            self.table.horizontalHeader().setSectionResizeMode(4, QHeaderView.ResizeMode.Fixed)
            self.table.setColumnWidth(4, 117)
            self.table.verticalHeader().setDefaultSectionSize(37)
        self.table.itemChanged.connect(self._edit_sample)
        self.table.itemSelectionChanged.connect(self._update_preview)
        panel.addWidget(self.table, 1)
        actions = QHBoxLayout()
        self.delete_button = QPushButton("删除所选")
        self.delete_button.clicked.connect(self._delete)
        self.clear_button = QPushButton("清空样点")
        self.clear_button.clicked.connect(self._clear)
        actions.addWidget(self.delete_button)
        actions.addWidget(self.clear_button)
        panel.addLayout(actions)

        options = QFormLayout()
        self.tolerance = QDoubleSpinBox()
        self.tolerance.setDecimals(4 if self.pixels.dtype.kind == "f" else 0)
        spread = self._level_range[1] - self._level_range[0]
        self.tolerance.setRange(0, spread)
        self.tolerance.setValue(min(spread, 5.0 if self.pixels.dtype.kind != "f" else spread / 30))
        self.tolerance.setSingleStep(1.0 if self.pixels.dtype.kind != "f" else max(0.0001, spread / 100))
        self.tolerance.valueChanged.connect(self._queue)
        self.minimum = QSpinBox()
        self.minimum.setRange(1, min(self.photo.width * self.photo.height, 2_147_483_647))
        self.minimum.setValue(20 if self.pixels.size >= 100_000 else 1)
        self.minimum.valueChanged.connect(self._queue)
        self.scope = QComboBox()
        self.scope.addItem("全部色阶并集", "all")
        self.scope.addItem("所选色阶", "selected")
        self.scope.currentIndexChanged.connect(self._update_preview)
        options.addRow("± 灰度容差", self.tolerance)
        options.addRow("最小连通区 (px)", self.minimum)
        options.addRow("应用范围", self.scope)
        panel.addLayout(options)
        area = _label("识别范围：项目有效区" if self.roi is not None else "识别范围：整张图像")
        panel.addWidget(area)
        note = _label(
            "RGB 图像按 8 位亮度转换，单通道保留原值。矿物归属需岩相复核。"
            if self.pixels.dtype == np.uint8 else "预览做显示拉伸，取样和掩膜用原灰度值。矿物归属需岩相复核。"
        )
        note.setWordWrap(True)
        panel.addWidget(note)
        guide = _label("同一矿物的不同色阶将合并后连通，分矿物过滤面积。相同灰度无法区分两种矿物。"
                       if self.targets else "生成颗粒时逐类过滤最小面积。二值导出按所有已匹配像素连通。")
        guide.setWordWrap(True)
        panel.addWidget(guide)
        split.addWidget(inspector)
        split.setStretchFactor(0, 2)
        split.setStretchFactor(1, 1)
        split.setSizes([680, 365])

        footer = QHBoxLayout()
        self.status = _label("点击原图添加样点。")
        self.status.setWordWrap(True)
        footer.addWidget(self.status, 1)
        close = QPushButton("关闭")
        close.clicked.connect(self.reject)
        footer.addWidget(close)
        self.export = QPushButton("导出二值 PNG…")
        self.export.setToolTip("此处只导出二值位图。需要可编辑 SVG 时，请先点「生成可复核颗粒」，再在主窗口点「保存结果」。")
        self.export.clicked.connect(self._export)
        footer.addWidget(self.export)
        self.apply_grains = QPushButton("生成可复核颗粒", objectName="primary")
        self.apply_grains.setToolTip("按每个灰度类别分别连通，分别应用最小面积。将所选范围带回当前工程。")
        self.apply_grains.clicked.connect(self._use_samples)
        footer.addWidget(self.apply_grains)
        layout.addLayout(footer)
        self._update_preview()

    def _use_samples(self):
        if self.result is not None and self._thread is None and (self._apply is None or self._apply(self)):
            self.accept()

    def restore_samples(self, settings):
        if settings.get("source") != "samples":
            return
        try:
            levels, points = settings["levels"], settings["points"]
            if not 0 < len(levels) == len(points) <= _MAX_SAMPLES:
                return
            samples = [_Sample(float(v), int(x), int(y)) for v, (x, y) in zip(levels, points)]
            names = settings.get("sample_targets", [])
            if isinstance(names, list) and len(names) == len(samples):
                samples = [_Sample(s.level, s.x, s.y, name if name in self.targets else "")
                           for s, name in zip(samples, names)]
            if any(not math.isfinite(s.level) or not 0 <= s.x < self.photo.width
                   or not 0 <= s.y < self.photo.height for s in samples):
                return
            self.tolerance.setValue(float(settings["tolerance"]))
            self.minimum.setValue(int(settings["min_area_px"]))
            selected = settings.get("selected")
            if selected is not None and (type(selected) is not int or not 0 <= selected < len(samples)):
                return
        except (KeyError, ValueError, TypeError, OverflowError):
            return
        self.samples = samples
        self.scope.setCurrentIndex(int(selected is not None))
        self._queue(selection=selected or 0)

    def _cursor(self, point):
        if point is None:
            self.cursor_label.clear()
            return
        x, y = map(math.floor, point)
        if 0 <= x < self.photo.width and 0 <= y < self.photo.height:
            try:
                value = read_gray(self.pixels, x, y)
            except ValueError:
                self.cursor_label.setText(f"x {x:,}   y {y:,}   灰度无效")
            else:
                self.cursor_label.setText(f"x {x:,}   y {y:,}   灰度 {_level_text(value)}")

    def _sample(self, x, y):
        try:
            level = read_gray(self.pixels, x, y)
        except ValueError as error:
            self.status.setText(str(error))
            return
        for index, sample in enumerate(self.samples):
            if level == sample.level:
                self.table.selectRow(index)
                self.status.setText(f"灰度 {_level_text(level)} 已有样点。")
                return
        if len(self.samples) >= _MAX_SAMPLES:
            self.status.setText(f"最多保留 {_MAX_SAMPLES} 个不同灰度值。")
            return
        index = self.target_picker.currentIndex()
        name = self.targets[index] if 0 <= index < len(self.targets) else ""
        self.samples.append(_Sample(level, x, y, name))
        self._queue(selection=len(self.samples) - 1)

    def _refresh_table(self, selection=None):
        row = self.table.currentRow() if selection is None else selection
        with QSignalBlocker(self.table):
            self.table.setRowCount(len(self.samples))
            for index, sample in enumerate(self.samples):
                level = QTableWidgetItem(_level_text(sample.level))
                swatch = QPixmap(12, 12)
                swatch.fill(_color(_sample_colors(self.samples)[index]))
                level.setIcon(QIcon(swatch))
                self.table.setItem(index, 0, level)
                count = self.result.class_counts[index] if self.result else None
                counts = (
                    f"{sample.x}, {sample.y}",
                    f"{count:,}" if count is not None else "—",
                    f"{count * 100 / self.result.roi_pixels:.2f}%"
                    if count is not None and self.result.roi_pixels else "—",
                )
                for column, value in enumerate(counts, start=1):
                    item = QTableWidgetItem(value)
                    item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
                    self.table.setItem(index, column, item)
                if self.targets:
                    choice = QComboBox()
                    choice.addItems((*self.targets, "按灰度"))
                    choice.setCurrentIndex(self.targets.index(sample.mineral)
                                           if sample.mineral in self.targets else len(self.targets))
                    choice.currentIndexChanged.connect(lambda pos, i=index: self._set_target(i, pos))
                    self.table.setCellWidget(index, 4, choice)
            if 0 <= row < len(self.samples):
                self.table.selectRow(row)
        self._update_preview()

    def _set_target(self, row, index):
        sample = self.samples[row]
        name = self.targets[index] if 0 <= index < len(self.targets) else ""
        self.samples[row] = _Sample(sample.level, sample.x, sample.y, name)
        with QSignalBlocker(self.table):
            for i, key in enumerate(_sample_colors(self.samples)):
                swatch = QPixmap(12, 12)
                swatch.fill(_color(key))
                self.table.item(i, 0).setIcon(QIcon(swatch))
        self._update_preview()

    def _edit_sample(self, item):
        if item.column() != 0:
            return
        index = item.row()
        previous = self.samples[index]
        try:
            new_level = float(item.text())
            if not math.isfinite(new_level) or not self._level_range[0] <= new_level <= self._level_range[1]:
                raise ValueError
            if self.pixels.dtype.kind in "bui" and not new_level.is_integer():
                raise ValueError
            if any(entry.level == new_level for other, entry in enumerate(self.samples) if other != index):
                raise ValueError
        except ValueError:
            with QSignalBlocker(self.table):
                item.setText(_level_text(previous.level))
            self.status.setText("请输入原图量程内的有效灰度值，并避免重复样点。")
            return
        self.samples[index] = _Sample(new_level, previous.x, previous.y, previous.mineral)
        self._queue()

    def _delete(self):
        row = self.table.currentRow()
        if 0 <= row < len(self.samples):
            del self.samples[row]
            self._queue(selection=min(row, len(self.samples) - 1))

    def _clear(self):
        self.samples.clear()
        self._queue(selection=-1)

    def _queue(self, *_, selection=None):
        self._revision += 1
        self.result = None
        self._refresh_table(selection)
        self._timer.stop()
        if self.samples:
            self.status.setText("正在更新灰度匹配…")
            self._timer.start()
        else:
            self.status.setText("点击原图添加样点。")

    def _calculate(self):
        if self._thread is not None or not self.samples or self._closing:
            return
        self._running_revision = self._revision
        self._thread = _Worker(
            self._revision, self.pixels, tuple(sample.level for sample in self.samples),
            self.tolerance.value(), self.roi, self.minimum.value(),
        )
        self._thread.ready.connect(self._ready)
        self._thread.failed.connect(self._failed)
        self._thread.finished.connect(self._idle, Qt.ConnectionType.QueuedConnection)
        self._thread.start()

    @Slot(int, object)
    def _ready(self, revision, result):
        if revision == self._revision and not self._closing:
            self.result = result
            self._refresh_table()

    @Slot(int, str)
    def _failed(self, revision, error):
        if revision == self._revision and not self._closing:
            self.status.setText(f"灰度识别未完成。{error}")

    @Slot()
    def _idle(self):
        self._thread.wait()
        self._thread.deleteLater()
        self._thread = None
        self._update_preview()
        if self._closing:
            super().reject()
        elif self.samples and self._running_revision != self._revision:
            self._timer.start()

    def _update_preview(self, *_):
        self.apply_grains.setEnabled(False)
        row = self.table.currentRow()
        has_selection = 0 <= row < len(self.samples)
        self.delete_button.setEnabled(has_selection)
        self.clear_button.setEnabled(bool(self.samples))
        selected = self.scope.currentData() == "selected"
        self.canvas.set_markers(self.samples, row if has_selection else None)
        if self.result is None or (selected and not has_selection):
            self.canvas.set_overlay(None, 0)
            self.export.setEnabled(False)
            return
        if not self.result.roi_pixels:
            self.canvas.set_overlay(None, 0)
            self.status.setText("当前有效区不含原图像素。")
            self.export.setEnabled(False)
            return
        self.canvas.set_overlay(self.result.class_map, len(self.samples), row if selected else None)
        count = self.result.class_counts[row] if selected else sum(self.result.class_counts)
        percent = count * 100 / self.result.roi_pixels
        self.status.setText(f"匹配 {count:,} px / {self.result.roi_pixels:,} px   ·   {percent:.2f}%")
        self.export.setEnabled(count > 0)
        self.apply_grains.setEnabled(count > 0 and self._thread is None and not self._closing)

    def _export(self):
        if self.result is None or not self.export.isEnabled():
            return
        selected = self.scope.currentData() == "selected"
        row = self.table.currentRow()
        ending = f"灰度-{_level_text(self.samples[row].level)}" if selected else "灰度-并集"
        destination, _ = QFileDialog.getSaveFileName(
            self, "导出全分辨率二值掩膜", str(self.photo.path.with_stem(f"{self.photo.path.stem}-{ending}").with_suffix(".png")),
            "二值 PNG (*.png)",
        )
        if not destination:
            return
        path = Path(destination)
        if path.suffix.casefold() != ".png":
            path = path.with_suffix(".png")
            if path.exists() and QMessageBox.question(
                self, "确认覆盖", f"{path.name} 已存在，是否替换？",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No,
            ) != QMessageBox.StandardButton.Yes:
                return
        mask = self.result.class_map == row + 1 if selected else self.result.mask
        try:
            Image.fromarray(mask).save(path, format="PNG")
        except OSError as error:
            QMessageBox.warning(self, "无法导出掩膜", str(error))
            return
        self.exported_path = path
        self.status.setText(f"已导出 {path.name}")

    def reject(self):
        self._timer.stop()
        if self._thread is None:
            super().reject()
        else:
            self._closing = True
            self.status.setText("灰度处理即将结束…")

    def closeEvent(self, event):
        self._timer.stop()
        if self._thread is not None:
            event.ignore()
            self.reject()
        else:
            super().closeEvent(event)
