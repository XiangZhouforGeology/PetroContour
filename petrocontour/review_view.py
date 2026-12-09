"""Navigation and display controls for reviewing particle boundaries."""

from __future__ import annotations

import json
import math
from pathlib import Path
from tempfile import NamedTemporaryFile

from PIL import Image, ImageOps, PngImagePlugin
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QDoubleSpinBox, QFileDialog, QFormLayout, QInputDialog

from .project import photo_sha256


def write_particle_context_png(path, photo, grain, padding: int = 24, *, source_sha256=None):
    """Export the oriented source pixels around one grain with its original coordinates."""
    target = Path(path)
    if target.resolve() == photo.path.resolve():
        raise ValueError("请选择和原图不同的文件名。")
    if source_sha256 and photo_sha256(photo.path) != source_sha256:
        raise ValueError("原图内容已变化，请重新打开图像。")
    x, y = zip(*grain.polygon.points)
    left, top = max(0, math.floor(min(x))), max(0, math.floor(min(y)))
    right, bottom = min(photo.width, math.ceil(max(x))), min(photo.height, math.ceil(max(y)))
    if left >= right or top >= bottom:
        raise ValueError("所选颗粒没有落在原图范围内。")
    bounds = (
        max(0, left - padding), max(0, top - padding),
        min(photo.width, right + padding), min(photo.height, bottom + padding),
    )
    with Image.open(photo.path) as image:
        oriented = ImageOps.exif_transpose(image)
        if oriented.size != (photo.width, photo.height):
            raise ValueError("原图尺寸已变化，请重新打开图像。")
        crop = oriented.crop(bounds)
    attributes = PngImagePlugin.PngInfo()
    attributes.add_itxt("PetroContour", json.dumps({
        "source": photo.path.name,
        "coordinates": "EXIF-oriented source pixels",
        "source_size_px": [photo.width, photo.height],
        "crop_bounds_px": bounds,
        "grain_id": grain.id,
        "exterior_px": grain.polygon.points,
        "holes_px": grain.polygon.holes,
    }, ensure_ascii=False))
    icc = crop.info.get("icc_profile")
    with NamedTemporaryFile(dir=target.parent, prefix=".petrocontour-", suffix=".png", delete=False) as stream:
        temporary = Path(stream.name)
        try:
            crop.save(stream, format="PNG", pnginfo=attributes, icc_profile=icc)
        except BaseException:
            stream.close()
            temporary.unlink(missing_ok=True)
            raise
    try:
        temporary.replace(target)
    finally:
        temporary.unlink(missing_ok=True)
    return bounds


