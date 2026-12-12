import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PIL import Image
import pytest
from PySide6.QtCore import QEvent, QEventLoop, Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox

from petrocontour.core import Calibration
from petrocontour.csd_dialog import CsdDialog
from petrocontour.gray_dialog import GraySamplingDialog
from petrocontour.project import load_project
from petrocontour.project_output import default_directory
from petrocontour.result_view import ResultDialog
from petrocontour.ui import MainWindow


@pytest.fixture
def window(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    w = MainWindow()
    w.show()
    path = tmp_path / "研究-原图.tif"
    image = Image.new("L", (160, 100), 10)
    image.paste(88, (30, 25, 60, 50))
    image.paste(170, (80, 40, 120, 70))
    image.save(path)
    assert w._open_photo(path)
    w.project.calibration = Calibration(0.005, 0.005, "mm")
    app.processEvents()
    monkeypatch.setattr(QMessageBox, "warning", lambda _, title, reason: pytest.fail(f"{title} {reason}"))
    yield w
    w.dirty = False
    w.close()
    app.processEvents()


def click(canvas, point):
    QTest.mouseClick(canvas, Qt.MouseButton.LeftButton, pos=canvas._to_view(point).toPoint())


def wait_for(predicate):
    loop = QEventLoop()
    timer = QTimer(loop)
    timer.timeout.connect(lambda: loop.quit() if predicate() else None)
    timer.start(15)
    QTimer.singleShot(10000, loop.quit)
    loop.exec()
    assert predicate()


def test_one_click_then_click_pending_edit_recompute_and_undo(window):
    w = window
    w.auto_btn.click()
    assert len(w.project.grains) == 2
    assert w._last_result.metadata["included_count"] == 2
    w.layer.setCurrentIndex(2)
    click(w.canvas, (42, 40))
    selected = w.selection
    assert selected == w.project.grains[0].id
    assert all(v in w.grain_detail.text() for v in (selected, "待复核", "面积", "长轴", "短轴", "mm"))
    assert w.inspector.verticalScrollBar().value() == 0
    w.redraw_btn.click()
    for point in [(34, 32), (55, 32), (55, 43), (34, 43)]:
        click(w.canvas, point)
    QTest.keyClick(w.canvas, Qt.Key.Key_Return)
    assert w.selection == selected and w._last_result is None
    assert w.project.grains[0].category == "亮颗粒"
    assert not w.project.grains[0].confirmed
    result = w._results_for(w.project.options, w)
    assert result.analysis.measurements[0].area == pytest.approx(231 * 0.005**2)
    w.undo()
    assert w._last_result is None
    assert w._results_for(w.project.options, w).analysis.measurements[0].area > result.analysis.measurements[0].area
    w.redo()
    assert w._results_for(w.project.options, w).rows == result.rows


def test_cancel_redraw_and_resegmentation_preserves_edits(window, monkeypatch):
    w = window
    w._automatic()
    click(w.canvas, (44, 40))
    original = w._last_result
    w._start_redraw()
    click(w.canvas, (40, 40))
    QTest.keyClick(w.canvas, Qt.Key.Key_Escape)
    assert w.canvas._mode == "select" and w.project == original.project
    monkeypatch.setattr(QMessageBox, "question", lambda *a: QMessageBox.StandardButton.Cancel)
    w._automatic()
    assert w._last_result is original and w.project == original.project
    w.undo()
    assert not w.project.grains and not w.project.segmentation
    w.redo()
    assert w.project == original.project


def test_example_is_a_separate_project_and_does_not_discard_unsaved_work(window):
    w = window
    w._automatic()
    previous = w.project
    state = w.canvas.view_position()
    history = w.history.copy()
    demo = w.open_example()
    QApplication.processEvents()
    assert demo.project is not previous and len(demo.project.grains) == 4
    demo.close()
    QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    assert not w._example_windows
    assert w.dirty and w.project is previous and w.history == history and w.canvas.view_position() == state


def test_sampled_classes_restore_after_save_and_change_scope_inside_viewer(window):
    w = window
    d = GraySamplingDialog(w.photo, parent=w, apply=w._apply_samples)
    d._sample(35, 30)
    d._sample(90, 50)
    wait_for(d.apply_grains.isEnabled)
    assert d.apply_grains.isEnabled()
    d.apply_grains.click()
    assert d.result is not None and w._last_result
    assert [g.category for g in w.project.grains] == ["灰度 88", "灰度 170"]
    panel = ResultDialog(w, w._last_result)
    panel.show()
    panel.classes.item(0).setCheckState(Qt.CheckState.Unchecked)
    assert not panel.save.isEnabled() and panel.stack.currentWidget() is panel.waiting
    panel.shape.setCurrentIndex(3)
    panel.run.click()
    assert w.project.options.categories == ("灰度 170",)
    assert panel.save.isEnabled() and len(panel.result.grains) == 1
    assert panel.result.analysis.summary.target_area == pytest.approx(1200 * 0.005**2)
    assert panel.result.metadata["shape_report"]["applied"]["axes"] == [1, 2.8, 4]
    assert panel.particles.model().rowCount() == 1
    assert set(panel.preview._grains) == {w.project.grains[1].id}
    panel.save.click()
    folder = default_directory(w.photo.path)
    assert load_project(folder / "project.pcproj") == w.project
    assert w.project_path == w.photo.path.with_suffix(".pcproj")
    assert load_project(w.project_path) == w.project and not w.dirty
    panel.tabs.setCurrentIndex(6)
    QApplication.processEvents()
    click(panel.preview, (90, 50))
    assert panel.focus_grain == w.project.grains[1].id
    w._open_project(folder / "project.pcproj")
    restored = GraySamplingDialog(w.photo, parent=w)
    restored.restore_samples(w.project.segmentation)
    assert [s.level for s in restored.samples] == [88, 170]
    restored.close()
    assert not restored._timer.isActive()
    w._select(w.project.grains[1].id)
    w._start_review_cut()
    w._apply_review_cut([(100, 35), (100, 85)])
    assert len(w.project.grains) == 3 and w.project.grains[-1].category == "灰度 170"
    result = w._results_for(w.project.options, w)
    assert result.metadata["included_count"] == 2
    assert result.analysis.summary.target_area == pytest.approx(1200 * 0.005**2)


def test_result_row_jumps_to_editable_grain(window):
    w = window
    w._automatic()

    def jump():
        dialog = QApplication.activeModalWidget()
        dialog._jump(dialog.particles.model().index(1, 0))

    QTimer.singleShot(20, jump)
    w._view_results()
    assert w.selection == w.project.grains[1].id
    assert w.redraw_btn.isEnabled()
    w._set_categories({w.selection}, "斜长石")
    w.recalculate()
    assert "斜长石" in w.grain_detail.text()
    w.undo()
    assert w.project.grains[1].category == "亮颗粒"


def test_result_settings_not_saved_until_recomputed_and_selection_is_undoable(window):
    w = window
    w._automatic()
    w._select(w.project.grains[0].id)
    w.confirm_selected()
    w.recalculate()
    viewer = ResultDialog(w, w._results_for(w.project.options, w))
    viewer.confirmed.setChecked(True)
    assert not w.project.options.confirmed_only
    viewer.run.click()
    assert w.project.options.confirmed_only and not viewer.result.metadata["pending_in_scope"]
    viewer.close()
    w.undo()
    assert not w.project.options.confirmed_only
    assert w._results_for(w.project.options, w).metadata["included_count"] == 2


def test_external_table_overwrites_only_managed_outputs_and_opens_inside_app(window, tmp_path):
    source = tmp_path / "axes.csv"
    source.write_text("Major,Minor\n0.1,0.08\n0.18,0.09\n0.32,0.19\n", encoding="utf8")
    dialog = CsdDialog(window, source)
    dialog.unit.setCurrentIndex(1)
    dialog.area.setText("3")
    for _ in range(2):
        dialog._start()
        wait_for(lambda: dialog._thread is None)
        assert dialog._thread is None
        assert dialog.open_curve.isEnabled(), dialog.status.text()
        assert dialog.result_paths["table"].is_file()
    QTimer.singleShot(20, lambda: QApplication.activeModalWidget().accept())
    dialog._view_output()
    dialog.source.setText(str(window.photo.path))
    assert not dialog.result_paths
    dialog._start()
    assert dialog.open_in_project == ("image", window.photo.path)


def test_table_click_sorted_keyboard_multiple_and_reselect_refit_the_view(window):
    w = window
    w.auto_btn.click()
    w.review_order.setCurrentIndex(2)
    table, canvas = w.grain_table, w.canvas
    w.inspector.verticalScrollBar().setValue(w.inspector.verticalScrollBar().maximum())
    w.layer.setCurrentIndex(0)
    QApplication.processEvents()

    def choose(row, modifier=Qt.KeyboardModifier.NoModifier):
        target = table.visualItemRect(table.item(row, 0))
        QTest.mouseClick(table.viewport(), Qt.MouseButton.LeftButton, modifier, target.center())
        QApplication.processEvents()

    choose(0)
    assert w.selection == table.item(0, 0).text() == w.project.grains[1].id
    assert w.layer.currentData() == "overlay"
    first = canvas.view_position()
    assert first.center == pytest.approx((100, 55)) and 1 < first.zoom <= 24
    canvas.fit_image()
    choose(0)
    assert canvas.view_position() == first
    choose(1, Qt.KeyboardModifier.ControlModifier)
    assert len(w._selected_review_ids()) == 2
    multiple = canvas.view_position()
    assert multiple.center == pytest.approx((75, 47.5)) and multiple.zoom < first.zoom
    for point in [(30, 25), (120, 70)]:
        assert canvas.rect().contains(canvas._to_view(point).toPoint())
    choose(0)
    QTest.keyClick(table, Qt.Key.Key_Down)
    QApplication.processEvents()
    assert canvas.view_position().center == pytest.approx((45, 37.5))
    canvas.fit_image()
    before = canvas.view_position()
    click(canvas, (101, 53))
    assert canvas.view_position() == before


def test_navigating_pending_rows_fits_the_next_particle_and_preserves_scope(window):
    w = window
    w.auto_btn.click()
    w.review_next.click()
    assert w.selection == w.project.grains[0].id
    assert w.canvas.view_position().center == pytest.approx((45, 37.5))
    w.review_confirm_advance.click()
    assert w.selection == w.project.grains[1].id
    assert w.canvas.view_position().center == pytest.approx((100, 55))
    assert w.project.grains[0].confirmed and not w.project.grains[1].confirmed
    original = w.canvas.view_position()
    w.review_search.setText("missing")
    assert w.canvas.view_position() == original
    assert not w.canvas.fit_grains(["missing"])
    assert w.canvas.view_position() == original
