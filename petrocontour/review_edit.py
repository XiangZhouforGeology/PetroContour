"""Participant-facing commands for editing the selected particle."""

from dataclasses import replace
from math import hypot

from PySide6.QtWidgets import QComboBox, QDialog, QDoubleSpinBox, QMenu, QSpinBox, QToolButton

from .review_geometry import merge_grains, pixel_area, split_grain


def _bounds(polygon):
    x, y = zip(*polygon.points)
    return min(x), min(y), max(x), max(y)


def _distance(first, other):
    l1, t1, r1, b1 = first
    l2, t2, r2, b2 = _bounds(other)
    return hypot(max(l1 - r2, l2 - r1, 0), max(t1 - b2, t2 - b1, 0))


class ReviewEditMixin:
    def _build_review_edit(self, layout):
        self.review_button = QToolButton(self)
        self.review_button.setText("复核操作")
        self.review_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.review_menu = QMenu(self.review_button)
        self.review_menu.addAction("沿线细分", self._start_review_cut)
        self.review_menu.addAction("带间隔细分…", self._configure_review_cut)
        self.review_menu.addAction("与附近颗粒合并…", self._choose_review_merge)
        self.review_button.setMenu(self.review_menu)
        layout.addWidget(self.review_button)

    def _review_grain(self):
        if self.project is not None:
            return next((g for g in self.project.grains if g.id == self.selection), None)
        return None

    def _configure_review_cut(self):
        if self._review_grain() is None:
            return
        dialog, form = self._form("分离带宽度")
        width = QDoubleSpinBox(minimum=0.5, maximum=200.0, value=2.0, singleStep=0.5)
        width.setSuffix(" px")
        form.addRow("总宽度", width)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self._start_review_cut(gap=width.value())

    def _start_review_cut(self, *, gap=0):
        if self._review_grain() is not None:
            self._review_cut_gap = gap
            self.canvas.set_mode("review_cut")
            mode = f"切线两侧合计移除 {gap:g} px 宽的分离带。" if gap else "细分保留原颗粒的全部像素。"
            self.mode_hint.setText(f"点选两端确定切线。{mode}")

    def _apply_review_cut(self, points):
        grain = self._review_grain()
        if grain is None:
            self.set_mode("select")
            return
        dimensions = self.photo.width, self.photo.height
        try:
            polygons = split_grain(grain.polygon, *points, *dimensions, gap=self._review_cut_gap)
        except (ValueError, RuntimeError) as error:
            self.fail("未能细分颗粒", error)
            return
        removed = pixel_area(grain.polygon, *dimensions) - sum(pixel_area(p, *dimensions) for p in polygons)
        self._replace_review_grains(
            grain, {grain.id}, polygons, f"{grain.id} 已细分为 {len(polygons)} 个待复核轮廓，移除 {removed} px²。",
        )

    def _choose_review_merge(self):
        grain = self._review_grain()
        if grain is None:
            return
        bounds = _bounds(grain.polygon)
        ordered = sorted(
            ((_distance(bounds, g.polygon), g) for g in self.project.grains if g.id != grain.id),
            key=lambda pair: (pair[0], pair[1].id),
        )
        if not ordered:
            self.notice("当前项目中没有可合并的其他颗粒。")
            return
        dialog, form = self._form(f"合并颗粒 {grain.id}")
        targets = QComboBox()
        for distance, candidate in ordered[:20]:
            targets.addItem(f"{candidate.id}  ·  外框间距 {distance:.1f} px", candidate.id)
        form.addRow("附近颗粒", targets)
        gap = QSpinBox(minimum=0, maximum=50, value=0)
        gap.setToolTip("允许填补的最多间隔像素。设为 0 时只合并接触或重叠的颗粒。")
        form.addRow("桥接上限（px）", gap)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            partner = next(g for g in self.project.grains if g.id == targets.currentData())
            self._apply_review_merge(grain, partner, max_gap=gap.value())

    def _apply_review_merge(self, grain, partner, *, max_gap=0):
        selected = {grain.id, partner.id}
        try:
            polygon = merge_grains(
                (grain.polygon, partner.polygon), self.photo.width, self.photo.height,
                max_gap=max_gap, roi=self.project.roi,
                exclude=(g.polygon for g in self.project.grains if max_gap and g.id not in selected),
            )
        except (ValueError, RuntimeError) as error:
            self.fail("未能合并颗粒", error)
            return
        self._replace_review_grains(
            grain, selected, (polygon,), f"{grain.id} 和 {partner.id} 已合并为待复核轮廓。",
        )

    def _replace_review_grains(self, lead, removed_ids, polygons, message):
        self._record_revision()
        project = self.project
        project.grains = [
            replace(grain, polygon=polygons[0], confirmed=False) if grain.id == lead.id else grain
            for grain in project.grains if grain.id == lead.id or grain.id not in removed_ids
        ]
        for polygon in polygons[1:]:
            project.add_grain(polygon, confirmed=False)
        self.selection = lead.id
        self.set_mode("select")
        self._refresh_annotations()
        self.notice(message)
