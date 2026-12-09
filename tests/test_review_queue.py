from dataclasses import dataclass, replace
from types import SimpleNamespace

import pytest
from PySide6.QtWidgets import QApplication, QTableWidget, QVBoxLayout, QWidget

from petrocontour.core import Measurement
from petrocontour.review_queue import ReviewQueueMixin


@dataclass(frozen=True)
class QueueGrain:
    id: str
    confirmed: bool


class QueueHost(ReviewQueueMixin, QWidget):
    def __init__(self):
        super().__init__()
        self.selection = "G0100"
        self.analysis = SimpleNamespace(summary=SimpleNamespace(unit="mm"), measurements=[
            Measurement("G0001", "pending"),
            Measurement("G0100", "complete", area=10.0, equivalent_diameter=5.0),
            Measurement("SLIDE-b", "edge", area=2.0, equivalent_diameter=2.0),
            Measurement("G0020", "pending"),
        ])
        self._base_measurements = {m.grain_id: m for m in self.analysis.measurements}
        self.project = SimpleNamespace(grains=[
            QueueGrain(m.grain_id, m.status != "pending") for m in self.analysis.measurements
        ])
        self.history = []
        self.update_timer = SimpleNamespace(stop=lambda: None)
        self.message = ""
        layout = QVBoxLayout(self)
        self.grain_table = QTableWidget(0, 4, self)
        self.grain_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.grain_table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self._build_review_controls(layout, lambda value: "—" if value is None else str(value),
                                    {"pending": "待复核", "complete": "完整", "edge": "触边"})
        layout.addWidget(self.grain_table)
        self.grain_table.itemSelectionChanged.connect(self._table_selection)
        self._render_table()

    def _render_table(self):
        self._render_review_rows()

    def _table_selection(self):
        self.selection = self._review_focus_id()

    def _select(self, grain_id):
        self.selection = grain_id
        self._select_review_row(grain_id)

    def confirm_selected(self):
        self.project.grains = [replace(grain, confirmed=True) if grain.id == self.selection else grain
                               for grain in self.project.grains]

    def recalculate(self):
        measurements = []
        for grain in self.project.grains:
            measurement = self._base_measurements[grain.id]
            status = "pending" if not grain.confirmed else ("complete" if measurement.status == "pending" else measurement.status)
            measurements.append(replace(measurement, status=status))
        self.analysis.measurements = measurements
        self._render_table()

    def _record_revision(self):
        self.history.append(self.project.grains.copy())

    def _refresh_annotations(self):
        if self.selection not in {grain.id for grain in self.project.grains}:
            self.selection = None

    def undo(self):
        self.project.grains = self.history.pop()
        self._refresh_annotations()
        self.recalculate()

    def notice(self, text):
        self.message = text

    def displayed_ids(self):
        return [self.grain_table.item(row, 0).text() for row in range(self.grain_table.rowCount())]


