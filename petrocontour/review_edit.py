"""Participant-facing commands for editing the selected particle."""

from dataclasses import replace
from math import hypot

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QComboBox, QDialog, QDoubleSpinBox, QLabel, QMenu, QSpinBox, QToolButton

from .core import Polygon


def _bounds(polygon):
    x, y = zip(*polygon.exterior_points)
    return min(x), min(y), max(x), max(y)


def _distance(first, other):
    l1, t1, r1, b1 = first
    l2, t2, r2, b2 = _bounds(other)
    return hypot(max(l1 - r2, l2 - r1, 0), max(t1 - b2, t2 - b1, 0))


class ReviewEditMixin:
    def _build_review_edit(self, layout):
        self.review_button = QToolButton(self, objectName="moreTools")
        self.review_button.setText("复核操作")
        self.review_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.review_menu = QMenu(self.review_button)
        self.review_menu.addAction("重新圈定这颗", self._start_redraw)
        self.review_menu.addAction("设置颗粒类别…", self._assign_category)
        self.review_menu.addAction("将所选设为晶形组…", lambda: self._edit_project_groups(selected=True))
        self.review_menu.addAction("沿线细分", self._start_review_cut)
        self.review_menu.addAction("矩形规则细分…", self._choose_rule_split)
        self.review_menu.addAction("带间隔细分…", self._configure_review_cut)
        self.review_menu.addAction("合并颗粒（可不相接）…", self._choose_review_merge)
        self.ungroup_action = self.review_menu.addAction("将分离片段拆回独立颗粒", self._unmerge_parts)
        self.review_menu.addSeparator()
        self.review_menu.addAction("绘制内部孔洞", self._start_review_hole)
        self.remove_hole_action = self.review_menu.addAction("填回已有孔洞…", self._choose_remove_hole)
        self.review_menu.addAction("简化轮廓…", self._choose_review_simplify)
        self.clip_action = self.review_menu.addAction("裁到有效分析区", self._clip_review_grain)
        self.review_menu.aboutToShow.connect(self._sync_review_edit_menu)
        self.review_button.setMenu(self.review_menu)
        layout.addWidget(self.review_button)

    def _review_grain(self):
        if self.project is not None:
            return next((g for g in self.project.grains if g.id == self.selection), None)
        return None

    def _sync_review_edit_menu(self):
        grain = self._review_grain()
        multiple = len(self._selected_review_ids()) > 1
        for action in self.review_menu.actions():
            action.setEnabled(not multiple or action.text().startswith(("设置颗粒类别", "合并颗粒", "将所选设为晶形组")))
        if multiple:
            return
        self.remove_hole_action.setEnabled(bool(grain and any(p.holes for p in grain.polygon.parts)))
        self.ungroup_action.setEnabled(bool(grain and grain.polygon.islands))
        self.clip_action.setEnabled(bool(grain and self.project.roi))

    def _configure_review_cut(self):
        if self._review_grain() is None:
            return
        dialog, form = self._form("分离带宽度")
        width = QDoubleSpinBox(minimum=0.5, maximum=200.0, value=2.0, singleStep=0.5)
        width.setSuffix(" px")
        form.addRow("总宽度", width)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self._start_review_cut(gap=width.value())

    def _choose_rule_split(self):
        from .outline_preview import RuleDialog

        grain = self._review_grain()
        if not grain:
            return
        if len(self._selected_review_ids()) > 1:
            self.notice("请单选需要按规则细分的颗粒。")
            return
        dialog = RuleDialog(self, grain)
        if dialog.exec() == QDialog.DialogCode.Accepted and dialog.items:
            detail = dialog.description()
            self._replace_review_grains(
                grain, {grain.id}, [polygon for _, polygon in dialog.items],
                f"{grain.id} 规则细分为 {len(dialog.items)} 颗 · {detail} · 请逐颗复核。",
                annotation=f"{grain.id} 规则细分 · {detail}",
            )
        dialog.deleteLater()

    def _start_review_cut(self, *, gap=0):
        if self._review_grain() is not None:
            self._show_annotations()
            self._review_cut_gap = gap
            self.canvas.set_mode("review_cut")
            mode = f"切线两侧合计移除 {gap:g} px 宽的分离带。" if gap else "细分保留原颗粒的全部像素。"
            self.mode_hint.setText(f"点选两端确定切线。{mode}")

    def _apply_review_cut(self, points):
        from .review_geometry import pixel_area, split_grain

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
        scope = getattr(self, "_review_scope_ids", None)
        selected = set(self._selected_review_ids()) - {grain.id}
        partners = [g for g in self.project.grains if g.id in selected]
        ordered = sorted(
            ((_distance(bounds, g.polygon), g) for g in self.project.grains
             if g.id != grain.id and (scope is None or g.id in scope)),
            key=lambda pair: (pair[0], pair[1].id),
        )
        if not ordered:
            self.notice("当前复核范围中没有可合并的其他颗粒。跨区合并请先切回全图。")
            return
        dialog, form = self._form(f"合并颗粒 {grain.id}")
        targets = QComboBox()
        if partners:
            form.addRow(QLabel(f"已选择 {len(partners)+1} 颗。合并为一个编号，按一颗测量。"))
        else:
            for distance, candidate in ordered:
                targets.addItem(f"{candidate.id} · {candidate.category} · 外框间距 {distance:.1f} px", candidate.id)
            form.addRow("另一颗", targets)
        gap = QSpinBox(minimum=0, maximum=50, value=0)
        gap.setSpecialValueText("保留间隙（推荐）")
        gap.setToolTip("设为 0 可跨任意距离合并，不填补空白。正数会尝试添加桥接像素。")
        form.addRow("桥接上限（px）", gap)
        form.addRow(QLabel("保留间隙时只计实际片段面积。轴长按全部片段的空间分布估算。"
                           "设为正数会填入桥接像素。", wordWrap=True))
        form.addRow(QLabel(f"沿用主颗粒 {grain.id} 的类别「{grain.category}」。", wordWrap=True,
                           textFormat=Qt.TextFormat.PlainText))
        if dialog.exec() == QDialog.DialogCode.Accepted:
            if not partners:
                partners = [next(g for g in self.project.grains if g.id == targets.currentData())]
            self._apply_review_merge(grain, *partners, max_gap=gap.value())

    def _apply_review_merge(self, grain, *partners, max_gap=0):
        from .review_geometry import merge_grains

        selected = {grain.id, *(g.id for g in partners)}
        scope = getattr(self, "_review_scope_ids", None)
        if scope is not None and not selected.issubset(scope):
            self.notice("跨区合并请先切回全图。")
            return
        try:
            polygon = merge_grains(
                (g.polygon for g in (grain, *partners)), self.photo.width, self.photo.height,
                max_gap=max_gap, roi=self.project.roi, allow_disjoint=True,
                exclude=(g.polygon for g in self.project.grains if max_gap and g.id not in selected),
            )
        except (ValueError, RuntimeError) as error:
            self.fail("未能合并颗粒", error)
            return
        self._replace_review_grains(
            grain, selected, (polygon,), f"已合并为 {grain.id} · {len(polygon.parts)} 个片段，按一颗测量，待复核。",
        )

    def _unmerge_parts(self):
        grain = self._review_grain()
        if grain and grain.polygon.islands:
            self._replace_review_grains(grain, {grain.id}, grain.polygon.parts, f"已拆开 {grain.id} 的各个片段。")

    def _start_review_hole(self):
        if self._review_grain() is not None:
            self._show_annotations()
            self.canvas.set_mode("review_hole")
            self.mode_hint.setText("点击描绘颗粒内部孔洞，双击或按 Enter 闭合。")

    def _apply_review_hole(self, points):
        from .review_geometry import add_hole

        grain = self._review_grain()
        if grain is None:
            self.set_mode("select")
            return
        try:
            polygon = add_hole(grain.polygon, points, self.photo.width, self.photo.height)
        except (ValueError, RuntimeError) as error:
            self.fail("无法添加孔洞", error)
            return
        self._replace_review_grains(grain, {grain.id}, (polygon,), f"{grain.id} 已添加孔洞，等待复核。")

    def _choose_remove_hole(self):
        grain = self._review_grain()
        if not grain:
            return
        holes = [hole for p in grain.polygon.parts for hole in p.holes]
        if not holes:
            return
        dialog, form = self._form(f"填回 {grain.id} 内部孔洞")
        choices = QComboBox()
        for index, ring in enumerate(holes):
            x, y = zip(*ring)
            choices.addItem(f"孔洞 {index + 1}  ·  左上角 ({min(x):.1f}, {min(y):.1f})", index)
        form.addRow("孔洞", choices)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self._apply_remove_hole(grain, choices.currentData())

    def _apply_remove_hole(self, grain, index):
        from .review_geometry import remove_hole

        polygon = remove_hole(grain.polygon, index)
        self._replace_review_grains(grain, {grain.id}, (polygon,), f"{grain.id} 已填回孔洞，等待复核。")

    def _choose_review_simplify(self):
        grain = self._review_grain()
        if grain is None:
            return
        dialog, form = self._form(f"简化 {grain.id} 的轮廓")
        tolerance = QDoubleSpinBox(minimum=0.05, maximum=25.0, value=0.7, singleStep=0.1)
        tolerance.setSuffix(" px")
        form.addRow("顶点偏差容差", tolerance)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self._apply_review_simplify(grain, tolerance.value())

    def _apply_review_simplify(self, grain, tolerance):
        from .review_geometry import simplify_polygon

        try:
            polygon = simplify_polygon(grain.polygon, self.photo.width, self.photo.height, tolerance=tolerance)
        except (ValueError, RuntimeError) as error:
            self.fail("无法简化轮廓", error)
            return
        if polygon == grain.polygon:
            self.notice("该容差下没有可安全移除的顶点。")
            return
        before = sum(map(len, grain.polygon.rings))
        after = sum(map(len, polygon.rings))
        self._replace_review_grains(grain, {grain.id}, (polygon,), f"{grain.id} 已从 {before} 个顶点简化到 {after} 个。")

    def _clip_review_grain(self):
        from .review_geometry import clip_polygon, pixel_area

        grain = self._review_grain()
        if grain is None or self.project.roi is None:
            return
        dimensions = self.photo.width, self.photo.height
        try:
            polygons = clip_polygon(grain.polygon, self.project.roi, *dimensions)
        except (ValueError, RuntimeError) as error:
            self.fail("无法裁切轮廓", error)
            return
        if not polygons:
            self.notice("该轮廓与有效分析区无交集，原轮廓已保留。")
            return
        before = pixel_area(grain.polygon, *dimensions)
        after = sum(pixel_area(polygon, *dimensions) for polygon in polygons)
        if before == after:
            self.notice("该轮廓全部位于有效分析区内。")
            return
        if grain.polygon.islands:
            polygons = (Polygon.from_parts(polygons),)
        self._replace_review_grains(
            grain, {grain.id}, polygons, f"{grain.id} 已裁成 {len(polygons)} 个待复核轮廓，保留 {after} px²。",
        )

    def _replace_review_grains(self, lead, removed_ids, polygons, message, *, annotation=""):
        self._record_revision(message)
        project = self.project
        partners = [grain for grain in project.grains if grain.id != lead.id and grain.id in removed_ids]
        notes = [lead.review_note, *(f"{grain.id} · {grain.review_note}" for grain in partners if grain.review_note),
                 annotation]
        merged = replace(
            lead, polygon=polygons[0], confirmed=False,
            review_flagged=lead.review_flagged or any(grain.review_flagged for grain in partners),
            review_note="\n".join(filter(None, notes)),
        )
        project.grains = [
            merged if grain.id == lead.id else grain
            for grain in project.grains if grain.id == lead.id or grain.id not in removed_ids
        ]
        children = [project.add_grain(polygon, confirmed=False, category=lead.category, review_note=annotation).id
                    for polygon in polygons[1:]]
        if children and project.options.groups:
            from .shape_groups import update_manual_groups
            update_manual_groups(project, parent=lead.id, children=children)
        self.selection = lead.id
        self._select_review_row(lead.id)
        self.set_mode("select")
        self._refresh_annotations()
        self.notice(message)
