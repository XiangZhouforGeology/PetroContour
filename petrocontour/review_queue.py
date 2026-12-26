"""Particle table views that leave the original image annotations intact."""

from bisect import bisect_left, bisect_right, insort
from collections.abc import Mapping
from dataclasses import dataclass, replace
import math

from PySide6.QtCore import (
    QAbstractTableModel, QItemSelection, QItemSelectionModel, QLocale, QModelIndex, QSignalBlocker, Qt,
)
from PySide6.QtGui import QDoubleValidator
from PySide6.QtWidgets import (
    QComboBox, QHBoxLayout, QLabel, QLineEdit, QProgressBar, QPushButton,
)

from .core import Analysis, analyze
from .progress import report


@dataclass
class PreparedReview:
    measured: Analysis
    confirmed: Analysis
    rows: list
    pending: list
    diameters: list | None


class _PendingRows(Mapping):
    """Keep original ranks and the sorted ranks removed from a pending-only view."""

    def __init__(self, rows):
        self.original = {m.grain_id: i for i, m in enumerate(rows)}
        self.removed = []

    def __len__(self):
        return len(self.original)

    def __iter__(self):
        return iter(self.original)

    def __getitem__(self, key):
        pos = self.original[key]
        return pos - bisect_left(self.removed, pos)

    def __contains__(self, key):
        return key in self.original

    def drop(self, key):
        insort(self.removed, self.original.pop(key))


def prepare_review(project, size, cache, measured):
    """Build table row references, confirmed counts and sorted histogram data off the GUI thread."""
    grains = project.grains
    if len(grains) < 512:
        return None
    report("准备复核队列")
    confirmed = (measured if all(g.confirmed for g in grains)
                 else analyze(*size, grains, project.roi, project.calibration, cache=cache))
    rows = [cache.pending_row(actual) if m.status == "pending" else m
            for m, actual in zip(confirmed.measurements, measured.measurements)]
    pending = [m.grain_id for m in rows if m.status == "pending"]
    diameters = sorted(m.equivalent_diameter for m in measured.measurements
                       if m.status == "complete" and m.equivalent_diameter is not None)
    return PreparedReview(measured, confirmed, rows, pending, diameters)


class ReviewModel(QAbstractTableModel):
    """Keep the measurement rows and format only the cells requested by Qt."""

    def __init__(self, table, display, statuses):
        super().__init__(table)
        self.display = display
        self.statuses = statuses
        self.headers = ("编号", "状态", "面积", "等效径")
        self.rows = ()

    def reset_rows(self, headers, rows):
        self.beginResetModel()
        self.headers, self.rows = headers, rows
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.headers)

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if role == Qt.ItemDataRole.DisplayRole and orientation == Qt.Orientation.Horizontal:
            return self.headers[section]
        return None

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        if role == Qt.ItemDataRole.TextAlignmentRole:
            return Qt.AlignmentFlag.AlignCenter
        if role not in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.ToolTipRole):
            return None
        m = self.rows[index.row()]
        column = index.column()
        if column == 0:
            return m.grain_id
        if column == 1:
            return self.statuses.get(m.status, m.status)
        return self.display(m.area if column == 2 else m.equivalent_diameter)


