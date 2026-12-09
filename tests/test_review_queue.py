from types import SimpleNamespace

import pytest
from PySide6.QtWidgets import QApplication, QTableWidget, QVBoxLayout, QWidget

from petrocontour.core import Measurement
from petrocontour.review_queue import ReviewQueueMixin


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
