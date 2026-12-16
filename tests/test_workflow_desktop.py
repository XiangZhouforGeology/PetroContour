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


def test_sampling_shares_only_base_frame_and_keeps_indexed_alpha(window, monkeypatch):
    import numpy as np
    from petrocontour import gray_dialog

    def forbid_decode(*args):
        pytest.fail("Already decoded 8-bit frame was opened a second time")

    w = window
    monkeypatch.setattr(gray_dialog, "open_gray", forbid_decode)
    dialog = GraySamplingDialog(w.photo, parent=w)
    preview = dialog.canvas
    assert preview._image is w.canvas._image and preview._tiles is w.canvas._tiles
    labels = np.array([[0, 1, 2], [2, 1, 0]], dtype=np.uint16)
    preview.set_overlay(labels, 2)
    overlay = preview._overlay_preview
    assert overlay.depth() == 8 and overlay.pixelColor(0, 0).alpha() == 0
    assert overlay.pixelColor(1, 0).alpha() == 116
    assert overlay.pixelColor(2, 0).rgb() == gray_dialog._color(1).rgb()
    preview.set_overlay(labels, 2, visible_class=1)
    assert preview._overlay_preview.pixelColor(1, 0).alpha() == 0
    assert preview._overlay_preview.pixelColor(2, 0).alpha() == 116
    dialog.close()
    dialog.deleteLater()


def test_review_table_formats_visible_cells_on_demand(window):
    from petrocontour.core import Measurement

    model = window.grain_table.model()
    requested = []
    model.display = lambda value: requested.append(value) or str(value)
    rows = [Measurement(f"G{i}", "complete", area=i * 2) for i in range(10000)]
    model.reset_rows(["编号", "状态", "面积", "等效径"], rows)
    assert model.rowCount() == 10000 and not requested
    assert model.index(9999, 0).data() == "G9999" and not requested
    assert model.index(9999, 2).data() == "19998" and requested == [19998]


def test_dense_zoom_repaints_full_paths_and_releases_shared_tiles(window):
    from petrocontour.canvas import AnnotationCanvas

    canvas = window.canvas
    polygon = ((10, 10), (40, 10), (40, 40), (10, 40))
    canvas.set_annotations(None, [(str(i), polygon, (), False) for i in range(501)])
    canvas.set_selected("20")
    paths = [g.path for g in canvas._grains.values()]
    canvas.zoom_in()
    assert canvas._motion.isActive()
    assert not canvas.grab().isNull()
    wait_for(lambda: not canvas._motion.isActive())
    assert canvas._selected == "20"
    assert all(p is g.path for p, g in zip(paths, canvas._grains.values()))
    canvas.set_image(Image.new("RGB", (2100, 900), "red"))
    preview = AnnotationCanvas()
    preview.share_image(canvas)
    assert preview._tile(0, 0) is canvas._tile(0, 0)
    canvas.set_image(Image.new("RGB", (2100, 900), "blue"))
    assert canvas._tiles is not preview._tiles
    assert canvas._tile(0, 0).pixelColor(1, 1).blue() == 255
    assert preview._tile(0, 0).pixelColor(1, 1).red() == 255
    preview.deleteLater()


def wait_for(predicate):
    loop = QEventLoop()
    timer = QTimer(loop)
    timer.timeout.connect(lambda: loop.quit() if predicate() else None)
    timer.start(15)
    QTimer.singleShot(10000, loop.quit)
    loop.exec()
    assert predicate()


def test_shift_pick_group_without_bridge_undo_and_split_back(window, monkeypatch):
    from PySide6.QtWidgets import QDialog, QSpinBox
    from petrocontour.review_geometry import pixel_area
    from petrocontour.analysis_session import compute_results

    w = window
    w.auto_btn.click()
    original = list(w.project.grains)
    canvas = w.canvas
    w.layer.setCurrentIndex(2)
    click(canvas, (45, 40))
    pos = canvas._to_view((99, 58)).toPoint()
    before = canvas.view_position()
    for count in [2, 1, 2]:
        QTest.mouseClick(canvas, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.ShiftModifier, pos)
        assert len(w._selected_review_ids()) == count and w.selection == original[0].id
    assert canvas.view_position() == before
    assert w.merge_btn.text() == "合并所选…" and canvas._highlighted == {original[1].id}
    assert "已选 2 颗" in w.grain_detail.text()

    def merge(d):
        assert d.findChild(QSpinBox).value() == 0
        return QDialog.DialogCode.Accepted

    with monkeypatch.context() as scoped:
        scoped.setattr(QDialog, "exec", merge)
        w._choose_review_merge()
    w.recalculate()
    single, = w.project.grains
    assert len(single.polygon.parts) == 2 and not single.confirmed
    assert pixel_area(single.polygon, 160, 100) == sum(pixel_area(g.polygon, 160, 100) for g in original)
    assert compute_results(w.project, (160, 100)).metadata["included_count"] == 1
    click(canvas, (69, 39))
    assert w.selection is None
    click(canvas, (94, 55))
    assert w.selection == single.id
    w._unmerge_parts()
    assert len(w.project.grains) == 2
    w.undo()
    assert w.project.grains == [single]
    w.undo()
    assert w.project.grains == original