@pytest.fixture
def queue(monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication([])
    host = QueueHost()
    yield host
    host.close()
    host.deleteLater()
    app.processEvents()


def test_status_filter_keeps_current_annotation_and_recovers_row(queue):
    queue.review_status.setCurrentIndex(queue.review_status.findData("pending"))
    assert queue.displayed_ids() == ["G0001", "G0020"]
    assert queue.selection == "G0100"
    assert queue._review_focus_id() is None
    queue.review_status.setCurrentIndex(0)
    assert queue._review_focus_id() == "G0100"


def test_case_insensitive_id_search_combines_with_status(queue):
    queue.review_search.setText("  slide-B ")
    assert queue.displayed_ids() == ["SLIDE-b"]
    queue._select("SLIDE-b")
    assert queue._review_focus_id() == "SLIDE-b"
    queue.review_status.setCurrentIndex(queue.review_status.findData("complete"))
    assert queue.displayed_ids() == []
    assert queue.selection == "SLIDE-b"


def test_numeric_sort_puts_missing_measurements_last_in_both_directions(queue):
    queue.review_order.setCurrentIndex(1)
    assert queue.displayed_ids() == ["SLIDE-b", "G0100", "G0001", "G0020"]
    queue.review_order.setCurrentIndex(2)
    assert queue.displayed_ids() == ["G0100", "SLIDE-b", "G0001", "G0020"]


def test_area_bounds_are_inclusive_and_follow_the_current_analysis_unit(queue):
    assert queue.review_area_label.text() == "面积 mm²"
    queue.review_area_min.setText("2")
    queue.review_area_max.setText("2")
    assert queue.displayed_ids() == ["SLIDE-b"]
    queue.review_area_min.setText("3")
    assert queue.displayed_ids() == []
    queue.analysis.summary.unit = "µm"
    queue._render_table()
    assert queue.review_area_label.text() == "面积 µm²"
    assert queue.review_area_min.text() == queue.review_area_max.text() == ""
    assert len(queue.displayed_ids()) == 4


def test_pending_navigation_respects_visible_queued_order(queue):
    queue.review_status.setCurrentIndex(queue.review_status.findData("pending"))
    queue.review_next.click()
    assert queue.selection == "G0001"
    assert not queue.review_previous.isEnabled()
    queue.review_next.click()
    assert queue.selection == "G0020"
    assert not queue.review_next.isEnabled()
    queue.review_previous.click()
    assert queue.selection == "G0001"


def test_confirm_advance_recovers_pending_queue_and_finishes_cleanly(queue):
    queue.review_status.setCurrentIndex(queue.review_status.findData("pending"))
    queue._select("G0001")
    queue.review_confirm_advance.click()
    assert queue.displayed_ids() == ["G0020"]
    assert queue.selection == "G0020"
    queue.review_confirm_advance.click()
    assert queue.displayed_ids() == []
    assert "没有更多" in queue.message
    assert not queue.review_confirm_advance.isEnabled()


def test_select_visible_then_batch_confirm_as_one_undo(queue):
    queue.review_status.setCurrentIndex(queue.review_status.findData("pending"))
    queue.review_select_visible.click()
    assert set(queue._selected_review_ids()) == {"G0001", "G0020"}
    queue.review_batch_confirm.click()
    assert all(grain.confirmed for grain in queue.project.grains)
    assert len(queue.history) == 1
    queue.undo()
    assert {grain.id for grain in queue.project.grains if not grain.confirmed} == {"G0001", "G0020"}


def test_batch_delete_excludes_hidden_selection_and_undo_restores_all(queue):
    queue.review_select_visible.click()
    queue.review_status.setCurrentIndex(queue.review_status.findData("pending"))
    assert set(queue._selected_review_ids()) == {"G0001", "G0020"}
    queue.review_batch_delete.click()
    assert [grain.id for grain in queue.project.grains] == ["G0100", "SLIDE-b"]
    assert len(queue.history) == 1
    queue.undo()
    assert queue.displayed_ids() == ["G0001", "G0020"]


def test_requeue_moves_only_selected_confirmed_and_is_undoable(queue):
    queue.review_status.setCurrentIndex(queue.review_status.findData("complete"))
    queue.review_select_visible.click()
    queue.review_requeue.click()
    assert queue.displayed_ids() == []
    assert {grain.id for grain in queue.project.grains if grain.confirmed} == {"SLIDE-b"}
    assert len(queue.history) == 1
    queue.undo()
    assert queue.displayed_ids() == ["G0100"]


def test_queue_counts_follow_filter_and_review_edits(queue):
    assert queue.review_progress.value() == 2
    assert queue.review_progress.maximum() == 4
    assert queue.review_counts.text() == "可见 4 / 4 · 待复核 2"
    queue.review_status.setCurrentIndex(queue.review_status.findData("pending"))
    assert queue.review_counts.text() == "可见 2 / 4 · 待复核 2"
    queue.review_select_visible.click()
    queue.review_batch_confirm.click()
    assert queue.review_progress.value() == 4
    assert queue.review_counts.text() == "可见 0 / 4 · 待复核 0"