class ReviewQueueMixin:
    def _build_review_controls(self, layout, display, status_labels):
        self.grain_table.setModel(ReviewModel(self.grain_table, display, status_labels))
        # Only rows can be selected. Avoid asking the header to scan every
        # cell of every selected row to highlight whole columns on each paint.
        header = self.grain_table.horizontalHeader()
        header.setHighlightSections(False)
        header.setSelectionModel(QItemSelectionModel(self.grain_table.model(), header))
        self.grain_table.selectionModel().selectionChanged.connect(self._table_selection)
        self._review_rows_by_id = {}
        self._review_pending_ids = []
        self._review_selection_project = None

        filters = QHBoxLayout()
        self.review_status = QComboBox(self)
        self.review_status.setAccessibleName("按状态筛选颗粒")
        self.review_status.addItem("全部状态", None)
        for status, label in status_labels.items():
            self.review_status.addItem(label, status)
        self.review_search = QLineEdit(self, placeholderText="搜索编号")
        self.review_search.setAccessibleName("搜索颗粒编号")
        filters.addWidget(self.review_status)
        filters.addWidget(self.review_search, 1)
        self.queue_options = QPushButton("排序与批量", self, checkable=True)
        self.queue_options.setToolTip("显示或收起排序、面积范围与批量操作。收起后仍保留筛选条件。")
        self.queue_options.setAccessibleName("排序、面积筛选和批量操作")
        filters.addWidget(self.queue_options)
        layout.addLayout(filters)
        self.review_status.currentIndexChanged.connect(self._render_table)
        self.review_search.textChanged.connect(self._render_table)

        self._review_area_context = None
        self.review_order = QComboBox(self)
        self.review_order.setAccessibleName("颗粒数值排序")
        for label, order in (
            ("默认顺序", None), ("面积从小到大", ("area", False)), ("面积从大到小", ("area", True)),
            ("等效径从小到大", ("equivalent_diameter", False)),
            ("等效径从大到小", ("equivalent_diameter", True)),
        ):
            self.review_order.addItem(label, order)
        self.review_order.currentIndexChanged.connect(self._render_table)
        layout.addWidget(self.review_order)

        limits = QHBoxLayout()
        self.review_area_label = QLabel("面积", self)
        limits.addWidget(self.review_area_label)
        self.review_area_min = self._review_area_field("下限")
        self.review_area_max = self._review_area_field("上限")
        limits.addWidget(self.review_area_min, 1)
        limits.addWidget(self.review_area_max, 1)
        layout.addLayout(limits)

        navigation = QHBoxLayout()
        self.review_previous = QPushButton("上一个待复核", self)
        self.review_next = QPushButton("下一个待复核", self)
        self.review_confirm_advance = QPushButton("确认并继续", self)
        for widget in (self.review_previous, self.review_next, self.review_confirm_advance):
            widget.setEnabled(False)
            navigation.addWidget(widget)
        self.review_previous.clicked.connect(lambda: self._navigate_pending(-1))
        self.review_next.clicked.connect(lambda: self._navigate_pending(1))
        self.review_confirm_advance.clicked.connect(self._confirm_and_advance)
        layout.addLayout(navigation)

        batch = QHBoxLayout()
        self.review_select_visible = QPushButton("全选筛选结果", self)
        self.review_batch_confirm = QPushButton("批量确认", self)
        self.review_batch_delete = QPushButton("批量删除", self)
        for widget in (self.review_select_visible, self.review_batch_confirm, self.review_batch_delete):
            widget.setEnabled(False)
            batch.addWidget(widget)
        batch.addStretch(1)
        self.grain_table.setSelectionMode(self.grain_table.SelectionMode.ExtendedSelection)
        self.review_select_visible.clicked.connect(self.grain_table.selectAll)
        self.review_batch_confirm.clicked.connect(self._batch_confirm_review_rows)
        self.review_batch_delete.clicked.connect(self._batch_delete_review_rows)
        layout.addLayout(batch)

        progress = QHBoxLayout()
        self.review_requeue = QPushButton("移回待复核", self)
        self.review_requeue.setEnabled(False)
        self.review_requeue.clicked.connect(self._requeue_selected_review_rows)
        self.review_progress = QProgressBar(self)
        self.review_progress.setAccessibleName("颗粒复核进度")
        self.review_progress.setRange(0, 1)
        self.review_progress.setValue(0)
        self.review_progress.setFormat("暂无颗粒")
        progress.addWidget(self.review_requeue)
        progress.addWidget(self.review_progress, 1)
        layout.addLayout(progress)
        self.review_counts = QLabel("可见 0 / 0 · 待复核 0", self)
        self.review_counts.setAccessibleName("可见与待复核颗粒数")
        layout.addWidget(self.review_counts)
        self.queue_options.toggled.connect(self._show_queue_options)
        self._queue_expanded = None
        self.queue_options.clicked.connect(self._remember_queue_options)
        self._fit_queue_options()

    def _show_queue_options(self, show):
        for widget in (self.review_order, self.review_area_label, self.review_area_min, self.review_area_max,
                       self.review_select_visible, self.review_batch_confirm, self.review_batch_delete,
                       self.review_requeue, self.review_progress):
            widget.setVisible(show)

    def _remember_queue_options(self, checked):
        self._queue_expanded = checked

    def _fit_queue_options(self):
        if self._queue_expanded is None:
            expanded = self.height() >= 760
            self.queue_options.setChecked(expanded)
            self._show_queue_options(expanded)

    def _review_area_field(self, name):
        widget = QLineEdit(self, placeholderText=name)
        widget.setAccessibleName(f"面积{name}")
        widget.setToolTip("包含边界值。无已测面积的颗粒不参与此筛选。")
        validator = QDoubleValidator(0, 1e300, 12, widget)
        locale = QLocale.c()
        locale.setNumberOptions(QLocale.NumberOption.RejectGroupSeparator)
        validator.setLocale(locale)
        widget.setValidator(validator)
        widget.textChanged.connect(self._render_table)
        return widget

    def _review_sync_area_unit(self, unit):
        context = id(getattr(self, "project", None)), unit
        if self._review_area_context is not None and self._review_area_context != context:
            with QSignalBlocker(self.review_area_min), QSignalBlocker(self.review_area_max):
                self.review_area_min.clear()
                self.review_area_max.clear()
        self._review_area_context = context
        self.review_area_label.setText(f"面积 {unit}²" if unit else "面积")

    def _review_area_bounds(self):
        lower, upper = self.review_area_min, self.review_area_max
        if not (lower.text() or upper.text()):
            return None, None
        entries = (lower, upper)
        valid = all(not field.text() or field.hasAcceptableInput() for field in entries)
        if valid:
            low = float(lower.text()) if lower.text() else 0.0
            high = float(upper.text()) if upper.text() else math.inf
            if low <= high:
                return (low, high), None
        return None, "面积下限应小于或等于上限。"

    def _review_measurements(self):
        measurements = self.analysis.measurements if self.analysis else ()
        scope = getattr(self, "_review_scope_ids", None)
        if scope is not None and measurements and hasattr(self, "_review_positions") and self._measured:
            local = []
            for key in self._area_groups[self.project.review_areas.active]:
                i = self._review_positions[key]
                if i >= len(measurements) or measurements[i].grain_id != key:
                    continue  # Geometry has changed, the deferred measurement is still pending.
                m = measurements[i]
                local.append(self._review_cache.pending_row(self._measured.measurements[i])
                             if m.status == "pending" else m)
            measurements = local
        elif getattr(self, "_measured", None) and self._measured is not self.analysis:
            measurements = [self._review_cache.pending_row(actual) if entry.status == "pending" else entry
                            for entry, actual in zip(measurements, self._measured.measurements)
                            if scope is None or entry.grain_id in scope]
        elif scope is not None:
            measurements = [m for m in measurements if m.grain_id in scope]
        status = self.review_status.currentData()
        query = self.review_search.text().strip().casefold()
        flag_action = getattr(self, "review_flag_filter", None)
        note_action = getattr(self, "review_note_search", None)
        flagged_only = flag_action is not None and flag_action.isChecked()
        search_notes = note_action is not None and note_action.isChecked()
        details = self.project.grains if (flagged_only or search_notes) and self.project else ()
        flagged_ids = {grain.id for grain in details if grain.review_flagged} if flagged_only else set()
        note_ids = {grain.id for grain in details if query in grain.review_note.casefold()} if search_notes else set()
        filtered = [m for m in measurements
                    if (status is None or m.status == status)
                    and (not flagged_only or m.grain_id in flagged_ids)
                    and (not query or query in m.grain_id.casefold() or m.grain_id in note_ids)]
        bounds, error = self._review_area_bounds()
        self.review_area_label.setToolTip(error or "当前分析单位。")
        if error:
            self.review_area_label.setText("面积范围无效")
            return []
        if bounds:
            low, high = bounds
            filtered = [m for m in filtered if m.area is not None and low <= m.area <= high]
        order = self.review_order.currentData()
        if order is None:
            return filtered
        field, descending = order
        measured = [m for m in filtered if getattr(m, field) is not None]
        missing = [m for m in filtered if getattr(m, field) is None]
        return sorted(measured, key=lambda m: getattr(m, field), reverse=descending) + missing

    def _whole_queue(self):
        return not (self._review_scope_ids is not None or self.review_status.currentData()
                    or self.review_order.currentData() or self.review_area_min.text()
                    or self.review_area_max.text() or self.review_search.text()
                    or self.review_flag_filter.isChecked())

    def _render_review_rows(self, *, prepared=None):
        unit = self.analysis.summary.unit if self.analysis else None
        self._review_sync_area_unit(unit)
        if prepared and not self._whole_queue():
            prepared = None
        measurements = prepared.rows if prepared else self._review_measurements()
        if unit:
            headers = ["编号", "状态", f"面积 {unit}²", f"等效径 {unit}"]
        else:
            headers = ["编号", "状态", "面积", "等效径"]
        table = self.grain_table
        project = getattr(self, "project", None)
        selected_ids = set(self._selected_review_ids()) if project is self._review_selection_project else set()
        self._review_selection_project = project
        if self.selection is not None:
            selected_ids.add(self.selection)
        if prepared:
            self._review_rows_by_id = self._review_positions
        elif self.review_status.currentData() == "pending":
            self._review_rows_by_id = _PendingRows(measurements)
        else:
            self._review_rows_by_id = {m.grain_id: row for row, m in enumerate(measurements)}
        self._review_pending_ids = prepared.pending if prepared else [
            m.grain_id for m in measurements if m.status == "pending"]
        selection = table.selectionModel()
        model = table.model()
        with QSignalBlocker(selection):
            model.reset_rows(headers, measurements)
            self._select_ranges(selected_ids)
            active_row = self._review_rows_by_id.get(self.selection)
            if active_row is not None:
                selection.setCurrentIndex(model.index(active_row, 0), QItemSelectionModel.SelectionFlag.NoUpdate)
        self._sync_review_progress()
        self._sync_pending_controls(self.selection)

    def _splice_review_rows(self, old, new, rank, updated):
        """When the table follows drawing order, splice the same rows as the analysis."""
        if self._review_rows_by_id is not rank or not self._whole_queue():
            return None
        rows = self.grain_table.model().rows.copy()
        pending = self._review_pending_ids.copy()
        for key in reversed(old):
            i = rank[key]
            if rows.pop(i).status == "pending":
                pending.pop(bisect_left(pending, i, key=rank.__getitem__))
        for key in new:
            i = updated[key]
            m = self.analysis.measurements[i]
            if m.status == "pending":
                pending.insert(bisect_left(pending, i, key=updated.__getitem__), key)
                m = self._review_cache.pending_row(self._measured.measurements[i])
            rows.insert(i, m)
        return PreparedReview(self._measured, self.analysis, rows, pending, None)

    def _patch_review_row(self, position, *, same_geometry=False):
        """Keep selection, scroll and table model intact for a one-row change."""
        m = self.analysis.measurements[position]
        key = m.grain_id
        row = self._review_rows_by_id.get(key)
        status = self.review_status.currentData()
        if (status == "pending" and m.status != "pending" and row is not None
                and isinstance(self._review_rows_by_id, _PendingRows)):
            # All visible rows are pending, including when ordered by size.
            # Removing the confirmed row leaves every other filter key valid.
            table = self.grain_table
            model = table.model()
            with QSignalBlocker(table.selectionModel()):
                model.beginRemoveRows(QModelIndex(), row, row)
                model.rows.pop(row)
                self._review_pending_ids.pop(row)
                self._review_rows_by_id.drop(key)
                model.endRemoveRows()
            self._sync_review_progress()
            self._sync_pending_controls(self.selection)
            return
        if (status is not None or (not same_geometry and (self.review_order.currentData() is not None
                or self.review_area_min.text() or self.review_area_max.text()))):
            # Numeric sorting or a filter can move, hide or reveal this row.
            self._render_review_rows()
            return
        if row is not None:
            model = self.grain_table.model()
            pending = m.status == "pending"
            if (model.rows[row].status == "pending") != pending:
                ids = self._review_pending_ids
                i = bisect_left(ids, row, key=self._review_rows_by_id.__getitem__)
                if pending:
                    ids.insert(i, key)
                else:
                    ids.pop(i)
            model.rows[row] = self._review_cache.pending_row(self._measured.measurements[position]) if pending else m
            model.dataChanged.emit(model.index(row, 0), model.index(row, model.columnCount()-1))
        self._sync_review_progress()
        self._sync_pending_controls(self.selection)

    def _select_ranges(self, keys):
        model = self.grain_table.model()
        if (isinstance(keys, set) and keys and len(keys) == len(self._review_rows_by_id)
                and keys == self._review_rows_by_id.keys()):
            self.grain_table.selectAll()
            return
        rows = sorted({self._review_rows_by_id[k] for k in keys if k in self._review_rows_by_id})
        if not rows:
            return
        indexes = QItemSelection()
        start = end = rows[0]
        for row in rows[1:]:
            if row != end+1:
                indexes.select(model.index(start, 0), model.index(end, model.columnCount()-1))
                start = row
            end = row
        indexes.select(model.index(start, 0), model.index(end, model.columnCount()-1))
        self.grain_table.selectionModel().select(indexes, QItemSelectionModel.SelectionFlag.Select)

    def _select_review_row(self, grain_id, others=()):
        table = self.grain_table
        with QSignalBlocker(table.selectionModel()):
            table.clearSelection()
            row = self._review_rows_by_id.get(grain_id)
            if row is not None:
                table.selectRow(row)
                table.scrollTo(table.model().index(row, 0))
            if others:
                self._select_ranges(others)
        table.viewport().update()
        self._sync_pending_controls(grain_id)

    def _review_focus_id(self):
        selected_ids = self._selected_review_ids()
        active = self.grain_table.currentIndex().siblingAtColumn(0).data()
        grain_id = active if active in selected_ids else next(iter(selected_ids), None)
        self._sync_pending_controls(grain_id)
        return grain_id

    def _selected_review_ids(self):
        table = self.grain_table
        model = table.model()
        ranges = table.selectionModel().selection()
        if all(part.left() == 0 and part.right() == model.columnCount()-1 for part in ranges):
            selected = [m.grain_id for part in ranges for m in model.rows[part.top():part.bottom()+1]]
        else:
            selected = [index.data() for index in table.selectionModel().selectedRows()]
        # Edits can change membership before the deferred table redraw runs.
        scope = getattr(self, "_review_scope_ids", None)
        return selected if scope is None else [key for key in selected if key in scope]

    def _pending_neighbour(self, anchor, direction):
        row = self._review_rows_by_id.get(anchor)
        ids = self._review_pending_ids
        if not ids:
            return None
        if row is None:
            return ids[0 if direction > 0 else -1]
        rank = self._review_rows_by_id.__getitem__
        i = bisect_right(ids, row, key=rank) if direction > 0 else bisect_left(ids, row, key=rank)-1
        return ids[i] if 0 <= i < len(ids) else None

    def _is_pending(self, key):
        row = self._review_rows_by_id.get(key)
        return row is not None and self.grain_table.model().rows[row].status == "pending"

    def _sync_pending_controls(self, grain_id):
        self.review_previous.setEnabled(self._pending_neighbour(grain_id, -1) is not None)
        self.review_next.setEnabled(self._pending_neighbour(grain_id, 1) is not None)
        self.review_confirm_advance.setEnabled(self._is_pending(grain_id))
        selected = self._selected_review_ids()
        all_visible = len(selected) == len(self._review_rows_by_id)
        self.review_select_visible.setEnabled(bool(self._review_rows_by_id))
        self.review_batch_confirm.setEnabled(bool(self._review_pending_ids) if all_visible
                                             else any(map(self._is_pending, selected)))
        self.review_batch_delete.setEnabled(bool(selected))
        if getattr(self, "_review_scope_ids", None) is not None:
            hidden = not self._review_pending_ids and bool(self._area_pending[self.project.review_areas.active])
            self.area_pending.setText("解除筛选" if hidden else "下一颗")
            self.area_pending.setToolTip("清除筛选并定位组内待复核颗粒" if hidden else "循环定位组内可见的待复核颗粒")
            self.area_pending.setEnabled(hidden or bool(self._review_pending_ids))
            self.area_confirm.setEnabled(self._is_pending(grain_id) and len(selected) == 1)
            self.area_select.setEnabled(bool(self._review_rows_by_id))
        self.review_requeue.setEnabled(len(self._review_pending_ids) < len(selected) if all_visible
                                       else any(not self._is_pending(key) for key in selected))

    def _sync_review_progress(self):
        grains = self.project.grains if self.project else ()
        scope = getattr(self, "_review_scope_ids", None)
        total = len(grains) if scope is None else len(scope)
        if scope is not None:
            confirmed = total - len(self._area_pending[self.project.review_areas.active])
        elif self.analysis and hasattr(self.analysis.summary, "pending_count"):
            confirmed = total - self.analysis.summary.pending_count
        else:
            confirmed = sum(grain.confirmed for grain in grains)
        # QProgressBar with %v forces a synchronous paint on every change.
        # Coalesce it with the new selection, table row and canvas viewport.
        bar = self.review_progress
        enabled = bar.updatesEnabled()
        if enabled:
            bar.setUpdatesEnabled(False)
        bar.setRange(0, max(1, total))
        bar.setValue(confirmed)
        bar.setFormat("已确认 %v / %m" if total else "暂无颗粒")
        if enabled:
            bar.setUpdatesEnabled(True)
        self.review_counts.setText(f"可见 {len(self._review_rows_by_id)} / {total} · 待复核 {total - confirmed}")
        advanced = self.review_order.currentData() or self.review_area_min.text() or self.review_area_max.text()
        self.queue_options.setText("排序与批量 •" if advanced else "排序与批量")

    def _select_pending_row(self, grain_id):
        # Route navigation through the same selection signal as a mouse or arrow key.
        row = self._review_rows_by_id[grain_id]
        flags = QItemSelectionModel.SelectionFlag
        index = self.grain_table.model().index(row, 0)
        self.grain_table.selectionModel().setCurrentIndex(index, flags.ClearAndSelect | flags.Rows)
        self.grain_table.scrollTo(index)

    def _navigate_pending(self, direction):
        grain_id = self._pending_neighbour(self.selection, direction)
        if grain_id is not None:
            self._select_pending_row(grain_id)

    def _confirm_and_advance(self):
        if getattr(self, "_review_scope_ids", None) is not None and not self.area_nav.isEnabled():
            return
        current = self.selection
        if not self._is_pending(current) or not self.project:
            return
        i = getattr(self, "_review_positions", {}).get(current)
        if i is not None and i < len(self.project.grains) and self.project.grains[i].id == current:
            if self.project.grains[i].confirmed:
                return
        elif not any(grain.id == current and not grain.confirmed for grain in self.project.grains):
            return
        following = self._pending_neighbour(current, 1) or self._pending_neighbour(None, 1)
        self._select_review_row(self.selection)
        if not self.confirm_selected():
            self.update_timer.stop()
            self.recalculate()
        if following != current and self._is_pending(following):
            self._select_pending_row(following)
            self.notice(f"{current} 已确认，已切换到 {following}。")
        else:
            self.notice(f"{current} 已确认，当前列表没有更多待复核颗粒。")

    def _apply_review_batch(self, grains, message):
        self._record_revision()
        self.project.grains = grains
        if not self._refresh_annotations():
            self.update_timer.stop()
            self.recalculate()
        self.notice(message)

    def _batch_confirm_review_rows(self):
        if not self.project:
            return
        selected = set(self._selected_review_ids())
        pending = {grain.id for grain in self.project.grains if grain.id in selected and not grain.confirmed}
        if pending:
            grains = [replace(grain, confirmed=True) if grain.id in pending else grain for grain in self.project.grains]
            self._apply_review_batch(grains, f"已确认 {len(pending)} 个颗粒。可撤销恢复。")

    def _batch_delete_review_rows(self):
        if not self.project:
            return
        selected = set(self._selected_review_ids())
        grains = [grain for grain in self.project.grains if grain.id not in selected]
        removed = len(self.project.grains) - len(grains)
        if removed:
            self._apply_review_batch(grains, f"已删除 {removed} 个颗粒。可撤销恢复。")

    def _requeue_selected_review_rows(self):
        if not self.project:
            return
        selected = set(self._selected_review_ids())
        accepted = {grain.id for grain in self.project.grains if grain.id in selected and grain.confirmed}
        if accepted:
            grains = [replace(grain, confirmed=False) if grain.id in accepted else grain for grain in self.project.grains]
            self._apply_review_batch(grains, f"已将 {len(accepted)} 个颗粒移回待复核。可撤销恢复。")
