"""User-defined spatial queues, separate from the analysis region and result options."""

from dataclasses import replace

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtGui import QShortcut
from PySide6.QtWidgets import (
    QComboBox, QDialog, QFrame, QHBoxLayout, QLineEdit, QMenu, QProgressBar,
    QPushButton, QSizePolicy, QVBoxLayout, QWidget,
)

from .guides import guide_button
from .review_areas import ReviewArea, ReviewAreas


class AreaReviewMixin:
    _review_scope_ids = None

    def _build_area_controls(self):
        self.area_bar = QFrame(objectName="areaBar")
        layout = QVBoxLayout(self.area_bar)
        layout.setContentsMargins(8, 4, 8, 4)
        layout.setSpacing(4)
        row = QHBoxLayout()
        row.setSpacing(4)
        layout.addLayout(row)

        def control(row, title, description, callback):
            button = QPushButton(title)
            button.setToolTip(description)
            button.clicked.connect(lambda: callback())
            row.addWidget(button)
            return button

        self.area_draw = control(row, "框选复核区  B", "拖出矩形，按颗粒外接框中心归组。分析范围不变。", self._begin_area)
        self.area_draw.setCheckable(True)
        self.tool_group.addButton(self.area_draw)
        QShortcut("B", self.area_bar, activated=self._begin_area)
        self.area_picker = QComboBox()
        self.area_picker.setAccessibleName("切换复核区")
        self.area_picker.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.area_picker.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.area_picker.setMinimumWidth(96)
        self.area_picker.activated.connect(lambda i: self._switch_area(self.area_picker.itemData(i)))
        row.addWidget(self.area_picker, 1)
        self.area_next = control(row, "下一块", "前往下一处仍有待复核颗粒的区域，最后检查未分区颗粒", self._next_area)
        more = QPushButton("管理")
        more.setToolTip("多边形分区、重画、命名、移除与定位图")
        row.addWidget(more)
        menu = QMenu(more)
        more.setMenu(menu)
        menu.addAction("沿多边形圈出复核区", lambda: self._begin_area("area_polygon"))
        self.area_rename = menu.addAction("给本区命名…", self._rename_area)
        self.area_redraw = menu.addAction("重画本区矩形", lambda: self._begin_area(redraw=True))
        self.area_retrace = menu.addAction("重画本区多边形", lambda: self._begin_area("area_polygon", redraw=True))
        self.area_remove = menu.addAction("移除本区（保留颗粒）", self._remove_area)
        menu.addSeparator()
        self.area_select = menu.addAction("全选组内可见颗粒", self.grain_table.selectAll)
        self.area_clear_filters = menu.addAction("清除组内筛选", self._clear_area_filters)
        self._review_toggle(menu, "放大时显示全图定位", self._toggle_locator)
        self._review_toggle(menu, "给组内已确认颗粒打勾", self._toggle_area_marks)
        row.addWidget(guide_button(self, "areas", "示例"))

        self.area_nav = QWidget()
        nav = QHBoxLayout(self.area_nav)
        nav.setContentsMargins(0, 0, 0, 0)
        nav.setSpacing(4)
        self.area_all = control(nav, "全图", "退出组内复核，查看所有轮廓和分区进度", lambda: self._switch_area(None))
        self.area_fit = control(nav, "定位本区", "回到当前复核区的完整视野", self._locate_area)
        self.area_progress = QProgressBar(objectName="areaProgress")
        self.area_progress.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.area_progress.setMinimumWidth(68)
        self.area_progress.setAccessibleName("组内确认进度")
        nav.addWidget(self.area_progress, 1)
        self.area_pending = control(nav, "下一颗", "循环定位组内可见的待复核颗粒", self._next_area_grain)
        self.area_confirm = control(nav, "确认并继续", "只确认当前一颗，然后定位组内下一颗待复核颗粒 · Ctrl+Enter",
                                    self._confirm_and_advance)
        self.area_confirm.setObjectName("primary")
        QShortcut("Ctrl+Return", self.area_nav, activated=self.area_confirm.click)
        QShortcut("Ctrl+Enter", self.area_nav, activated=self.area_confirm.click)
        layout.addWidget(self.area_nav)
        self.canvas.area_requested.connect(self._switch_area)
        self.canvas.mode_changed.connect(self._area_mode_changed)
        self.canvas.parentWidget().layout().insertWidget(1, self.area_bar)
        self.area_bar.hide()

    def _area_mode_changed(self, mode):
        # Ctrl+Enter must never confirm the previous selection while sketching a new boundary.
        self.area_nav.setEnabled(mode in ("select", "pan"))
        if mode not in ("area_box", "area_polygon") and self.area_draw.isChecked():
            self.tools["select"].setChecked(True)

    def _toggle_locator(self, enabled):
        self.canvas.show_locator = enabled
        self.canvas.update()

    def _toggle_area_marks(self, enabled):
        self.canvas.show_review_marks = enabled
        self.canvas.update()

    def _polygon_in_area(self, polygon):
        if self._review_scope_ids is None:
            return True
        x, y = zip(*polygon.exterior_points)
        center = (min(x) + max(x))/2, (min(y) + max(y))/2
        state = self.project.review_areas
        return bool(state.partition({0: center})[state.active])

    def _clear_area_filters(self):
        self._reset_filters()
        self._render_table()

    def _finish_area_updates(self):
        if self.update_timer.isActive():
            self.update_timer.stop()
            self.recalculate()

    def _begin_area(self, mode="area_box", *, redraw=False):
        self._finish_area_updates()
        self._show_annotations()
        self._redraw_area_key = self.project.review_areas.active if redraw else None
        self.area_draw.setChecked(True)
        self.canvas.begin_area(mode, redraw=redraw)
        self.mode_hint.setText(("重画本区" if redraw else "新建复核区") + " · 按外接框中心归组，重叠时先画的区优先。")

    def _accept_area(self, points):
        state = self.project.review_areas
        key = self._redraw_area_key or max((r.key for r in state.regions), default=0) + 1
        try:
            if self._redraw_area_key:
                regions = tuple(replace(r, points=points) if r.key == key else r for r in state.regions)
            else:
                regions = (*state.regions, ReviewArea(key, f"复核区 {key:02d}", points))
        except ValueError as error:
            self.notice(str(error))
            return
        updated = replace(state, regions=regions, active=key)
        groups = updated.partition(self.canvas.grain_centers())
        if not groups[key]:
            self.mode_hint.setText("框内没有可归入的颗粒中心。请重画，或按 Esc 取消。")
            self.notice("已归入更早分区的颗粒不重复计入。可在「全图」查看各区编号。")
            return
        self._change_area("重画复核区" if self._redraw_area_key else "新建复核区", updated, groups=groups)

    def _rename_area(self):
        state = self.project.review_areas
        current = next(r for r in state.regions if r.key == state.active)
        dialog, form = self._form("给复核区命名", "areas")
        name = QLineEdit(current.name, maxLength=32)
        name.selectAll()
        form.addRow("名称", name)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            value = name.text().strip()
            if value and value != current.name:
                regions = tuple(replace(r, name=value) if r == current else r for r in state.regions)
                self._change_area("复核区改名", replace(state, regions=regions), groups=self._area_groups, focus=False)
        dialog.deleteLater()

    def _remove_area(self):
        state = self.project.review_areas
        regions = tuple(r for r in state.regions if r.key != state.active)
        self._change_area("移除复核区", ReviewAreas(regions, None, state.positions if regions else ()))
        self.notice("已移除复核区，所有颗粒及确认记录均保留。可按 Ctrl+Z 撤销。")

    def _set_area_state(self, state):
        self.project.review_areas = state
        # Saved results include a project snapshot. Queue navigation has no effect on its measurements.
        if self._last_result:
            self._last_result.project.review_areas = state

    def _change_area(self, title, state, *, groups=None, focus=True):
        self._finish_area_updates()
        if title:
            self._record_revision(title, analysis_changed=False)
        elif self.project.review_areas.active != state.active:
            self.dirty = True
            self._title()
        self._set_area_state(state)
        self.set_mode("select")
        self._show_annotations()
        if focus:
            self.selection = None
            self._reset_filters()
        self._sync_area_scope(groups, resume=focus)
        self._render_table()
        if focus:
            self._locate_area()
            self.notice(self.area_picker.currentText() + " · 只切换复核范围，结果仍按工程设置计算。")

    def _switch_area(self, key):
        if key is not None and key not in self._area_groups:
            return
        self._change_area(None, replace(self.project.review_areas, active=key), groups=self._area_groups)

    def _locate_area(self):
        self._show_annotations()
        state = self.project.review_areas
        region = next((r for r in state.regions if r.key == state.active), None)
        if region:
            self.canvas.focus_polygon(region.points, padding=44)
        else:
            self.canvas.fit_image()

    def _remember_area_position(self):
        if self.selection and self._review_scope_ids is not None and self.selection in self._review_scope_ids:
            state = self.project.review_areas
            updated = state.remember(self.selection)
            if updated is not state:
                self._set_area_state(updated)
                if not self.dirty:
                    self.dirty = True
                    self._title()

    def _sync_area_scope(self, groups=None, *, resume=False):
        state = self.project.review_areas
        grains = self.project.grains
        self.area_bar.setVisible(bool(grains or state.regions))
        if groups is None:
            groups = state.partition(self.canvas.grain_centers()) if state.regions else {}
        self._area_groups = groups
        self._review_scope_ids = set(groups[state.active]) if state.active is not None else None
        if state.regions:
            positions = tuple((k, v) for k, v in state.positions if v in groups.get(k, ()))
            if positions != state.positions:
                state = replace(state, positions=positions)
                self._set_area_state(state)
        pending = {g.id for g in grains if not g.confirmed} if groups else set()
        self._area_pending = {k: [v for v in ids if v in pending] for k, ids in groups.items()}
        if state.active is not None:
            if self.selection and self.selection not in self._review_scope_ids:
                self.notice(f"{self.selection} 已移出当前复核区。可在全图查看新归属。")
                self.selection = None
            if resume:
                self.selection = dict(state.positions).get(state.active) or next(iter(self._area_pending[state.active]), None)
                if self.selection:
                    self._set_area_state(state.remember(self.selection))
        self.canvas.set_review_areas(
            [(r.key, r.points, len(groups[r.key]) - len(self._area_pending[r.key]), len(groups[r.key]))
             for r in state.regions], state.active, groups.get(state.active))
        self._render_area_controls()

    def _render_area_controls(self):
        state = self.project.review_areas
        active, groups = state.active, self._area_groups
        picker = self.area_picker
        names = {r.key: r.name for r in state.regions}
        with QSignalBlocker(picker):
            picker.clear()
            picker.addItem(f"全图  ·  {len(state.regions)} 区  ·  未分区 {len(groups[0])} 颗" if groups
                           else "全图  ·  框选一组颗粒逐区复核", None)
            for key, ids in groups.items():
                if key:
                    name = names[key] if names[key] == f"复核区 {key:02d}" else f"{key:02d}  {names[key]}"
                else:
                    name = "未分区"
                count = len(self._area_pending[key])
                progress = f"待核 {count} / {len(ids)}" if count else (f"已确认 {len(ids)}" if ids else "暂无颗粒")
                picker.addItem(f"{name}  ·  {progress}", key)
                picker.setItemData(picker.count()-1, picker.itemText(picker.count()-1), Qt.ItemDataRole.ToolTipRole)
            picker.setCurrentIndex(0 if active is None else picker.findData(active))
            picker.setToolTip(picker.currentText())
            picker.view().setMinimumWidth(min(440, max(215, picker.view().sizeHintForColumn(0) + 36)))
        self.area_next.setVisible(bool(groups))
        self.area_next.setEnabled(any(k != active and ids for k, ids in self._area_pending.items()))
        self.area_nav.setVisible(active is not None)
        for action in (self.area_rename, self.area_redraw, self.area_retrace, self.area_remove):
            action.setEnabled(bool(active))
        self.area_select.setEnabled(active is not None)
        self.area_clear_filters.setEnabled(active is not None)
        if active is not None:
            size, left = len(groups[active]), len(self._area_pending[active])
            self.area_progress.setRange(0, max(1, size))
            self.area_progress.setValue(size-left)
            self.area_progress.setFormat("已确认 %v / %m" if left else ("已全部确认" if size else "暂无颗粒"))
            self.area_progress.setToolTip(f"本组已确认 {size-left} 颗，待复核 {left} 颗。标记待跟进不会改变确认状态。")
            self.area_fit.setText("定位本区" if active else "适合窗口")

    def _next_area(self):
        self._finish_area_updates()
        current = self.project.review_areas.active
        keys = list(self._area_groups)
        start = keys.index(current) + 1 if current is not None else 0
        for key in keys[start:] + keys[:start]:
            if key != current and self._area_pending[key]:
                self._switch_area(key)
                return

    def _next_area_grain(self):
        self._finish_area_updates()
        if not self._review_pending_ids:
            self._clear_area_filters()
        target = self._pending_neighbour(self.selection, 1) or self._pending_neighbour(None, 1)
        if target:
            self._select_pending_row(target)
            self.canvas.fit_grains([target])
