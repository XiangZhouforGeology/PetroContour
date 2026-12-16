"""Review-area persistence, membership and interactions through the actual canvas."""

import json
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PIL import Image
import pytest
from PySide6.QtCore import QPointF, Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLineEdit, QMessageBox

from petrocontour.core import Calibration, Polygon
from petrocontour.project import Project, ProjectError, load_project, save_project
from petrocontour.review_areas import ReviewArea, ReviewAreas
from petrocontour.ui import MainWindow


def box(x, y, u, v):
    return ((x, y), (u, y), (u, v), (x, v))


def test_center_membership_half_open_overlap_and_concavity():
    a = ReviewArea(4, "左", box(10, 10, 0, 0))
    b = ReviewArea(9, "右", ((5, 0), (20, 0), (20, 5), (15, 5), (15, 10), (5, 10)))
    state = ReviewAreas((a, b))
    centers = dict(A=(0, 0), B=(9, 2), C=(10, 2), D=(19, 4), E=(19, 6), F=(4, 10), G=(20, 1))
    assert state.partition(centers) == {4: ["A", "B"], 9: ["C", "D"], 0: ["E", "F", "G"]}
    assert state.partition({}) == {4: [], 9: [], 0: []}


def test_project_validates_review_areas_and_keeps_old_projects_readable(tmp_path):
    path = tmp_path / "sample.pcproj"
    project = Project(tmp_path / "origin.tif", image_size=(128, 80))
    save_project(path, project)
    data = json.loads(path.read_text(encoding="utf-8"))
    assert "review_areas" not in data and load_project(path).review_areas == ReviewAreas()
    area = dict(key=4, name="组", points=box(0, 0, 16, 16))
    for invalid in (dict(regions=[area, area]), dict(regions=[area], active=3),
                    dict(regions=[dict(area, points=box(0, 0, 200, 120))]),
                    dict(regions=[dict(area, points=[[0, 0], [1, 1], [3, 3]])])):
        path.write_text(json.dumps(dict(data, review_areas=invalid)), encoding="utf-8")
        with pytest.raises(ProjectError):
            load_project(path)


