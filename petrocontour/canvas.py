"""Image-coordinate annotation canvas for the Windows desktop application."""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass, replace
import math

from typing import TYPE_CHECKING
from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QImage,
    QPainter,
    QPainterPath,
    QPen,
    QPolygonF,
    QTransform,
)
from PySide6.QtWidgets import QMenu, QSizePolicy, QWidget

from .progress import report
from .spatial import SpatialIndex
from .theme import tone
from .outline_export import INK

if TYPE_CHECKING:
    from PIL import Image

Point = tuple[float, float]
Ring = tuple[Point, ...]

_BACKGROUND = QColor("#121B23")
_BLUE = QColor("#74bfff")
_AMBER = QColor("#F2B96B")
_CALIBRATION = QColor("#B9A6F7")
_WHITE = QColor("#F3F5F7")
_TILE_SIZE = 512
_TILE_LIMIT = 32
_PREVIEW_EDGE = 2048


@dataclass(frozen=True)
class ViewPosition:
    center: Point
    zoom: float


def _xy(point: QPointF) -> Point:
    return point.x(), point.y()


def _ring(points) -> Ring:
    if isinstance(points, tuple) and all(isinstance(p, tuple) for p in points):
        return points
    return tuple((float(x), float(y)) for x, y in points)


def _path(exterior: Ring, holes: tuple[Ring, ...] = ()) -> QPainterPath:
    path = QPainterPath()
    path.setFillRule(Qt.FillRule.OddEvenFill)
    path.reserve(len(exterior) + 1 + sum(len(h) + 1 for h in holes))
    for ring in (exterior, *holes):
        if ring:
            vertices = iter(ring)
            path.moveTo(*next(vertices))
            for point in vertices:
                path.lineTo(*point)
            path.closeSubpath()
    return path


def _rgba(color: QColor, alpha: int) -> QColor:
    color = QColor(color)
    color.setAlpha(alpha)
    return color


def prepare_preview(image: Image.Image) -> QImage:
    """Produce an independent Qt raster on a worker, never a GUI pixmap."""
    longest = max(image.size)
    if longest > _PREVIEW_EDGE:
        from PIL import Image

        target = tuple(max(1, round(size * _PREVIEW_EDGE / longest)) for size in image.size)
        image = image.resize(target, Image.Resampling.LANCZOS, reducing_gap=2.0)
    return _pil_to_qimage(image)


def _pil_to_qimage(image: Image.Image) -> QImage:
    if image.mode == "L":
        fmt, channels = QImage.Format.Format_Grayscale8, 1
    elif image.mode == "RGBA":
        fmt, channels = QImage.Format.Format_RGBA8888, 4
    else:
        if image.mode != "RGB":
            image = image.convert("RGB")
        fmt, channels = QImage.Format.Format_RGB888, 3
    stride = image.width * channels
    if stride * image.height <= 1_048_576:
        return QImage(image.tobytes(), image.width, image.height, stride, fmt).copy()
    # Populate Qt-owned storage in strips to avoid a second full-size byte
    # string during import. Qt pads odd-width rows to a 4-byte boundary.
    result = QImage(image.width, image.height, fmt)
    if result.isNull():
        raise ValueError("无法分配图像预览内存。")
    padded = result.bytesPerLine()
    buffer = result.bits()
    for top in range(0, image.height, 128):
        bottom = min(image.height, top + 128)
        data = image.crop((0, top, image.width, bottom)).tobytes()
        if stride == padded:
            buffer[top * padded:bottom * padded] = data
        else:
            for index in range(bottom - top):
                offset = (top + index) * padded
                buffer[offset:offset + stride] = data[index*stride:(index+1)*stride]
    return result


@dataclass(frozen=True, slots=True)
class _Grain:
    identifier: object
    exterior: Ring
    holes: tuple[Ring, ...]
    bounds: QRectF
    _stored: QPainterPath | None
    confirmed: bool = True

    @classmethod
    def make(cls, identifier, exterior, holes, confirmed, *, dense=False):
        if dense and not holes:
            # Don't instantiate a second vector object per outline just for its bounds.
            xs, ys = zip(*exterior)
            x, y = min(xs), min(ys)
            bounds = QRectF(x, y, max(xs)-x, max(ys)-y)
            return cls(identifier, exterior, holes, bounds, None, confirmed)
        path = _path(exterior, holes)
        return cls(identifier, exterior, holes, path.boundingRect(), None if dense else path, confirmed)

    @property
    def path(self):
        return self._stored if self._stored is not None else _path(self.exterior, self.holes)

    @property
    def rings(self):
        return (self.exterior, *self.holes)


@dataclass(frozen=True)
class PreparedPaths:
    paths: dict
    overview: QImage | None
    index: SpatialIndex
    colors: dict
    mask: QImage | None

    def with_statuses(self, before, after, size):
        """Copy only changed stroke metadata for batch approvals and their undo."""
        if len(before) != len(after) or len(before) != len(self.paths):
            return prepare_paths(after, size)
        paths = self.paths.copy()
        for a, b in zip(before, after):
            if a is b:
                continue
            if a.id != b.id or a.polygon is not b.polygon or a.category != b.category:
                return prepare_paths(after, size)
            if a.confirmed != b.confirmed:
                paths[b.id] = replace(paths[b.id], confirmed=b.confirmed)
        return replace(self, paths=paths)


def _draw_preview(painter, grains, colors, layer, secondary=None):
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(Qt.PenStyle.NoPen)
    last = None
    if layer == "contours":
        pen = QPen(QColor(INK))
        pen.setCosmetic(True)
        painter.setPen(pen)
    for i, grain in enumerate(grains):
        if i % 1024 == 0:
            report("生成分割预览", i, len(colors))
        if layer != "contours":
            color = colors.get(grain.identifier, _BLUE)
            if color != last:
                painter.setBrush(color if layer == "mask" else _rgba(color, 180))
                if secondary is not None:
                    secondary.setBrush(color)
                last = color
        shape = grain.path
        painter.drawPath(shape)
        if secondary is not None:
            secondary.drawPath(shape)


def _preview_buffer(size):
    width, height = size
    scale = min(0.65, _PREVIEW_EDGE / max(size))
    image = QImage(max(1, round(width * scale)), max(1, round(height * scale)),
                   QImage.Format.Format_ARGB32_Premultiplied)
    if image.isNull():
        return None
    image.fill(Qt.GlobalColor.transparent)
    return image


def _overview(paths, size, colors, layer="overlay", *, mask=None):
    """A bounded overview. Hit tests always use the exact full-resolution vectors."""
    width, height = size
    image = _preview_buffer(size)
    if image is None:
        return None
    painter = QPainter(image)
    secondary = QPainter(mask) if mask is not None else None
    try:
        painter.scale(image.width() / width, image.height() / height)
        if secondary is not None:
            secondary.scale(image.width() / width, image.height() / height)
            secondary.setRenderHint(QPainter.RenderHint.Antialiasing)
            secondary.setPen(Qt.PenStyle.NoPen)
        _draw_preview(painter, paths.values(), colors, layer, secondary)
    finally:
        painter.end()
        if secondary is not None:
            secondary.end()
    return image


def prepare_paths(grains, size):
    """Build independent scene data before handing the project to Qt."""
    paths = {}
    dense = len(grains) > 4096
    for i, g in enumerate(grains):
        if i % 1024 == 0:
            report("准备复核图层", i, len(grains))
        paths[g.id] = _Grain.make(g.id, g.polygon.points, g.polygon.rings[1:], g.confirmed, dense=dense)
    from .project_output import colors_for

    overview = mask = None
    palette = {k: QColor(v) for k, v in colors_for(grains).items()}
    colors = {g.id: palette[g.category] for g in grains}
    if len(paths) > 500:
        mask = _preview_buffer(size)
        overview = _overview(paths, size, colors, mask=mask)
    return PreparedPaths(paths, overview, SpatialIndex(paths), colors, mask)