def test_canvas_alt_insert_delete_and_right_click_menu(window):
    from petrocontour.core import Polygon
    from PySide6.QtWidgets import QMenu

    w = window
    g = w.project.add_grain(Polygon(((15, 16), (120, 16), (120, 80), (15, 80))))
    w._refresh_annotations()
    w.recalculate()
    w._select(g.id)
    canvas = w.canvas
    canvas.fit_image()
    position = canvas._to_view((65, 16)).toPoint()
    QTest.mouseClick(canvas, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.AltModifier, position)
    new = w.project.grains[0]
    assert len(new.polygon.points) == 5 and new.polygon.points[1][1] == 16 and not new.confirmed
    QTest.mouseClick(canvas, Qt.MouseButton.RightButton, pos=position)
    popup = canvas.findChild(QMenu)
    assert popup and popup.actions()[0].text() == "删除此顶点"
    popup.actions()[0].trigger()
    popup.close()
    assert w.project.grains[0].polygon == g.polygon and len(w.project.grains) == 1
    w.undo()
    assert w.project.grains[0] == new
    w.undo()
    assert w.project.grains[0] == g


def test_multi_targets_drive_named_samples_and_results(window, monkeypatch):
    from PySide6.QtWidgets import QCheckBox, QDialog

    w = window

    def check(dialog):
        boxes = {b.text(): b for b in dialog.findChildren(QCheckBox)}
        boxes["斜长石"].click()
        boxes["橄榄石"].click()
        return QDialog.DialogCode.Accepted

    with monkeypatch.context() as scoped:
        scoped.setattr(QDialog, "exec", check)
        w.multi_btn.click()
    assert w.project.targets == ("斜长石", "橄榄石")
    assert w.save_current() and load_project(w.project_path).targets == w.project.targets
    dialog = GraySamplingDialog(w.photo, parent=w, apply=w._apply_samples, targets=w.project.targets)
    dialog._sample(32, 32)
    dialog._sample(99, 61)
    wait_for(dialog.apply_grains.isEnabled)
    dialog.table.cellWidget(1, 4).setCurrentIndex(1)
    assert [s.mineral for s in dialog.samples] == ["斜长石", "橄榄石"]
    dialog.apply_grains.click()
    assert [g.category for g in w.project.grains] == ["斜长石", "橄榄石"]
    assert all(not g.confirmed for g in w.project.grains)
    restored = GraySamplingDialog(w.photo, parent=w, targets=w.project.targets)
    restored.restore_samples(w.project.segmentation)
    assert restored.samples == dialog.samples
    restored.reject()
    w._set_categories({w.project.grains[-1].id}, "其他")
    panel = ResultDialog(w, w._results_for(w.project.options, w))
    panel.show()
    panel.target_scope.click()
    assert panel._options().categories == ("斜长石",)
    panel.run.click()
    assert panel.result.metadata["categories"] == {"斜长石": 1}
    panel.preview_mode.setCurrentIndex(2)
    panel.preview_ids.click()
    assert panel.preview._layer == "contours" and panel.preview._show_labels
    panel.save.click()
    assert (default_directory(w.photo.path) / "contours-numbered.svg").is_file()
    panel.reject()


def test_rule_dialog_preview_cancel_apply_and_undo(window, monkeypatch):
    from PySide6.QtWidgets import QDialog
    from petrocontour.core import Polygon
    from petrocontour.outline_preview import RuleDialog
    from petrocontour.review_geometry import pixel_area

    w = window
    grain = w.project.add_grain(Polygon(((20, 8), (104, 8), (104, 92), (20, 92))), category="斜长石")
    w._refresh_annotations()
    w.recalculate()
    w._select(grain.id)
    for accepted in (False, True):
        def preview(dialog):
            assert dialog.ratio.value() == 3 and len(dialog.items) == 3
            assert w.project.grains == [grain]
            dialog.angle.setValue(90)
            assert not dialog.apply.isEnabled()
            dialog.refresh()
            assert dialog.apply.isEnabled() and len(dialog.items) == 3
            return QDialog.DialogCode.Accepted if accepted else QDialog.DialogCode.Rejected

        monkeypatch.setattr(RuleDialog, "exec", preview)
        w._choose_rule_split()
        if not accepted:
            assert w.project.grains == [grain]
    assert len(w.project.grains) == 3
    for g in w.project.grains:
        assert "规则细分" in g.review_note and g.category == "斜长石" and not g.confirmed
        assert pixel_area(g.polygon, 160, 100) == 84*28
    w.undo()
    assert w.project.grains == [grain]