@pytest.fixture
def scene(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    w = MainWindow()
    w.resize(1120, 690)
    w.show()
    path = tmp_path / "分区原图.png"
    Image.new("RGB", (300, 200)).save(path)
    monkeypatch.setattr(QMessageBox, "warning", lambda _, title, reason: pytest.fail(f"{title} {reason}"))
    assert w._open_photo(path)
    p = w.project
    p.calibration = Calibration(.005, .005, "mm")
    for x in (30, 80, 140, 180, 255):
        p.add_grain(Polygon(box(x-10, 32, x+10, 68)), confirmed=False)
    w._refresh_annotations()
    w._finish_area_updates()
    app.processEvents()
    yield w
    w.dirty = False
    w.close()
    app.processEvents()


def drag(w, start=(8, 10), end=(110, 92), *, redraw=False):
    c = w.canvas
    if redraw:
        w.area_redraw.trigger()
    else:
        w.area_draw.click()
    a, b = (c._to_view(pt).toPoint() for pt in (start, end))
    QTest.mousePress(c, Qt.MouseButton.LeftButton, pos=a)
    QTest.mouseMove(c, b)
    QTest.mouseRelease(c, Qt.MouseButton.LeftButton, pos=b)
    QApplication.processEvents()


def test_rectangle_scope_separates_measurements_selection_and_merge(scene):
    w, c = scene, scene.canvas
    p = w.project
    p.roi = Polygon(box(1, 2, 218, 189))
    w._refresh_annotations()
    w._finish_area_updates()
    measurements, roi, scale, options = w._measured, p.roi, p.calibration, p.options
    drag(w, (111, 91), (8, 10))
    assert w._review_scope_ids == {"G0001", "G0002"}
    assert w._measured is measurements and p.roi is roi and p.calibration == scale and p.options == options
    assert len(w._measured.measurements) == 5 and w.analysis.summary.pending_count == 5
    assert w._review_pending_ids == ["G0001", "G0002"] and w.selection == "G0001"
    assert c._find_grain(QPointF(140, 45)) is None
    QTest.mouseClick(c, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.ShiftModifier, c._to_view((80, 45)).toPoint())
    assert set(w._selected_review_ids()) == w._review_scope_ids
    assert not w.area_confirm.isEnabled()
    w._apply_review_merge(p.grains[0], p.grains[2])
    assert len(p.grains) == 5
    w.confirm_selected()
    assert [g.confirmed for g in p.grains] == [True, True, False, False, False]
    assert w.area_progress.value() == 2 and not w.area_pending.isEnabled()
    assert len(w._review_export_rows()) == 2
    w.undo()
    w._finish_area_updates()
    assert not any(g.confirmed for g in p.grains) and w.area_progress.value() == 0
    w.redo()
    w._finish_area_updates()
    assert w.area_progress.value() == 2


def test_polygon_new_region_cancel_and_avoid_double_counting(scene):
    w, c = scene, scene.canvas
    drag(w)
    w.area_pending.click()
    assert w.selection == "G0002"
    view = c.view_position()
    w.area_draw.click()
    assert c.view_position().zoom < view.zoom
    assert c._find_grain(QPointF(180, 48)) == "G0004"
    QTest.keyClick(c, Qt.Key.Key_Escape)
    assert c.view_position().center == pytest.approx(view.center)
    assert c.view_position().zoom == pytest.approx(view.zoom)
    assert c._find_grain(QPointF(180, 48)) is None
    drag(w)
    assert len(w.project.review_areas.regions) == 1 and c._mode == "area_box"
    QTest.keyClick(c, Qt.Key.Key_Escape)
    w._begin_area("area_polygon")
    for point in ((65, 10), (212, 12), (195, 91), (70, 98)):
        QTest.mouseClick(c, Qt.MouseButton.LeftButton, pos=c._to_view(point).toPoint())
    QTest.keyClick(c, Qt.Key.Key_Return)
    assert w._area_groups == {1: ["G0001", "G0002"], 2: ["G0003", "G0004"], 0: ["G0005"]}
    assert w._review_scope_ids == {"G0003", "G0004"}
    assert w.selection == "G0003" and w.area_picker.currentData() == 2
    w.area_all.click()
    c.grab()
    key, label = c._area_labels[0]
    QTest.mouseClick(c, Qt.MouseButton.LeftButton, pos=label.center().toPoint())
    assert key == 1 and w.selection == "G0002"
    assert c._mode == "select" and w._review_scope_ids == {"G0001", "G0002"}


def test_advance_unassigned_and_resume_after_reopen(scene, tmp_path):
    w = scene
    drag(w)
    w.area_confirm.click()
    assert w.selection == "G0002" and w.area_progress.value() == 1
    drag(w, (114, 5), (204, 101))
    w.area_confirm.click()
    w.area_confirm.click()
    assert not w.area_confirm.isEnabled() and not w.area_pending.isEnabled()
    w.area_next.click()
    assert w.area_picker.currentData() == 0 and w.selection == "G0005"
    w.area_next.click()
    assert w.area_picker.currentData() == 1 and w.selection == "G0002"
    state = w.project.review_areas
    assert w.save_current()
    assert load_project(w.project_path).review_areas == state
    w._open_project(w.project_path)
    assert not w.dirty and w.area_picker.currentData() == 1 and w.selection == "G0002"
    assert w.canvas.view_position().zoom > w.canvas._fit_zoom()
    assert w._review_pending_ids == ["G0002"] and w.area_progress.value() == 1
    w.area_confirm.click()
    w.area_next.click()
    assert w.area_picker.currentData() == 0 and w.selection == "G0005"
    w.area_confirm.click()
    assert not w.area_next.isEnabled() and not w.area_pending.isEnabled()
    assert w.save_current()
    assert w._open_photo(tmp_path / "分区原图.png")
    assert w._review_scope_ids == {"G0005"} and w.selection == "G0005" and not w.dirty
    other = tmp_path / "另一张.png"
    Image.new("L", (120, 90)).save(other)
    assert w._open_photo(other)
    assert w._review_scope_ids is None and not w.area_bar.isVisible()
    assert not w.canvas._areas and w.canvas._scope is None and w.selection is None


def test_redraw_rename_remove_history_and_reassignment(scene):
    w = scene
    drag(w)
    original = w.project.review_areas

    def rename():
        dialog = QApplication.activeModalWidget()
        dialog.findChild(QLineEdit).setText("左侧斜长石")
        dialog.accept()

    QTimer.singleShot(1, rename)
    w.area_rename.trigger()
    assert "左侧斜长石" in w.area_picker.currentText()
    drag(w, (6, 8), (50, 94), redraw=True)
    assert w._review_scope_ids == {"G0001"} and not w.merge_btn.isEnabled()
    assert len(w.project.review_areas.regions) == 1
    w.area_remove.trigger()
    assert not w.project.review_areas.regions and len(w._review_rows_by_id) == 5
    assert len(w.project.grains) == 5 and w._review_scope_ids is None
    w.undo()
    assert w._review_scope_ids == {"G0001"}
    w.undo()
    assert w._review_scope_ids == {"G0001", "G0002"}
    w.undo()
    assert w.project.review_areas == original
    w.undo()
    assert not w.project.review_areas.regions
    w.redo()
    assert w.project.review_areas == original and w._review_scope_ids == {"G0001", "G0002"}


def test_editor_reassigns_on_split_move_and_resegmentation(scene, monkeypatch):
    w = scene
    drag(w, (8, 9), (82, 90))
    w._select("G0002")
    w._start_review_cut()
    w._apply_review_cut(((80, 22), (80, 78)))
    w._finish_area_updates()
    assert len(w.project.grains) == 6 and len(w._review_scope_ids) == 2
    assert len(w._area_groups[0]) == 4
    w._select("G0001")
    w._edit_polygon("G0001", box(115, 112, 149, 164))
    w._finish_area_updates()
    assert w.selection is None and "G0001" in w._area_groups[0]
    assert not w.merge_btn.isEnabled()
    monkeypatch.setattr(QMessageBox, "question", lambda *_: QMessageBox.StandardButton.Yes)
    assert w._run_segmentation(lambda: ([("辉石", Polygon(box(30, 30, 50, 55))),
                                        ("辉石", Polygon(box(130, 30, 150, 60)))], {}))
    assert len(w.project.grains) == 2
    assert w._review_scope_ids == {"G0007"} and w._area_groups[0] == ["G0008"]
    prior = w._last_result
    assert prior and len(prior.grains) == 2 and prior.analysis.summary.complete_count == 2
    w.area_next.click()
    assert w._review_scope_ids == {"G0008"} and w._results_for(w.project.options, w) is prior
    assert prior.project.review_areas == w.project.review_areas
    w.undo()
    w._finish_area_updates()
    assert len(w.project.grains) == 6 and len(w._review_scope_ids) == 1


def test_group_filtered_selection_and_requeue(scene):
    w = scene
    drag(w)
    w.review_search.setText("G0002")
    assert set(w._review_rows_by_id) == {"G0002"}
    w.area_select.trigger()
    w.confirm_selected()
    w._finish_area_updates()
    assert [g.confirmed for g in w.project.grains] == [False, True, False, False, False]
    assert w.area_pending.text() == "解除筛选" and w.area_progress.value() == 1
    w.area_pending.click()
    assert w.selection == "G0001"
    w.area_confirm.click()
    w.area_select.trigger()
    w.review_requeue.click()
    assert not any(g.confirmed for g in w.project.grains)
    w.area_select.trigger()
    w.delete_grain(w.selection)
    assert len(w.project.grains) == 3 and not w._review_scope_ids
    assert w.area_progress.format() == "暂无颗粒" and w.area_next.isEnabled()
    w.area_next.click()
    assert w._review_scope_ids == {"G0003", "G0004", "G0005"}


def test_keep_edits_inside_group_and_preserve_other_candidates(scene):
    w = scene
    drag(w)
    p = w.project
    before = tuple(p.grains)
    w._accept_polygon("grain", box(130, 95, 165, 133))
    assert tuple(p.grains) == before
    w._accept_polygon("grain", box(45, 22, 60, 38))
    w._finish_area_updates()
    assert w.selection == "G0006" and w.selection in w._review_scope_ids
    w._apply_review_candidates([Polygon(box(24, 73, 42, 79)), Polygon(box(202, 11, 217, 22))], False, .9)
    w._finish_area_updates()
    assert tuple(p.grains[:5]) == before and len(p.grains) == 7
    assert "G0007" in w._review_scope_ids and not p.grains[-1].confirmed


def test_confirm_reuses_geometry_and_highlights_confirmed_on_canvas(scene, monkeypatch):
    w, c = scene, scene.canvas
    drag(w)
    key = w.selection
    path = c._grains[key].path
    monkeypatch.setattr(c, "grain_centers", lambda: pytest.fail("confirmation rebuilt spatial index"))
    w.area_confirm.click()
    assert c._scope[key].path is path and c._scope[key].confirmed and c._grains[key].confirmed
    w.area_fit.click()
    marked = c.grab().toImage()
    w._toggle_area_marks(False)
    assert c.grab().toImage() != marked
    w.layer.setCurrentIndex(0)
    original = c.grab().toImage()
    w._toggle_area_marks(True)
    assert c.grab().toImage() == original


def test_drawing_and_cancel_never_confirm_or_delete_previous_selection(scene):
    w, c = scene, scene.canvas
    drag(w)
    initial = w.project.review_areas
    assert w.area_confirm.isEnabled()
    w._begin_area("area_polygon")
    assert not w.area_confirm.isEnabled()
    QTest.keyClick(c, Qt.Key.Key_Delete)
    QTest.keyClick(c, Qt.Key.Key_Return, Qt.KeyboardModifier.ControlModifier)
    w.review_confirm_advance.click()
    QTest.keyClick(c, Qt.Key.Key_Escape)
    assert w.area_confirm.isEnabled() and len(w.project.grains) == 5
    assert w.project.review_areas == initial and not any(g.confirmed for g in w.project.grains)
