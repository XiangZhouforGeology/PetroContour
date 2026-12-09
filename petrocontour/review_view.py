"""Navigation and display controls for reviewing particle boundaries."""

from __future__ import annotations

from PySide6.QtWidgets import QDialog, QDialogButtonBox, QDoubleSpinBox, QFormLayout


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