def test_copy_and_paste_svg_append_preview_is_reversible(window, monkeypatch):
    from PySide6.QtWidgets import QDialog
    from petrocontour.vector_review import VectorDialog

    class Clipboard:
        def setMimeData(self, value):
            self.data = value

        def mimeData(self):
            return self.data

    w = window
    w._automatic()
    before = list(w.project.grains)
    w._select(before[0].id)
    clipboard = Clipboard()
    monkeypatch.setattr(QApplication, "clipboard", lambda: clipboard)
    QTest.keyClick(w.canvas, Qt.Key.Key_C, Qt.KeyboardModifier.ControlModifier)
    assert b"<path" in bytes(clipboard.data.data("image/svg+xml"))

    def place(d):
        assert len(d.items) == 1 and d.items[0][1] == before[0].polygon
        d.dy.setValue(42)
        d.refresh()
        assert d.items and w.project.grains == before
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(VectorDialog, "exec", place)
    QTest.keyClick(w.canvas, Qt.Key.Key_V, Qt.KeyboardModifier.ControlModifier)
    new = w.project.grains[-1]
    assert len(w.project.grains) == 3 and not new.confirmed
    assert new.polygon.points[0][1] == before[0].polygon.points[0][1] + 42
    assert w.save_current() and load_project(w.project_path).grains == w.project.grains
    w.undo()
    assert w.project.grains == before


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


def test_repeat_automatic_reuses_only_original_geometry_and_releases_on_switch(window, monkeypatch, tmp_path):
    import weakref
    from petrocontour.core import Polygon, analyze

    w = window
    monkeypatch.setattr(QMessageBox, "question", lambda *a: QMessageBox.StandardButton.Yes)
    w._automatic()
    first = w.project.grains[0]
    w._select(first.id)
    w.confirm_selected()
    w._edit_polygon(first.id, [(x + 1, y) for x, y in first.polygon.points])
    edited = w.project.grains[0]
    assert edited.polygon != first.polygon
    w._automatic()
    second = w.project.grains[0]
    assert second.id != first.id and second.polygon is first.polygon and not second.confirmed
    w.undo()
    w.recalculate()
    assert w.project.grains[0] == edited
    assert w._measured == analyze(*w.photo.image.size, w.project.grains, calibration=w.project.calibration,
                                  include_pending=True)
    w.project.roi = Polygon(((5, 5), (70, 5), (70, 90), (5, 90)))
    w._automatic()
    assert len(w.project.grains) == 1 and w.project.grains[0].polygon is not first.polygon
    previous = [weakref.ref(x) for x in (w.photo, w.project, w._review_cache, w.project.grains[0].polygon)]
    path = tmp_path / "another.tif"
    Image.new("RGB", (160, 100), "black").save(path)
    w.dirty = False
    assert w._open_photo(path)
    QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    assert w._automatic_source is None and not w.history and all(ref() is None for ref in previous)


def test_dense_overview_discarded_on_change_and_source_switch(window):
    from petrocontour.core import Polygon, Grain
    from petrocontour.canvas import prepare_paths

    canvas = window.canvas
    polygon = Polygon(((10, 10), (55, 10), (55, 40), (10, 40)))
    grains = [Grain(str(i), polygon, False) for i in range(501)]
    prepared = prepare_paths(grains, (160, 100))
    assert prepared.overview.pixelColor(15, 15).alpha() > 0
    canvas.set_annotations(None, (), prepared=prepared)
    assert canvas._overview is prepared.overview
    canvas.set_colors({grain.id: "#ffffff" for grain in grains})
    assert canvas._overview is None
    canvas.set_annotations(None, (), prepared=prepared)
    canvas.set_image(Image.new("L", (50, 40)))
    assert canvas._overview is None and not canvas._grains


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
        target = table.visualRect(table.model().index(row, 0))
        QTest.mouseClick(table.viewport(), Qt.MouseButton.LeftButton, modifier, target.center())
        QApplication.processEvents()

    choose(0)
    assert w.selection == table.model().index(0, 0).data() == w.project.grains[1].id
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
