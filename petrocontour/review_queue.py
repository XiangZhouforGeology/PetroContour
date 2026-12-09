"""Particle table views that leave the original image annotations intact."""

import math

from PySide6.QtCore import QLocale, QSignalBlocker, Qt
from PySide6.QtGui import QDoubleValidator
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QLabel, QLineEdit, QTableWidgetItem


class ReviewQueueMixin:
    def _build_review_controls(self, layout, display, status_labels):
        self._review_display = display
        self._review_status_labels = status_labels
        self._review_rows_by_id = {}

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
        status = self.review_status.currentData()
        query = self.review_search.text().strip().casefold()
        filtered = [m for m in measurements
                    if (status is None or m.status == status) and query in m.grain_id.casefold()]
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

    def _render_review_rows(self):
        unit = self.analysis.summary.unit if self.analysis else None
        self._review_sync_area_unit(unit)
        measurements = self._review_measurements()
        if unit:
            headers = ["编号", "状态", f"面积 {unit}²", f"等效径 {unit}"]
        else:
            headers = ["编号", "状态", "面积", "等效径"]
        table = self.grain_table
        self._review_rows_by_id = {m.grain_id: row for row, m in enumerate(measurements)}
        with QSignalBlocker(table):
            table.setHorizontalHeaderLabels(headers)
            table.clearSelection()
            table.setRowCount(len(measurements))
            for row, measurement in enumerate(measurements):
                values = (
                    measurement.grain_id,
                    self._review_status_labels.get(measurement.status, measurement.status),
                    self._review_display(measurement.area),
                    self._review_display(measurement.equivalent_diameter),
                )
                for column, value in enumerate(values):
                    item = QTableWidgetItem(value)
                    item.setToolTip(value)
                    item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                    table.setItem(row, column, item)
            selected_row = self._review_rows_by_id.get(self.selection)
            if selected_row is not None:
                table.selectRow(selected_row)

    def _select_review_row(self, grain_id):
        table = self.grain_table
        with QSignalBlocker(table):
            table.clearSelection()
            row = self._review_rows_by_id.get(grain_id)
            if row is not None:
                table.selectRow(row)
                table.scrollToItem(table.item(row, 0))

    def _review_focus_id(self):
        rows = self.grain_table.selectionModel().selectedRows()
        if rows:
            return self.grain_table.item(rows[0].row(), 0).text()
        return None
