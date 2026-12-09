import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PIL import Image
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
import pytest

from petrocontour.core import Photo, Polygon
from petrocontour.project import Project, load_project, save_project
from petrocontour.review_geometry import pixel_area
from petrocontour.ui import MainWindow


@pytest.fixture
def workbench(tmp_path):
    app = QApplication.instance() or QApplication([])
    window = MainWindow()
    photo = Photo(Image.new("RGB", (100, 80)), tmp_path / "thin-section.png", (100, 80), 1)
    project = Project(photo.path)
    window.show()
    window._activate(photo, project)
    app.processEvents()
    yield window, project
    window.dirty = False
    window.close()
    app.processEvents()


def rectangle(left, top, right, bottom):
    return Polygon(((left, top), (right, top), (right, bottom), (left, bottom)))


def test_split_from_canvas_and_merge_back_are_pending_and_undoable(workbench):
    window, project = workbench
    grain = project.add_grain(rectangle(30, 20, 70, 60))
    window._refresh_annotations()
    window._select(grain.id)
    window._start_review_cut()
    for point in ((50, 10), (50, 70)):
        QTest.mouseClick(window.canvas, Qt.MouseButton.LeftButton, pos=window.canvas._to_view(point).toPoint())
    assert len(project.grains) == 2
    assert not any(g.confirmed for g in project.grains)
    first, second = project.grains
    window._apply_review_merge(first, second)
    assert len(project.grains) == 1 and not project.grains[0].confirmed
    window.undo()
    assert project.grains == [first, second]
    window.undo()
    assert project.grains == [grain]


def test_split_band_then_merge_with_explicit_bridge_budget(workbench):
    window, project = workbench
    grain = project.add_grain(rectangle(30, 20, 70, 60))
    window._select(grain.id)
    window._start_review_cut(gap=3)
    window._apply_review_cut(((50, 10), (50, 70)))
    parts = tuple(project.grains)
    assert len(parts) == 2
    assert sum(pixel_area(g.polygon, 100, 80) for g in parts) == 37 * 40
    window._apply_review_merge(*parts, max_gap=3)
    assert len(project.grains) == 1
    assert pixel_area(project.grains[0].polygon, 100, 80) == 37 * 40 + 3


def test_draw_and_fill_hole_from_selected_grain(workbench):
    window, project = workbench
    grain = project.add_grain(rectangle(30, 20, 70, 60))
    window._select(grain.id)
    window._start_review_hole()
    for point in ((40, 30), (60, 30), (60, 45), (40, 45)):
        QTest.mouseClick(window.canvas, Qt.MouseButton.LeftButton, pos=window.canvas._to_view(point).toPoint())
    QTest.keyClick(window.canvas, Qt.Key.Key_Return)
    assert len(project.grains[0].polygon.holes) == 1
    assert pixel_area(project.grains[0].polygon, 100, 80) == 1300
    window._apply_remove_hole(project.grains[0], 0)
    assert project.grains[0].polygon == grain.polygon
    assert not project.grains[0].confirmed


def test_simplify_conserves_pixels_and_clip_keeps_roi_intersection(workbench):
    window, project = workbench
    grain = project.add_grain(Polygon(((30, 20), (50, 20), (70, 20), (70, 60), (30, 60))))
    window._select(grain.id)
    window._apply_review_simplify(grain, 0.7)
    assert len(project.grains[0].polygon.points) == 4
    assert pixel_area(project.grains[0].polygon, 100, 80) == 1600
    project.roi = rectangle(0, 0, 60, 80)
    window._clip_review_grain()
    assert pixel_area(project.grains[0].polygon, 100, 80) == 1200


def test_grouped_history_rollback_and_redo_restore_original_selection(workbench):
    window, project = workbench
    grain = project.add_grain(rectangle(30, 20, 70, 60))
    window._select(grain.id)
    window._start_review_cut()
    window._apply_review_cut(((50, 10), (50, 70)))
    first, second = project.grains
    window.delete_grain(first.id)
    window._move_history(window.history, window.redo_history, 2, "撤销")
    assert project.grains == [grain]
    assert window.selection == grain.id
    window.redo()
    assert project.grains == [first, second]
    window.redo()
    assert project.grains == [second]
    window.undo()
    window.delete_grain(second.id)
    assert not window.redo_history


def test_mark_note_and_merge_roundtrip_in_project(workbench, tmp_path):
    window, project = workbench
    first = project.add_grain(rectangle(20, 20, 40, 50))
    second = project.add_grain(rectangle(40, 20, 60, 50))
    window._select(second.id)
    window._toggle_review_flag()
    window._update_review_mark(project.grains[1], "核对相界", review_note="相界需要进一步核对")
    window._apply_review_merge(first, project.grains[1])
    marked, = project.grains
    assert marked.review_flagged and second.id in marked.review_note
    path = tmp_path / "review.pcproj"
    save_project(path, project)
    assert load_project(path).grains == [marked]
    window.undo()
    assert project.grains[1].review_flagged
    assert project.grains[1].review_note == "相界需要进一步核对"


def test_flag_filter_and_note_search_intersect_with_status(workbench):
    window, project = workbench
    first = project.add_grain(rectangle(10, 10, 30, 30), confirmed=False)
    second = project.add_grain(rectangle(50, 40, 70, 60))
    window._select(first.id)
    window._toggle_review_flag()
    window._update_review_mark(project.grains[0], "更新备注", review_note="PL29 相界")
    window._update_review_mark(second, "更新备注", review_note="PL29 对照")
    window.recalculate()
    window.review_search.setText("pl29")
    assert window.grain_table.rowCount() == 0
    window.review_note_search.setChecked(True)
    assert window.grain_table.rowCount() == 2
    window.review_flag_filter.setChecked(True)
    assert window.grain_table.rowCount() == 1
    assert window.grain_table.item(0, 0).text() == first.id
    window.review_status.setCurrentIndex(window.review_status.findData("complete"))
    assert window.grain_table.rowCount() == 0
