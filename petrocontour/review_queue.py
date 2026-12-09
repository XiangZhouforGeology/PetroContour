"""Particle table views that leave the original image annotations intact."""

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QLineEdit, QTableWidgetItem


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

    def _review_measurements(self):
        measurements = self.analysis.measurements if self.analysis else ()
        status = self.review_status.currentData()
        query = self.review_search.text().strip().casefold()
        return [m for m in measurements
                if (status is None or m.status == status) and query in m.grain_id.casefold()]

    def _render_review_rows(self):
        measurements = self._review_measurements()
        if self.analysis:
            unit = self.analysis.summary.unit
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