class ReviewViewMixin:
    def build_review_view_menu(self, menu):
        menu.addAction("聚焦所选颗粒", self.review_focus_selected)
        menu.addAction("所选颗粒居中并按 1:1 查看", self.review_selected_original_scale)
        menu.addSeparator()
        menu.addAction("定位到像素坐标…", self.review_go_to_coordinate)
        menu.addAction("记住当前视野", self.review_remember_view)
        menu.addAction("恢复记住的视野", self.review_restore_view)
        menu.addSeparator()
        self._review_toggle(menu, "显示其他颗粒", self.canvas.set_unselected_visible)
        self._review_toggle(menu, "显示轮廓填色", self.canvas.set_annotation_fills)
        self._review_toggle(menu, "显示有效区边界", self.canvas.set_roi_visible)
        self._review_toggle(menu, "显示比例尺标定线", self.canvas.set_calibration_visible)
        menu.addSeparator()
        menu.addAction("定位所选颗粒的顶点…", self.review_focus_vertex)
        menu.addAction("导出所选颗粒原像素视野…", self.review_export_particle_context)

    @staticmethod
    def _review_toggle(menu, text, callback):
        item = menu.addAction(text)
        item.setCheckable(True)
        item.setChecked(True)
        item.toggled.connect(callback)
        return item

    def _review_selected_grain(self):
        grain = next(
            (item for item in self.project.grains if item.id == self.selection),
            None,
        ) if self.project is not None else None
        if grain is None:
            self.notice("请先选择需要复核的颗粒。")
        return grain

    def review_focus_selected(self):
        grain = self._review_selected_grain()
        if grain and self.canvas.focus_polygon(grain.polygon.points):
            self.notice(f"已聚焦颗粒 {grain.id}。")

    def review_selected_original_scale(self):
        grain = self._review_selected_grain()
        if grain and self.canvas.focus_polygon(grain.polygon.points, original_scale=True):
            self.notice(f"颗粒 {grain.id} 已按原始像素居中。")

    def _review_image_key(self):
        if self.photo is None or self.project is None:
            return None
        return self.photo.path, self.photo.width, self.photo.height, self.project.sha256

    def review_go_to_coordinate(self):
        position = self.canvas.view_position()
        if self.photo is None or position is None:
            self.notice("打开原图后即可定位到像素坐标。")
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("定位到像素坐标")
        form = QFormLayout(dialog)
        fields = []
        for title, limit, current in (
            ("X (px)", self.photo.width, position.center[0]),
            ("Y (px)", self.photo.height, position.center[1]),
        ):
            coordinate = QDoubleSpinBox()
            coordinate.setDecimals(3)
            coordinate.setRange(0, limit)
            coordinate.setValue(current)
            form.addRow(title, coordinate)
            fields.append(coordinate)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("定位")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        form.addRow(buttons)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            x, y = (field.value() for field in fields)
            self.canvas.center_on((x, y))
            self.notice(f"视野中心已移至 X {x:g} px，Y {y:g} px。")

    def review_remember_view(self):
        key, position = self._review_image_key(), self.canvas.view_position()
        if key is None or position is None:
            self.notice("打开原图后即可记住视野。")
            return
        self._review_bookmark = key, position
        self.notice("已记住当前视野的中心与缩放倍率。")

    def review_restore_view(self):
        bookmark = getattr(self, "_review_bookmark", None)
        if bookmark is None or bookmark[0] != self._review_image_key():
            self.notice("当前原图没有已记住的视野。")
            return
        position = bookmark[1]
        self.canvas.center_on(position.center, position.zoom)
        self.notice("已恢复记住的视野。")

    def review_focus_vertex(self):
        grain = self._review_selected_grain()
        position = self.canvas.view_position()
        if grain is None or position is None:
            return
        points = grain.polygon.points
        nearest = min(range(len(points)), key=lambda index: math.dist(points[index], position.center))
        number, accepted = QInputDialog.getInt(
            self, "定位轮廓顶点", "外轮廓顶点序号，从 1 开始",
            nearest + 1, 1, len(points), 1,
        )
        if accepted:
            x, y = points[number - 1]
            self.canvas.center_on((x, y), 4.0)
            self.notice(f"颗粒 {grain.id} 的第 {number} 个顶点  ·  X {x:g}，Y {y:g} px")

    def review_export_particle_context(self):
        grain = self._review_selected_grain()
        if grain is None or self.photo is None:
            return
        safe_id = "".join(char if char.isalnum() or char in "-_" else "_" for char in grain.id)
        suggested = self.photo.path.parent / f"{self.photo.path.stem}-{safe_id or 'grain'}-视野.png"
        dialog = QFileDialog(self, "导出颗粒原像素视野", str(suggested.parent), "PNG 原像素视野 (*.png)")
        dialog.setAcceptMode(QFileDialog.AcceptMode.AcceptSave)
        dialog.setDefaultSuffix("png")
        dialog.selectFile(suggested.name)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        target = Path(dialog.selectedFiles()[0])
        if target.suffix.casefold() != ".png":
            self.notice("请选择 .png 扩展名来保存颗粒视野。")
            return
        try:
            x, y, right, bottom = write_particle_context_png(
                target, self.photo, grain, source_sha256=self.project.sha256,
            )
        except (OSError, ValueError) as error:
            self.fail("无法导出颗粒视野", error)
            return
        self.notice(f"已导出颗粒 {grain.id} 的 {right - x} × {bottom - y} px 原像素视野。")