class AnnotationCanvas(QWidget):
    """Display an oriented image and edit annotations in its pixel coordinates.

    Coordinates are continuous, with the top-left pixel occupying [0, 1] ×
    [0, 1]. The owner commits successful edits and redraws with set_annotations.
    """

    polygon_drawn = Signal(str, object)
    calibration_drawn = Signal(object)
    polygon_edited = Signal(object, object)
    ring_edited = Signal(object, int, object)
    selection_toggled = Signal(object)
    copy_requested = Signal()
    paste_requested = Signal()
    edit_hint = Signal(str)
    selection_changed = Signal(object)
    deletion_requested = Signal(object)
    zoom_changed = Signal(float)
    cursor_changed = Signal(object)
    image_open_requested = Signal()
    image_file_dropped = Signal(str)
    tables_dropped = Signal(list)
    drawing_cancelled = Signal()

    area_requested = Signal(int)
    mode_changed = Signal(str)
    _POLYGON_MODES = {"roi", "grain", "review_hole", "redraw", "area_polygon"}
    _MODES = {"select", "pan", "calibrate", "review_cut", "area_box", *_POLYGON_MODES}
    _HINTS = {
        "pan": "拖动平移 · 滚轮缩放",
        "grain": "点击添加顶点 · 双击 / Enter 闭合 · Esc 取消",
        "roi": "沿有效分析区域描边 · 双击 / Enter 闭合",
        "area_box": "拖出复核区 · Esc 取消",
        "area_polygon": "沿复核区点选 · 双击 / Enter 闭合 · Esc 取消",
        "calibrate": "依次点击标尺两端",
        "review_cut": "依次点击分割线两端",
        "review_hole": "沿孔洞描边 · 双击 / Enter 闭合",
        "redraw": "圈定新边界 · Enter 替换 · Esc 保留原轮廓",
    }

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("annotationCanvas")
        self.setAccessibleName("岩相图像与颗粒标注画布")
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setMinimumSize(280, 260)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMouseTracking(True)
        self.setAcceptDrops(True)

        self._image: QImage | Image.Image | None = None
        self._preview: QImage | None = None
        self._tiles: OrderedDict[tuple[int, int], QImage] = OrderedDict()
        self._motion = QTimer(self, interval=110, singleShot=True)
        self._motion.timeout.connect(self.update)
        self._image_rect = QRectF()
        self._zoom = 1.0
        self._offset = QPointF()
        self._fit_on_resize = True
        self._mode = "select"
        self._draft: list[Point] = []
        self._hover: Point | None = None
        self._hover_vertex: int | None = None
        self._roi = QPainterPath()
        self._calibration: tuple[Point, Point] | None = None
        self._grains: dict[object, _Grain] = {}
        self._vectors = OrderedDict()
        self._index = SpatialIndex({})
        self._scope_index = None
        self._overview_layer = "overlay"
        self._previews = {}
        self._scope = None
        self._area_return = None
        self._areas = ()
        self._area_labels = []
        self._area_drag = None
        self._locator = None
        self._locator_box = QRectF()
        self.show_locator = True
        self.show_review_marks = True
        self._overview = None
        self._selected: object = None
        self._highlighted = set()
        self._selection_preview = None
        self._show_labels = True
        self._layer = "overlay"
        self._colors = {}
        self._show_unselected = True
        self._show_fills = True
        self._show_roi = True
        self._show_calibration = True
        self._edit: tuple[object, int, list[Point], int] | None = None
        self._pan_start: QPointF | None = None
        self._pan_offset = QPointF()
        self._space_down = False
        self._open_button = QRectF()
        self._open_button_pressed = False

    def set_image(self, image: QImage | Image.Image | None, *, preview=None) -> None:
        """Set an already oriented image, or clear the canvas with None."""
        self.cancel_drawing()
        self._area_return = None
        self.set_review_areas((), None, None)
        self._locator = None
        self.set_annotations(None, ())
        self._image = image
        self._selection_preview = None
        self._preview = None
        self._tiles = OrderedDict()
        self._image_rect = QRectF()
        if isinstance(image, QImage) and image.isNull():
            self._image = None
        elif isinstance(image, QImage):
            self._image_rect = QRectF(0, 0, image.width(), image.height())
            if max(image.width(), image.height()) > _PREVIEW_EDGE:
                self._preview = image.scaled(
                    _PREVIEW_EDGE,
                    _PREVIEW_EDGE,
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
        elif image is not None:
            self._image_rect = QRectF(0, 0, image.width, image.height)
            if preview is None:
                preview = prepare_preview(image)
            if max(image.size) > _PREVIEW_EDGE:
                self._preview = preview
            else:
                self._image = preview

        self._hover = None
        self._selected = None
        self._pan_start = None
        self._refresh_cursor()
        self.fit_image()

    def clear_image(self) -> None:
        self.set_image(None)

    def share_image(self, source):
        """Reuse the source frame in a modal preview with its own view position."""
        self._image = source._image
        self._preview = source._preview
        self._image_rect = source._image_rect
        self._tiles = source._tiles
        self.setAcceptDrops(False)
        self.fit_image()

    def show_subset(self, source, identifiers):
        """Share immutable paths and image data for a modal calculation preview."""
        self.share_image(source)
        self._selection_preview = None
        self._overview = None
        self._roi = source._roi
        self._grains = {key: source._grains[key] for key in identifiers if key in source._grains}
        same = len(self._grains) == len(source._grains) and tuple(self._grains) == tuple(source._grains)
        self._index = source._index if same else SpatialIndex(self._grains)
        self._previews = dict(source._previews) if same else {}
        self._vectors.clear()
        self._colors = source._colors
        self._show_labels = False

    def set_annotations(self, roi, grains, calibration_line=None, *, roi_holes=(), prepared=None) -> None:
        """Refresh polygon overlays from owner-supplied coordinate sequences."""
        self._selection_preview = None
        self._roi = _path(_ring(roi), tuple(_ring(hole) for hole in roi_holes)) if roi is not None else QPainterPath()
        self._overview_layer = "overlay"
        self._vectors.clear()
        previous = self._grains
        self._grains = prepared.paths if prepared is not None else {}
        self._overview = prepared.overview if prepared is not None else None
        self._previews = {}
        if prepared is not None:
            self._colors = prepared.colors
            if prepared.overview is not None:
                self._previews["overlay"] = prepared.overview
            if prepared.mask is not None:
                self._previews["mask"] = prepared.mask
        for identifier, exterior, *extra in (() if prepared is not None else grains):
            cached = previous.get(identifier)
            confirmed = extra[1] if len(extra) > 1 else True
            if (cached and cached.exterior is exterior and cached.holes == (extra[0] if extra else ())
                    and cached.confirmed == confirmed):
                self._grains[identifier] = cached
                continue
            exterior = _ring(exterior)
            holes = tuple(_ring(hole) for hole in extra[0]) if extra and extra[0] else ()
            if cached and cached.exterior == exterior and cached.holes == holes:
                self._grains[identifier] = replace(cached, confirmed=confirmed)
            else:
                self._grains[identifier] = _Grain.make(identifier, exterior, holes, confirmed,
                                                       dense=len(self._grains) >= 4096)
        self._index = prepared.index if prepared is not None else SpatialIndex(self._grains)
        self._calibration = (
            _ring(calibration_line) if calibration_line is not None else None
        )
        if self._selected not in self._grains:
            self._selected = None
        self._hover_vertex = None
        self._edit = None
        self.update()

    def prepared_scene(self):
        """Read-only snapshot while a modal worker is preparing a revision."""
        return PreparedPaths(self._grains, self._previews.get("overlay"), self._index,
                             self._colors, self._previews.get("mask"))

    def grain_centers(self):
        # Use the whole outline, including disconnected parts, before any ROI clipping.
        return {key: _xy(g.bounds.center()) for key, g in self._grains.items()}

    def confirm_grain(self, identifier):
        """Only the stroke and the review marker change. The low-resolution fill stays valid."""
        self._grains[identifier] = replace(self._grains[identifier], confirmed=True)
        if self._scope is not None and identifier in self._scope:
            self._scope[identifier] = self._grains[identifier]
        self.update()

    def set_review_areas(self, areas, active, identifiers):
        self._selection_preview = None
        self._areas = [(key, _path(points), done, total) for key, points, done, total in areas]
        self._active_area = active
        self._area_labels.clear()
        if self._scope is not None or identifiers is not None:
            self._overview = None
        self._scope = None if identifiers is None else {
            key: self._grains[key] for key in identifiers if key in self._grains}
        self._scope_index = None if self._scope is None else SpatialIndex(self._scope)
        self.update()

    def _visible_grains(self):
        return self._grains if self._scope is None or self._mode in ("area_box", "area_polygon") else self._scope

    def _visible_index(self):
        return self._index if self._visible_grains() is self._grains else self._scope_index

    def _nearby(self, rect, *, minimum=0., reverse=False):
        grains = self._visible_grains()
        if len(grains) < 256:
            return reversed(grains.values()) if reverse else grains.values()
        keys = self._visible_index().query(rect, minimum=minimum, include=self._selected)
        return (grains[k] for k in (reversed(keys) if reverse else keys))

    def _vector(self, grain):
        if grain._stored is not None:
            return grain._stored
        cached = self._vectors.get(grain.identifier)
        if cached is not None and cached[0] is grain:
            return cached[1]
        shape = grain.path
        self._vectors[grain.identifier] = grain, shape
        if len(self._vectors) > 2048:
            self._vectors.popitem(last=False)
        return shape

    def _patch_preview(self, bounds):
        self._selection_preview = None
        for layer, image in self._previews.items():
            self._patch_layer(image, layer, bounds, full=True)
        if self._overview is not None and self._previews.get(self._overview_layer) is not self._overview:
            self._patch_layer(self._overview, self._overview_layer, bounds, full=False)

    def _patch_layer(self, image, layer, bounds, *, full):
        sx = image.width() / self._image_rect.width()
        sy = image.height() / self._image_rect.height()
        device = QTransform.fromScale(sx, sy).mapRect(bounds)
        clip = device.adjusted(-2, -2, 2, 2).toAlignedRect().intersected(image.rect())
        if clip.isEmpty():
            return
        visit = QTransform.fromScale(1/sx, 1/sy).mapRect(QRectF(clip.adjusted(-2, -2, 2, 2)))
        painter = QPainter(image)
        try:
            painter.setClipRect(clip)
            painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Clear)
            painter.fillRect(clip, Qt.GlobalColor.transparent)
            painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
            painter.scale(sx, sy)
            grains = (self._grains[k] for k in self._index.query(visit)) if full else self._nearby(visit)
            nearby = (g for g in grains if g.bounds.intersects(visit))
            _draw_preview(painter, nearby, self._colors, layer)
        finally:
            painter.end()

    def revise_grain(self, grain):
        """Update just one vector, its grid memberships and any affected preview pixels."""
        key = grain.id
        old = self._grains[key]
        p = grain.polygon
        changed = old.exterior != p.points or old.holes != p.rings[1:]
        current = (_Grain.make(key, p.points, p.rings[1:], grain.confirmed)
                   if changed else replace(old, confirmed=grain.confirmed))
        self._grains[key] = current
        self._index.replace(key, old.bounds, current.bounds)
        self._vectors.pop(key, None)
        if self._scope is not None and key in self._scope:
            self._scope[key] = current
            self._scope_index.replace(key, old.bounds, current.bounds)
        if changed:
            self._patch_preview(old.bounds)
            if old.bounds != current.bounds:
                self._patch_preview(current.bounds)
        self._edit = self._hover_vertex = None
        self.update()

    def revise_collection(self, old, new, rank, colors):
        """Replace a small set of objects while keeping all unaffected paths and cells."""
        dirty = []
        for key in old:
            grain = self._grains.pop(key)
            self._index.drop(key, grain.bounds)
            self._vectors.pop(key, None)
            if key not in new or old[key].polygon is not new[key].polygon or colors[key] != self._colors[key]:
                dirty.append(grain.bounds)
        for key, grain in new.items():
            p = grain.polygon
            self._grains[key] = view = _Grain.make(key, p.points, p.rings[1:], grain.confirmed)
            if key not in old or old[key].polygon is not p:
                dirty.append(view.bounds)
        self._index.reindex(rank, ((key, self._grains[key].bounds) for key in new))
        if tuple(self._grains) != tuple(rank):
            self._grains = {key: self._grains[key] for key in rank}
        self._colors = colors
        # The active review area is reconstructed by the owner. Preserve the
        # full-frame previews for the next time we return from a local queue.
        self._overview = None
        self._scope = self._scope_index = None
        for bounds in dirty:
            self._patch_preview(bounds)
        self._edit = self._hover_vertex = None
        self.update()

    def begin_area(self, mode, *, redraw=False):
        self.cancel_drawing()
        self.set_mode(mode)
        if self._scope is not None and not redraw and self._area_return is None:
            self._area_return = self.view_position()
            self.fit_image()
        self.setFocus()

    def set_mode(self, mode: str) -> None:
        if mode not in self._MODES:
            raise ValueError(f"Unknown canvas mode: {mode}")
        if self._mode != mode:
            self.cancel_drawing()
            if self._mode in ("area_box", "area_polygon") or mode in ("area_box", "area_polygon"):
                if self._scope is not None:
                    self._overview = None
                    self._selection_preview = None
                if self._area_return:
                    self.center_on(self._area_return.center, self._area_return.zoom)
                    self._area_return = None
            self._mode = mode
            self.mode_changed.emit(mode)
        self._refresh_cursor()
        self.update()

    def set_selected(self, identifier, others=()) -> None:
        self._selected = identifier
        highlighted = set(others)
        highlighted.discard(identifier)
        self._highlighted = highlighted
        self._selection_preview = None
        self._hover_vertex = None
        self._edit = None
        self.update()

    def set_show_labels(self, enabled: bool) -> None:
        self._show_labels = enabled
        self.update()

    def set_layer(self, mode):
        self._selection_preview = None
        self._layer = mode
        self._refresh_cursor()
        self.update()

    def set_colors(self, colors):
        self._selection_preview = None
        self._overview = None
        self._previews = {}
        palette = {color: QColor(color) for color in set(c for c in colors.values() if isinstance(c, str))}
        self._colors = {key: palette[c] if isinstance(c, str) else QColor(c) for key, c in colors.items()}
        self.update()

    def set_unselected_visible(self, enabled: bool) -> None:
        self._show_unselected = enabled
        self.update()

    def set_annotation_fills(self, enabled: bool) -> None:
        self._show_fills = enabled
        self.update()

    def set_roi_visible(self, enabled: bool) -> None:
        self._show_roi = enabled
        self.update()

    def set_calibration_visible(self, enabled: bool) -> None:
        self._show_calibration = enabled
        self.update()

    def cancel_drawing(self) -> None:
        self._draft.clear()
        self._area_drag = None
        self._edit = None
        self.update()

    def fit_image(self) -> None:
        self._motion.stop()
        self._fit_on_resize = True
        if self._image is not None:
            self._zoom = self._fit_zoom()
            self._offset = self._viewport_center() - self._image_rect.center() * self._zoom
        else:
            self._zoom = 1.0
            self._offset = QPointF()
        self.zoom_changed.emit(self._zoom)
        self.update()

    def original_size(self) -> None:
        self._set_zoom(1.0, self._viewport_center())

    def zoom_in(self) -> None:
        self._set_zoom(self._zoom * 1.25, self._viewport_center())

    def zoom_out(self) -> None:
        self._set_zoom(self._zoom / 1.25, self._viewport_center())

    def view_position(self) -> ViewPosition | None:
        if self._image is None:
            return None
        return ViewPosition(_xy(self._to_scene(self._viewport_center())), self._zoom)

    def center_on(self, point: Point, zoom: float | None = None) -> bool:
        """Place an oriented original-image coordinate at the viewport center."""
        if self._image is None:
            return False
        zoom = self._zoom if zoom is None else zoom
        if not all(math.isfinite(value) for value in (*point, zoom)) or zoom <= 0:
            raise ValueError("视野坐标需为有限值，缩放倍率须大于零。")
        self._zoom = self._bounded_zoom(zoom)
        self._offset = self._viewport_center() - QPointF(*point) * self._zoom
        if len(self._grains) > 500 and self._zoom < 1.5:
            self._motion.start()
        self._fit_on_resize = False
        self.zoom_changed.emit(self._zoom)
        self.update()
        return True

    def focus_polygon(self, points: Ring, *, original_scale: bool = False, padding: int = 64) -> bool:
        """Center a particle and fit its pixel bounds with surrounding image context."""
        if self._image is None or not points:
            return False
        x, y = zip(*points)
        left, right, top, bottom = min(x), max(x), min(y), max(y)
        center = (left + right) / 2, (top + bottom) / 2
        zoom = 1.0 if original_scale else min(
            max(1, self.width() - 2 * padding) / max(1, right - left),
            max(1, self.height() - 2 * padding) / max(1, bottom - top),
        )
        return self.center_on(center, zoom)

    def fit_grains(self, identifiers) -> bool:
        """Fit visible parts of the selected contours with room for their neighbours."""
        bounds = QRectF()
        if self._image is None:
            return False
        if hasattr(identifiers, "__len__") and len(identifiers) >= 1024:
            # Avoid creating two temporary Qt rectangles for every selected row.
            import numpy as np
            coords = [g.bounds.getCoords() for key in identifiers if (g := self._grains.get(key))]
            if not coords:
                return False
            box = np.asarray(coords, dtype=float)
            np.maximum(box[:, :2], 0., out=box[:, :2])
            np.minimum(box[:, 2:], (self._image_rect.width(), self._image_rect.height()), out=box[:, 2:])
            box = box[(box[:, 2] > box[:, 0]) & (box[:, 3] > box[:, 1])]
            if not box.size:
                return False
            bounds.setCoords(*box[:, :2].min(axis=0), *box[:, 2:].max(axis=0))
        else:
            for key in identifiers:
                grain = self._grains.get(key)
                if grain is None:
                    continue
                visible = grain.bounds.intersected(self._image_rect)
                if not visible.isEmpty():
                    bounds = bounds.united(visible)
        if bounds.isEmpty():
            return False
        zoom = 0.65 * min(self.width() / bounds.width(), self.height() / bounds.height())
        zoom = self._bounded_zoom(zoom)
        center = bounds.center()
        if (self._zoom == zoom and self._to_view(_xy(center)) == self._viewport_center()
                and not self._fit_on_resize):
            return True
        return self.center_on(_xy(center), zoom)

    def _bounded_zoom(self, factor: float) -> float:
        return max(self._fit_zoom() / 5, min(24.0, factor))

    def _fit_zoom(self) -> float:
        margin = 36
        return min(
            max(1, self.width() - margin) / self._image_rect.width(),
            max(1, self.height() - margin) / self._image_rect.height(),
            1.0,
        )

    def _viewport_center(self) -> QPointF:
        return QPointF(self.width() / 2, self.height() / 2)

    def _to_scene(self, view: QPointF) -> QPointF:
        return (view - self._offset) / self._zoom

    def _to_view(self, scene: Point) -> QPointF:
        return self._offset + QPointF(*scene) * self._zoom

    def _set_zoom(self, factor: float, anchor: QPointF) -> None:
        if self._image is None:
            return
        scene_anchor = self._to_scene(anchor)
        self._zoom = self._bounded_zoom(factor)
        self._offset = anchor - scene_anchor * self._zoom
        self._fit_on_resize = False
        if len(self._grains) > 500:
            self._motion.start()
        self.zoom_changed.emit(self._zoom)
        self.update()

    def _tile(self, x: int, y: int) -> QImage:
        key = x, y
        if key in self._tiles:
            self._tiles.move_to_end(key)
            return self._tiles[key]
        image = self._image
        tile = image.crop(
            (x, y, min(x + _TILE_SIZE, image.width), min(y + _TILE_SIZE, image.height))
        )
        self._tiles[key] = _pil_to_qimage(tile)
        if len(self._tiles) > _TILE_LIMIT:
            self._tiles.popitem(last=False)
        return self._tiles[key]

    def _paint_image(self, painter: QPainter, visible: QRectF) -> None:
        image = self._image
        preview_zoom = self._preview.width() / self._image_rect.width() if self._preview is not None else 0
        if self._preview is not None and self._zoom <= preview_zoom * (3 if self._motion.isActive() else 1.25):
            painter.drawImage(self._image_rect, self._preview)
        elif isinstance(image, QImage):
            painter.drawImage(self._image_rect, image)
        else:
            left = max(0, math.floor(visible.left() / _TILE_SIZE) * _TILE_SIZE)
            top = max(0, math.floor(visible.top() / _TILE_SIZE) * _TILE_SIZE)
            for y in range(top, min(image.height, math.ceil(visible.bottom())), _TILE_SIZE):
                for x in range(left, min(image.width, math.ceil(visible.right())), _TILE_SIZE):
                    painter.drawImage(QPointF(x, y), self._tile(x, y))

    @staticmethod
    def _outline(color: QColor, width: float, dashed: bool = False) -> QPen:
        pen = QPen(color, width)
        pen.setCosmetic(True)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        if dashed:
            pen.setStyle(Qt.PenStyle.DashLine)
        return pen

    def _paint_grain(self, painter: QPainter, grain: _Grain, selected: bool) -> None:
        path = self._vector(grain)
        if selected and self._edit is not None and self._edit[0] == grain.identifier:
            rings = list(grain.rings)
            rings[self._edit[3]] = tuple(self._edit[2])
            path = _path(rings[0], rings[1:])
        if self._layer == "contours":
            painter.setPen(self._outline(QColor(INK), 1.4))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPath(path)
            return
        tint = self._colors.get(grain.identifier, _BLUE if grain.confirmed else QColor("#C7ACFA"))
        # At overview scale a screen-width dashed stroke can be several
        # times wider than a whole particle. Use the actual footprint until
        # zoomed in. Selection and hit testing still use the original path.
        if not selected and self._zoom < 0.5 and len(self._grains) > 500:
            if self._layer == "mask" or self._show_fills:
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(tint if self._layer == "mask" else _rgba(tint, 180))
            else:
                painter.setPen(self._outline(tint, 0.5))
                painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPath(path)
            return
        if self._layer == "mask":
            painter.setPen(self._outline(_WHITE if selected else _BACKGROUND, 2 if selected else 0.7))
            painter.setBrush(tint.lighter(135) if selected else tint)
            painter.drawPath(path)
            return
        painter.setPen(self._outline(_WHITE if selected else tint, 2.4 if selected else 1.55, not grain.confirmed))
        painter.setBrush(_rgba(tint, 51 if selected else 27) if self._show_fills else Qt.BrushStyle.NoBrush)
        painter.drawPath(path)

    def _chip(
        self,
        painter: QPainter,
        position: QPointF,
        label: str,
        foreground: QColor = _WHITE,
        background: QColor = QColor("#273743"),
    ) -> None:
        font = QFont(self.font())
        font.setPointSize(9)
        painter.setFont(font)
        box = QRectF(position.x(), position.y(), painter.fontMetrics().horizontalAdvance(label) + 16, 24)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(background)
        painter.drawRoundedRect(box, 5, 5)
        painter.setPen(foreground)
        painter.drawText(box.adjusted(8, 0, -8, 0), Qt.AlignmentFlag.AlignVCenter, label)

    def _draw_point(self, painter: QPainter, point: QPointF, color: QColor, radius=3.0) -> None:
        painter.setPen(QPen(QColor("#101921"), 1))
        painter.setBrush(color)
        painter.drawEllipse(point, radius, radius)

    def _line(self, painter: QPainter, points: tuple[Point, Point], color=_CALIBRATION) -> None:
        first, second = (self._to_view(point) for point in points)
        painter.setPen(self._outline(color, 2.4))
        painter.drawLine(first, second)
        self._draw_point(painter, first, color, 4)
        self._draw_point(painter, second, color, 4)

    def _paint_draft(self, painter: QPainter) -> None:
        color = _AMBER if self._mode in {"roi", "review_hole"} else _BLUE
        if self._mode in {"calibrate", "review_cut"}:
            color = _CALIBRATION if self._mode == "calibrate" else _AMBER
            if self._hover is not None:
                self._line(painter, (self._draft[0], self._hover), color)
            self._draw_point(painter, self._to_view(self._draft[0]), color, 4)
            return
        vertices = [self._to_view(point) for point in self._draft]
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(self._outline(color, 1.8))
        painter.drawPolyline(QPolygonF(vertices))
        if self._hover is not None:
            painter.setPen(self._outline(color, 1.3, True))
            next_point = self._to_view(self._hover)
            painter.drawLine(vertices[-1], next_point)
            if len(vertices) >= 2:
                painter.drawLine(next_point, vertices[0])
        for index, point in enumerate(vertices):
            self._draw_point(painter, point, color, 4 if index == 0 else 3)

    def _paint_areas(self, painter, transform):
        self._area_labels.clear()
        if not self._areas:
            return
        painter.save()
        for key, path, done, total in self._areas:
            active = key == self._active_area
            if self._active_area and not active and self._mode not in {"area_box", "area_polygon"}:
                continue
            edge = transform.map(path)
            color = QColor("#54e5bf" if total and done == total else "#91c9ff" if total else "#a6b3c2")
            if active:
                color = _AMBER
            painter.setPen(self._outline(QColor(13, 25, 44, 180), 3.5))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPath(edge)
            painter.setPen(self._outline(color, 2 if active else 1.6, not active and done < total))
            painter.drawPath(edge)
            if self._active_area is not None and self._mode not in ("area_box", "area_polygon"):
                continue
            box = edge.boundingRect()
            if box.width() < 26 or box.height() < 15:
                continue
            label = f"{key:02d}"
            if total and done == total:
                label += "  ✓"
            elif box.width() >= 100:
                label += f"  {done}/{total}" if total else "  空"
            pos = box.topLeft() - QPointF(0, 25) if box.top() >= 26 else box.topLeft()
            if pos.y() < 0:
                continue
            self._chip(painter, pos, label, color, QColor("#142333"))
            width = painter.fontMetrics().horizontalAdvance(label) + 16
            if total and done:
                painter.fillRect(QRectF(pos.x()+3, pos.y()+21, max(2, (width-6)*done/total), 3), QColor("#54e5bf"))
            self._area_labels.append((key, QRectF(pos.x(), pos.y(), width, 24)))
        painter.restore()

    def _paint_review_marks(self, painter, grains, selected, visible):
        if self._scope is None or self._mode not in ("select", "pan"):
            return
        painter.save()
        if self.show_review_marks:
            painter.setBrush(QColor("#113340"))
            painter.setPen(self._outline(QColor("#71efd8"), 1.7))
            for g in self._nearby(visible, minimum=17/self._zoom):
                if not g.confirmed or (not self._show_unselected and g is not selected):
                    continue
                bounds = g.bounds
                if min(bounds.width(), bounds.height()) * self._zoom < 17 or not visible.contains(bounds.center()):
                    continue
                pos = self._to_view(_xy(bounds.center()))
                painter.drawEllipse(pos, 6, 6)
                painter.drawPolyline(QPolygonF([pos+QPointF(-3, 0), pos+QPointF(-1, 2), pos+QPointF(3, -2)]))
        if selected:
            bounds = selected.bounds
            if max(bounds.width(), bounds.height()) * self._zoom < 25:
                pos = self._to_view(_xy(bounds.center()))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                for color, width in ((QColor("#142333"), 4), (_WHITE, 2)):
                    painter.setPen(self._outline(color, width))
                    painter.drawEllipse(pos, 15, 15)
        painter.restore()

    def _paint_locator(self, painter, visible):
        self._locator_box = QRectF()
        if (not self._areas or self._active_area is None or not self.show_locator or
                self._zoom <= self._fit_zoom() * 1.08 or self._mode not in ("select", "pan")):
            return
        if self._locator is None:
            source = self._preview if self._preview is not None else self._image
            self._locator = source.scaled(112, 80, Qt.AspectRatioMode.KeepAspectRatio,
                                          Qt.TransformationMode.SmoothTransformation)
        w, h = self._locator.width(), self._locator.height()
        box = QRectF(self.width() - w - 12, 12, w, h)
        self._locator_box = box.adjusted(-12, -12, 12, 12)
        if self._hover is not None and self._locator_box.contains(self._to_view(self._hover)):
            return
        painter.save()
        painter.fillRect(box.adjusted(-3, -3, 3, 3), QColor("#142333"))
        painter.drawImage(box, self._locator)
        painter.fillRect(box, QColor(5, 16, 35, 108))
        t = QTransform.fromTranslate(box.x(), box.y())
        t.scale(w / self._image_rect.width(), h / self._image_rect.height())
        painter.setBrush(Qt.BrushStyle.NoBrush)
        for key, path, done, total in self._areas:
            painter.setPen(self._outline(_AMBER if key == self._active_area else _BLUE, 1))
            painter.drawPath(t.map(path))
        painter.setPen(self._outline(_WHITE, 1.5))
        frame = t.mapRect(visible.intersected(self._image_rect))
        if not frame.isEmpty():
            painter.drawRect(frame.adjusted(-1, -1, 1, 1))
        if self._selected in self._grains:
            self._draw_point(painter, t.map(self._grains[self._selected].bounds.center()), _AMBER, 3)
        painter.restore()

    def _paint_empty(self, painter: QPainter) -> None:
        mid = self._viewport_center()
        emblem = QRectF(mid.x() - 28, mid.y() - 87, 56, 56)
        painter.setPen(QPen(tone(self, "edge"), 1))
        painter.setBrush(tone(self, "soft"))
        painter.drawRoundedRect(emblem, 13, 13)
        x, y = mid.x(), mid.y() - 59
        painter.setPen(QPen(tone(self, "accent"), 1.6))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRoundedRect(QRectF(x - 13, y - 10, 26, 20), 4, 4)
        painter.drawEllipse(QPointF(x + 6, y - 4), 1.7, 1.7)
        painter.drawPolyline(QPolygonF([
            QPointF(x - 12, y + 5), QPointF(x - 4, y - 1),
            QPointF(x + 2, y + 5), QPointF(x + 6, y + 1), QPointF(x + 12, y + 7),
        ]))

        font = QFont(self.font())
        font.setPointSize(16)
        font.setWeight(QFont.Weight.DemiBold)
        painter.setFont(font)
        painter.setPen(tone(self, "ink"))
        painter.drawText(QRectF(0, mid.y() - 20, self.width(), 34), Qt.AlignmentFlag.AlignCenter, "从岩相照片开始")
        font.setPointSize(10)
        font.setWeight(QFont.Weight.Normal)
        painter.setFont(font)
        painter.setPen(tone(self, "muted"))
        painter.drawText(QRectF(0, mid.y() + 16, self.width(), 24), Qt.AlignmentFlag.AlignCenter,
                         "拖入照片继续工程，或拖入测量表作图")

        self._open_button = QRectF(mid.x() - 52, mid.y() + 57, 104, 34)
        painter.setBrush(tone(self, "pressed" if self._open_button_pressed else "action"))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawRoundedRect(self._open_button, 6, 6)
        painter.setPen(tone(self, "on_action"))
        font.setWeight(QFont.Weight.DemiBold)
        painter.setFont(font)
        painter.drawText(self._open_button, Qt.AlignmentFlag.AlignCenter, "选择照片")

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.fillRect(self.rect(), _BACKGROUND if self._image is not None else tone(self, "field"))
        if self._image is None:
            self._paint_empty(painter)
            return

        visible = QRectF(self._to_scene(QPointF()), self._to_scene(QPointF(self.width(), self.height())))
        transform = QTransform()
        transform.translate(self._offset.x(), self._offset.y())
        transform.scale(self._zoom, self._zoom)
        painter.save()
        painter.setTransform(transform)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, self._zoom < 3.0)
        if self._layer in ("mask", "contours"):
            painter.fillRect(self._image_rect, QColor("#0a1013" if self._layer == "mask" else "#ffffff"))
        else:
            self._paint_image(painter, visible)
        if self._layer == "original":
            painter.restore()
            return
        if getattr(self, "clip_to_roi", False) and not self._roi.isEmpty():
            painter.setClipPath(self._roi)
        if self._show_roi and not self._roi.isEmpty():
            painter.setPen(self._outline(_AMBER, 2, True))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPath(self._roi)
        grains = self._visible_grains()
        selected = grains.get(self._selected)
        if self._areas and self._active_area and self._mode not in ("area_box", "area_polygon"):
            outside = QPainterPath()
            outside.addRect(self._image_rect)
            outside.addPath(next(path for k, path, _, _ in self._areas if k == self._active_area))
            painter.fillPath(outside, QColor(9, 17, 32, 102))
        # Dense dashed borders dominate frame time during wheel and pan
        # events. Use the very same paths with a simple pen until idle.
        moving = self._motion.isActive()
        overview = (self._layer in ("overlay", "mask", "contours") and self._show_unselected
                    and (self._show_fills or self._layer != "overlay")
                    and len(grains) > 500 and self._zoom < (1.25 if moving else 0.5))
        if overview and self._overview_layer != self._layer:
            self._overview = None
        if overview and self._overview is None and self._colors:
            # A geometry or palette change invalidates the old preview.
            size = int(self._image_rect.width()), int(self._image_rect.height())
            self._overview_layer = self._layer
            if grains is self._grains:
                if self._layer not in self._previews:
                    self._previews[self._layer] = _overview(grains, size, self._colors, self._layer)
                self._overview = self._previews[self._layer]
            else:
                self._overview = _overview(grains, size, self._colors, self._layer)
        if (overview and self._overview is not None and
                (moving or self._zoom * self._image_rect.width() <= self._overview.width() * 1.25)):
            painter.drawImage(self._image_rect, self._overview)
        elif self._show_unselected:
            if moving:
                painter.save()
                painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
                painter.setBrush(Qt.BrushStyle.NoBrush)
            for grain in self._nearby(visible):
                if grain is not selected and visible.intersects(grain.bounds):
                    if moving:
                        tint = self._colors.get(grain.identifier, _BLUE)
                        if self._layer == "mask":
                            painter.setPen(Qt.PenStyle.NoPen)
                            painter.setBrush(tint)
                        else:
                            painter.setPen(self._outline(QColor(INK) if self._layer == "contours" else tint, 1))
                        painter.drawPath(self._vector(grain))
                    else:
                        self._paint_grain(painter, grain, False)
            if moving:
                painter.restore()
        if self._highlighted:
            self._paint_selection(painter, grains, visible, overview)
        if selected is not None:
            self._paint_grain(painter, selected, True)
        painter.restore()

        self._paint_areas(painter, transform)
        if not moving:
            self._paint_review_marks(painter, grains, selected, visible)
        if self._show_labels and not moving:
            self._paint_labels(painter, visible)
        if selected is not None and self._mode == "select":
            self._paint_handles(painter, selected, visible)
        if self._show_calibration and self._calibration is not None:
            self._line(painter, self._calibration)
        self._paint_locator(painter, visible)
        if self._area_drag:
            start, end = self._area_drag
            painter.setPen(self._outline(_AMBER, 2, True))
            painter.setBrush(_rgba(_AMBER, 42))
            painter.drawRect(QRectF(self._to_view(start), self._to_view(end)).normalized())
        if self._draft:
            self._paint_draft(painter)
        hint = self._HINTS.get(self._mode)
        if hint:
            self._chip(painter, QPointF(12, self.height() - 36), hint, QColor("#DCE7EB"))

    def _paint_selection(self, painter, grains, visible, overview):
        if overview and self._overview is not None and len(self._highlighted) > 500:
            if self._selection_preview is None:
                if (len(self._highlighted)+1 == len(grains) and self._selected in grains
                        and self._highlighted.issubset(grains.keys())):
                    image = self._overview.copy()
                    fill = QPainter(image)
                    fill.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceIn)
                    fill.fillRect(image.rect(), _AMBER)
                    fill.end()
                    self._selection_preview = image
                else:
                    # Filtering by category can select thousands of nonadjacent
                    # paths. Render the subset only once while panning at fit.
                    chosen = {key: item for key, item in grains.items() if key in self._highlighted}
                    size = int(self._image_rect.width()), int(self._image_rect.height())
                    self._selection_preview = _overview(chosen, size, dict.fromkeys(chosen, _AMBER))
            if self._selection_preview is not None:
                painter.drawImage(self._image_rect, self._selection_preview)
                return
        if len(self._highlighted) > 500:
            targets = (g for g in self._nearby(visible) if g.identifier in self._highlighted)
        else:
            targets = (grains[k] for k in self._highlighted if k in grains)
        painter.setPen(self._outline(_AMBER, 2.6))
        painter.setBrush(_rgba(_AMBER, 72))
        for grain in targets:
            if visible.intersects(grain.bounds):
                painter.drawPath(self._vector(grain))

    def _paint_handles(self, painter, selected, visible):
        # Keep a small grain legible in the overview. This affects only the
        # markers. Hit testing and the outline always use all original points.
        offset = 0
        for n, ring in enumerate(selected.rings):
            points = self._edit[2] if self._edit and self._edit[3] == n else ring
            if self._edit:
                active = self._edit[1] if self._edit[3] == n else None
            else:
                active = self._hover_vertex - offset if self._hover_vertex is not None else None
            offset += len(points)
            if active is not None and 0 <= active < len(points):
                self._draw_point(painter, self._to_view(points[active]), _AMBER, 4.0)
            if self._zoom < 3:
                xs, ys = zip(*points)
                if min(max(xs)-min(xs), max(ys)-min(ys)) * self._zoom < 40:
                    continue
            step = max(1, len(points) // 250) if self._zoom < 3 else 1
            last = first = None
            for i in range(0, len(points), step):
                if i == active or not visible.contains(QPointF(*points[i])):
                    continue
                point = self._to_view(points[i])
                if last is not None and min((point - last).manhattanLength(), (point - first).manhattanLength()) < 13:
                    continue
                if first is None:
                    first = point
                last = point
                self._draw_point(painter, point, _WHITE, 3.8 if len(points) < 50 else 2.3)

    def _paint_labels(self, painter: QPainter, visible: QRectF) -> None:
        for grain in self._nearby(visible, minimum=26/self._zoom):
            if not self._show_unselected and grain.identifier != self._selected:
                continue
            bounds = grain.bounds
            if not visible.intersects(bounds):
                continue
            if grain.identifier != self._selected and min(bounds.width(), bounds.height()) * self._zoom < 26:
                continue
            anchor = self._to_view(_xy(bounds.center()))
            self._chip(
                painter, anchor + QPointF(6, 6), str(grain.identifier),
                _BLUE if grain.confirmed else QColor("#C7ACFA"), QColor("#172F35"),
            )

    def _refresh_cursor(self, view: QPointF | None = None) -> None:
        vertex = None
        if self._image is None:
            cursor = (Qt.CursorShape.PointingHandCursor
                      if view is not None and self._open_button.contains(view)
                      else Qt.CursorShape.ArrowCursor)
        elif self._pan_start is not None:
            cursor = Qt.CursorShape.ClosedHandCursor
        elif self._layer == "original" or self._mode == "pan" or self._space_down:
            cursor = Qt.CursorShape.OpenHandCursor
        elif self._mode == "select":
            vertex = self._vertex_at(view) if view is not None else None
            cursor = (Qt.CursorShape.PointingHandCursor
                      if vertex is not None
                      else Qt.CursorShape.ArrowCursor)
        else:
            cursor = Qt.CursorShape.CrossCursor
        if vertex != self._hover_vertex:
            self._hover_vertex = vertex
            self.update()
        self.setCursor(cursor)

    def _vertex_at(self, view: QPointF) -> int | None:
        grain = self._grains.get(self._selected)
        if grain is None or self._layer == "original":
            return None
        cursor = self._to_scene(view)
        px, py = cursor.x(), cursor.y()
        limit = min(7.0 / self._zoom, 0.25 * min(grain.bounds.width(), grain.bounds.height()))
        best = None
        offset = 0
        for ring in grain.rings:
            for i, (x, y) in enumerate(ring):
                distance = abs(x - px) + abs(y - py)
                if distance <= limit:
                    limit, best = distance, offset + i
            offset += len(ring)
        return best

    @staticmethod
    def _ring_index(grain, index):
        for n, ring in enumerate(grain.rings):
            if index < len(ring):
                return n, index
            index -= len(ring)
        raise ValueError("该顶点已变化，请重新选择。")

    def _edge_at(self, grain, view):
        x, y = _xy(self._to_scene(view))
        best, limit = None, (8 / self._zoom) ** 2
        for n, ring in enumerate(grain.rings):
            for i, (ax, ay) in enumerate(ring):
                bx, by = ring[(i + 1) % len(ring)]
                dx, dy = bx - ax, by - ay
                if not (dx or dy):
                    continue
                fraction = ((x - ax) * dx + (y - ay) * dy) / (dx * dx + dy * dy)
                if not 0 < fraction < 1:
                    continue
                point = ax + fraction * dx, ay + fraction * dy
                distance = (x - point[0])**2 + (y - point[1])**2
                if distance < limit:
                    best, limit = (n, i + 1, point), distance
        return best

    def _commit_ring(self, identifier, n, points):
        if n == 0:
            self.polygon_edited.emit(identifier, tuple(points))
        else:
            self.ring_edited.emit(identifier, n, tuple(points))

    def _edit_node(self, view, *, menu=False, insert_only=False):
        grain = self._grains.get(self._selected)
        if grain is None or self._layer == "original":
            self.edit_hint.emit("请先选中一颗粒，再右击顶点或边线。")
            return
        vertex = self._vertex_at(view)
        if vertex is not None:
            if insert_only:
                return
            n, index = self._ring_index(grain, vertex)
            points = list(grain.rings[n])
            if len(points) <= 3:
                self.edit_hint.emit("闭合轮廓至少保留三个顶点。")
                return
            del points[index]
            title = "删除此顶点"
        else:
            edge = self._edge_at(grain, view)
            if not edge:
                self.edit_hint.emit("请靠近选中颗粒的边线或顶点，必要时点“聚焦”放大。")
                return
            n, index, point = edge
            points = list(grain.rings[n])
            points.insert(index, point)
            title = "在此添加顶点"

        def commit():
            if self._grains.get(self._selected) is grain:
                self._commit_ring(grain.identifier, n, points)

        if menu:
            popup = QMenu(self)
            popup.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
            popup.addAction(title, commit)
            popup.popup(self.mapToGlobal(view.toPoint()))
        else:
            commit()

    def _find_grain(self, scene: QPointF):
        if getattr(self, "clip_to_roi", False) and not self._roi.isEmpty() and not self._roi.contains(scene):
            return None
        return next(
            (
                grain.identifier for grain in self._nearby(QRectF(scene, scene), reverse=True)
                if (self._show_unselected or grain.identifier == self._selected)
                and grain.bounds.contains(scene) and self._vector(grain).contains(scene)
            ),
            None,
        )

    def _add_draft_point(self, point: Point) -> None:
        if not self._draft or (self._to_view(point) - self._to_view(self._draft[-1])).manhattanLength() > 3.5:
            self._draft.append(point)
        self.update()

    def _finish_polygon(self) -> bool:
        if len(self._draft) < 3:
            return False
        points = tuple(self._draft)
        twice_area = abs(sum(x * yy - xx * y for (x, y), (xx, yy) in zip(points, (*points[1:], points[0]))))
        if twice_area < 1e-8:
            return False
        self._draft.clear()
        self.polygon_drawn.emit(self._mode, points)
        self.update()
        return True

    def _area_point(self, view):
        scene = self._to_scene(view)
        return (max(0., min(self._image_rect.width(), scene.x())),
                max(0., min(self._image_rect.height(), scene.y())))

    def mousePressEvent(self, event) -> None:
        view = event.position()
        button = event.button()
        if self._image is None:
            self._open_button_pressed = button == Qt.MouseButton.LeftButton and self._open_button.contains(view)
            self.update()
            return

        self.setFocus(Qt.FocusReason.MouseFocusReason)
        if button == Qt.MouseButton.MiddleButton or (
            button == Qt.MouseButton.LeftButton and (self._layer == "original" or self._mode == "pan" or self._space_down)
        ):
            self._pan_start = view
            self._pan_offset = self._offset
            self._refresh_cursor()
            return
        if self._layer == "original":
            return
        if button == Qt.MouseButton.RightButton and self._mode == "area_box":
            self.cancel_drawing()
            self.drawing_cancelled.emit()
            return
        if button == Qt.MouseButton.RightButton and self._draft:
            self._draft.pop()
            self.update()
            return
        if button == Qt.MouseButton.RightButton and self._mode == "select":
            self._edit_node(view, menu=True)
            return
        if button != Qt.MouseButton.LeftButton:
            return
        scene = self._to_scene(view)
        if self._mode == "area_box":
            point = self._area_point(view)
            self._area_drag = (point, point)
            self.update()
        elif self._mode == "select":
            if not event.modifiers():
                for key, box in reversed(self._area_labels):
                    if box.contains(view):
                        self.area_requested.emit(key)
                        return
            if event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
                hit = self._find_grain(scene)
                if hit is not None:
                    self.selection_toggled.emit(hit)
                return
            if event.modifiers() & Qt.KeyboardModifier.AltModifier:
                self._edit_node(view)
                return
            vertex = self._vertex_at(view)
            if vertex is not None:
                grain = self._grains[self._selected]
                n, index = self._ring_index(grain, vertex)
                self._edit = grain.identifier, index, list(grain.rings[n]), n
            else:
                self._selected = self._find_grain(scene)
                self._hover_vertex = None
                self.selection_changed.emit(self._selected)
                self.update()
        elif self._image_rect.contains(scene):
            if self._mode in {"calibrate", "review_cut"} and self._draft:
                if (self._to_view(self._draft[0]) - view).manhattanLength() > 3.5:
                    points = self._draft[0], _xy(scene)
                    self._draft.clear()
                    if self._mode == "calibrate":
                        self.calibration_drawn.emit(points)
                    else:
                        self.polygon_drawn.emit(self._mode, points)
                    self.update()
            elif self._mode in self._POLYGON_MODES and len(self._draft) >= 3 and (
                self._to_view(self._draft[0]) - view
            ).manhattanLength() <= 10:
                self._finish_polygon()
            else:
                self._add_draft_point(_xy(scene))

    def mouseMoveEvent(self, event) -> None:
        view = event.position()
        if self._image is None:
            self._refresh_cursor(view)
            return
        if self._pan_start is not None:
            self._offset = self._pan_offset + view - self._pan_start
            self._fit_on_resize = False
            if len(self._grains) > 500:
                self._motion.start()
        scene = self._to_scene(view)
        previous = self._hover
        self._hover = _xy(scene) if self._image_rect.contains(scene) else None
        self.cursor_changed.emit(self._hover)
        if self._area_drag:
            self._area_drag = self._area_drag[0], self._area_point(view)
        if self._area_drag or (not self._locator_box.isEmpty() and (
                (previous is not None and self._locator_box.contains(self._to_view(previous))) !=
                (self._hover is not None and self._locator_box.contains(view)))):
            self.update()
        if self._edit is not None:
            _, vertex, points, _ = self._edit
            points[vertex] = (
                min(max(0.0, scene.x()), self._image_rect.width()),
                min(max(0.0, scene.y()), self._image_rect.height()),
            )
        self._refresh_cursor(view)
        if self._draft or self._edit is not None or self._pan_start is not None:
            self.update()

    def mouseReleaseEvent(self, event) -> None:
        if self._image is None:
            if self._open_button_pressed:
                self._open_button_pressed = False
                self.update()
                if self._open_button.contains(event.position()):
                    self.image_open_requested.emit()
            return
        if self._pan_start is not None and event.button() in {
            Qt.MouseButton.LeftButton, Qt.MouseButton.MiddleButton
        }:
            self._pan_start = None
            self._refresh_cursor(event.position())
        if self._area_drag and event.button() == Qt.MouseButton.LeftButton:
            x, y = self._area_drag[0]
            u, v = self._area_point(event.position())
            self._area_drag = None
            self.update()
            if min(abs(x-u), abs(y-v)) * self._zoom >= 4:
                self.polygon_drawn.emit("area_box", ((x, y), (u, y), (u, v), (x, v)))
            else:
                self.edit_hint.emit("复核框太小。请拖动鼠标框住一组颗粒，或按 Esc 取消。")
            return
        if self._edit is not None and event.button() == Qt.MouseButton.LeftButton:
            identifier, _, points, n = self._edit
            self._edit = None
            grain = self._grains.get(identifier)
            if grain is not None and tuple(points) != grain.rings[n]:
                self._commit_ring(identifier, n, points)
            self.update()

    def mouseDoubleClickEvent(self, event) -> None:
        if (self._mode == "select" and self._layer != "original" and self._selected is not None
                and event.button() == Qt.MouseButton.LeftButton and not event.modifiers()):
            self._edit_node(event.position(), insert_only=True)
            return
        if (self._layer != "original" and event.button() == Qt.MouseButton.LeftButton and self._mode in self._POLYGON_MODES
                and len(self._draft) >= 2):
            if self._image is not None and self._image_rect.contains(self._to_scene(event.position())):
                self._add_draft_point(_xy(self._to_scene(event.position())))
                self._finish_polygon()

    def wheelEvent(self, event) -> None:
        delta = event.angleDelta().y() or event.pixelDelta().y()
        if self._image is not None and delta:
            self._set_zoom(self._zoom * (1.18 ** (delta / 120)), event.position())
            event.accept()
        else:
            event.ignore()

    def keyPressEvent(self, event) -> None:
        key = event.key()
        if key == Qt.Key.Key_Space and self._image is not None:
            self._space_down = True
            self._refresh_cursor()
        elif key == Qt.Key.Key_Escape:
            self.cancel_drawing()
            self.drawing_cancelled.emit()
        elif event.modifiers() & Qt.KeyboardModifier.ControlModifier and key == Qt.Key.Key_C:
            self.copy_requested.emit()
        elif event.modifiers() & Qt.KeyboardModifier.ControlModifier and key == Qt.Key.Key_V:
            self.paste_requested.emit()
        elif self._layer == "original" and self._image is not None:
            super().keyPressEvent(event)
            return
        elif key in {Qt.Key.Key_Return, Qt.Key.Key_Enter}:
            if self._image is None:
                self.image_open_requested.emit()
            elif self._mode in self._POLYGON_MODES:
                self._finish_polygon()
        elif key == Qt.Key.Key_Backspace and self._draft:
            self._draft.pop()
            self.update()
        elif key == Qt.Key.Key_Delete and self._selected is not None and self._mode not in ("area_box", "area_polygon"):
            self.deletion_requested.emit(self._selected)
        else:
            super().keyPressEvent(event)
            return
        event.accept()

    def keyReleaseEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_Space:
            self._space_down = False
            self._refresh_cursor()
            event.accept()
        else:
            super().keyReleaseEvent(event)

    def resizeEvent(self, event) -> None:
        if self._image is not None:
            if self._fit_on_resize:
                self.fit_image()
            elif event.oldSize().isValid():
                self._offset += QPointF(
                    (event.size().width() - event.oldSize().width()) / 2,
                    (event.size().height() - event.oldSize().height()) / 2,
                )
        super().resizeEvent(event)

    def leaveEvent(self, event) -> None:
        self._hover = None
        self._refresh_cursor()
        self.cursor_changed.emit(None)
        if self._draft or not self._locator_box.isEmpty():
            self.update()
        super().leaveEvent(event)

    def focusOutEvent(self, event) -> None:
        self._space_down = False
        self._pan_start = None
        self._refresh_cursor()
        super().focusOutEvent(event)

    def dragEnterEvent(self, event) -> None:
        if event.mimeData().hasUrls() and any(url.isLocalFile() for url in event.mimeData().urls()):
            event.acceptProposedAction()

    def dropEvent(self, event) -> None:
        from pathlib import Path
        from .table_input import FORMATS

        files = [url.toLocalFile() for url in event.mimeData().urls() if url.isLocalFile()]
        if files:
            if all(Path(file).suffix.casefold() in FORMATS for file in files):
                self.tables_dropped.emit(files)
            else:
                self.image_file_dropped.emit(files[0])
            event.acceptProposedAction()
