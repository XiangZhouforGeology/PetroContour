import csv
import os
from zipfile import ZipFile

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PIL import Image
from PySide6.QtCore import QPoint, QRect, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QScrollArea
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
    assert window.grain_table.model().rowCount() == 0
    window.review_note_search.setChecked(True)
    assert window.grain_table.model().rowCount() == 2
    window.review_flag_filter.setChecked(True)
    assert window.grain_table.model().rowCount() == 1
    assert window.grain_table.model().index(0, 0).data() == first.id
    window.review_status.setCurrentIndex(window.review_status.findData("complete"))
    assert window.grain_table.model().rowCount() == 0


def test_rerunning_candidates_keeps_pending_by_default_and_undoes_as_one_edit(workbench):
    window, project = workbench
    accepted = project.add_grain(rectangle(10, 10, 30, 30))
    pending = project.add_grain(rectangle(45, 10, 65, 30), confirmed=False)
    novel = rectangle(40, 45, 60, 70)
    window._apply_review_candidates([accepted.polygon, pending.polygon, novel], True, 0.9)
    assert [g.polygon for g in project.grains] == [accepted.polygon, pending.polygon, novel]
    assert len(window.history) == 1
    window.undo()
    assert project.grains == [accepted, pending]
    window._apply_review_candidates([novel], False, 0.9)
    assert project.grains[0] == accepted
    assert pending not in project.grains and project.grains[1].polygon == novel


def test_reports_follow_current_filter_and_exclude_unselected_rows(workbench, tmp_path, monkeypatch):
    window, project = workbench
    grain = project.add_grain(rectangle(10, 10, 30, 30), confirmed=False)
    project.add_grain(rectangle(45, 10, 65, 30))
    window.review_status.setCurrentIndex(window.review_status.findData("pending"))
    monkeypatch.setattr(window, "_review_export_target", lambda title, stem, suffix: tmp_path / f"{stem}{suffix}")
    window._export_review_queue()
    with (tmp_path / "复核清单.csv").open(encoding="utf-8-sig", newline="") as stream:
        assert [item["grain_id"] for item in csv.DictReader(stream)] == [grain.id]
    window._export_review_contact_sheet()
    with ZipFile(tmp_path / "复核图册.zip") as bundle:
        assert bundle.testzip() is None
        assert {"index.csv", "page-0001.png"} == set(bundle.namelist())


def test_mask_exports_include_exact_roi_and_only_confirmed_grains(workbench, tmp_path, monkeypatch):
    window, project = workbench
    project.roi = Polygon(((0, 0), (90, 0), (90, 80), (0, 80)), (((30, 30), (40, 30), (40, 40), (30, 40)),))
    project.add_grain(rectangle(10, 10, 25, 25))
    project.add_grain(rectangle(45, 45, 70, 75), confirmed=False)
    monkeypatch.setattr(window, "_review_export_target", lambda title, stem, suffix: tmp_path / f"{stem}{suffix}")
    window._export_review_labels()
    window._export_review_roi()
    with ZipFile(tmp_path / "已确认颗粒标签.zip") as bundle:
        assert bundle.testzip() is None
        with Image.open(bundle.open("grain-labels.png")) as label:
            assert label.size == (100, 80)
            assert label.getpixel((15, 15)) == 1 and label.getpixel((55, 55)) == 0
        assert bundle.read("roi-mask.png") == (tmp_path / "有效区掩膜.png").read_bytes()
    with Image.open(tmp_path / "有效区掩膜.png") as mask:
        assert mask.getpixel((15, 15)) and not mask.getpixel((35, 35)) and not mask.getpixel((95, 35))


def test_minimum_window_retains_full_controls_in_scrollable_review_inspector(workbench):
    window, project = workbench
    grain = project.add_grain(rectangle(10, 10, 30, 30), confirmed=False)
    window.recalculate()
    window._select(grain.id)
    window.resize(window.minimumSize())
    QApplication.processEvents()
    inspector = next(scroll for scroll in window.findChildren(QScrollArea)
                     if scroll.isAncestorOf(window.grain_table))
    assert inspector.verticalScrollBar().maximum() > 0
    assert inspector.horizontalScrollBar().maximum() == 0
    assert window.metrics["pending"].height() >= window.metrics["pending"].sizeHint().height()
    assert window.review_next.width() >= window.review_next.minimumSizeHint().width()
    for control in (window.review_next, window.grain_table, window.review_button):
        host = inspector.viewport() if inspector.isAncestorOf(control) else window
        if host is not window:
            top = control.mapTo(inspector.widget(), QPoint(0, 0)).y()
            inspector.verticalScrollBar().setValue(top + (control.height() - host.height()) // 2)
            QApplication.processEvents()
        bounds = QRect(control.mapTo(host, QPoint(0, 0)), control.size())
        assert host.rect().contains(bounds)
    assert window.review_button.isEnabled()
