"""Navigation and display controls for reviewing particle boundaries."""

from __future__ import annotations


class ReviewViewMixin:
    def build_review_view_menu(self, menu):
        menu.addAction("聚焦所选颗粒", self.review_focus_selected)
        menu.addAction("所选颗粒居中并按 1:1 查看", self.review_selected_original_scale)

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
