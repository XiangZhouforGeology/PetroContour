"""End-to-end checks for the desktop shell, task ownership and viewport invalidation."""

from dataclasses import replace
from threading import Event

import pytest
from PIL import Image
from PySide6.QtCore import QEventLoop, QPointF, Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox

from petrocontour.canvas import _overview
from petrocontour.core import Calibration, Photo, Polygon, analyze
from petrocontour.desktop import Finder
from petrocontour.progress import report
from petrocontour.project import Project
from petrocontour.ui import MainWindow


def box(x, y, side=10):
    return Polygon(((x, y), (x+side, y), (x+side, y+side), (x, y+side)))


@pytest.fixture
def desk(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(QMessageBox, "question", lambda *a: QMessageBox.StandardButton.Yes)
    monkeypatch.setattr(QMessageBox, "warning", lambda *a: pytest.fail(str(a[1:])))
    w = MainWindow()
    w.resize(1340, 800)
    w.show()
    app.processEvents()
    frame = Image.new("RGB", (1250, 940))
    frame.paste("white", (13, 14, 79, 95))
    photo = Photo(frame, tmp_path/"slide.jpg", frame.size, 1)
    w._activate(photo, Project(photo.path, image_size=frame.size))
    app.processEvents()
    yield w
    if w.runner.active:
        w.runner.cancel()
        wait_for_task(w)
    w.dirty = False
    w.close()
    app.processEvents()


def wait_for_task(w):
    if w.runner.active:
        loop = QEventLoop()
        timer = QTimer(loop, singleShot=True)
        timer.timeout.connect(loop.quit)
        w.runner.finished.connect(loop.quit)
        timer.start(10000)
        loop.exec()
        w.runner.finished.disconnect(loop.quit)
    assert not w.runner.active
    QApplication.processEvents()


def test_large_button_returns_immediately_and_command_lookup_keeps_the_project(desk):
    w = desk
    w.auto_btn.click()
    assert w.runner.active and w.activity.isVisible() and not w.auto_btn.isEnabled()
    w.navigation.buttons["tasks"].click()
    assert w.deck.currentWidget() is w.records
    wait_for_task(w)
    assert w.records.table.rowCount() == 1 and w.runner.records[0].status == "已完成"
    w.records.back.click()
    assert w.auto_btn.isEnabled() and not w.activity.isVisible()
    assert len(w.project.grains) == 1
    w.page("home")
    w.finder_button.click()
    QApplication.processEvents()
    finder = w.findChild(Finder)
    finder.field.setText("1")
    QTest.keyClick(finder.field, Qt.Key.Key_Return)
    assert w.selection == "G0001" and w.deck.currentWidget() is w.splitter
    w.toggle_focus()
    assert w.sidebar.isHidden() and w.workflow.isHidden()
    w.toggle_focus()
    assert not w.sidebar.isHidden() and not w.workflow.isHidden()
    assert w.dirty


@pytest.mark.parametrize("operation", ["cancel", "edit", "switch", "close", "failed"])
def test_late_result_cannot_overwrite_review_or_replaced_photo(desk, monkeypatch, operation):
    w = desk
    gate = Event()
    original = w.project
    old = original.add_grain(box(2, 3), False)
    w._refresh_annotations()
    w._finish_area_updates()
    w._select(old.id)
    warnings = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: warnings.append(args[-1]))

    def task():
        assert gate.wait(4)
        report("test", 1, 1)
        if operation == "failed":
            raise ValueError("无法处理该图层")
        return [("new", box(25, 25))], {}

    assert w._run_segmentation(task, background=True)
    assert not w._run_segmentation(task, background=True)
    assert w.runner.active
    w.canvas.zoom_in()
    if operation == "cancel":
        w.activity.cancel.click()
    elif operation == "close":
        assert not w.close()
    elif operation == "edit":
        w.confirm_selected()
    elif operation == "switch":
        w._activate(w.photo, Project(w.photo.path, image_size=w.photo.image.size, specimen="other"))
    gate.set()
    wait_for_task(w)
    assert original.grains == [replace(old, confirmed=operation == "edit")]
    if operation == "switch":
        assert not w.project.grains and w.project.specimen == "other"
    if operation == "close":
        assert not w.isVisible()
    assert warnings == (["无法处理该图层"] if operation == "failed" else [])
    assert w.runner.records[0].status == {
        "cancel": "已取消", "close": "已取消", "edit": "已丢弃", "switch": "已丢弃", "failed": "未完成",
    }[operation]


def test_index_order_cache_and_region_repaint_match_fresh_render(desk):
    w = desk
    p, canvas = w.project, w.canvas
    for y in range(11):
        for x in range(50):
            p.add_grain(box(20*x, 20*y, 9), False)
    a = p.add_grain(box(190, 191, 16))
    b = p.add_grain(box(190, 191, 16), False)
    w._refresh_annotations()
    w._finish_area_updates()
    size = w.photo.image.size
    canvas._overview = _overview(canvas._grains, size, canvas._colors)
    assert canvas._find_grain(QPointF(192, 192)) == b.id
    w._select(b.id)
    original = canvas._overview.copy()
    cache = w._review_cache
    seen = []
    w.grain_table.model().modelReset.connect(lambda: seen.append(1))
    w._edit_polygon(b.id, box(580, 210, 14).points)
    assert not w.update_timer.isActive() and not seen
    assert canvas._find_grain(QPointF(192, 192)) == a.id
    assert canvas._find_grain(QPointF(581, 212)) == b.id
    assert canvas._overview != original
    assert canvas._overview == _overview(canvas._grains, size, canvas._colors)
    w.confirm_selected()
    assert w._review_cache is cache and w.analysis == analyze(*size, p.grains)
    assert w._measured == analyze(*size, p.grains, include_pending=True)
    w.undo()
    w.undo()
    assert canvas._overview == original
    assert canvas._find_grain(QPointF(192, 192)) == b.id
    w.redo()
    assert canvas._find_grain(QPointF(581, 212)) == b.id
    canvas.set_review_areas((), 0, [a.id])
    assert canvas._find_grain(QPointF(581, 212)) is None
    assert canvas._find_grain(QPointF(192, 192)) == a.id
    canvas.set_review_areas((), None, None)
    assert canvas._find_grain(QPointF(581, 212)) == b.id


def test_dense_multipart_delete_split_merge_undo_and_model_stay_in_sync(desk):
    w = desk
    p = Project(w.photo.path, image_size=w.photo.image.size, calibration=Calibration(.25, .35, "mm"))
    for i in range(600):
        p.add_grain(box(8 + 18*(i % 55), 10+17*(i//55)), i % 2 == 0)
    w._activate(w.photo, p)
    a, b = p.grains[23], p.grains[66]
    size = w.photo.image.size

    def verify():
        assert not w.update_timer.isActive()
        assert w.analysis == analyze(*size, p.grains, calibration=p.calibration)
        assert w._measured == analyze(*size, p.grains, calibration=p.calibration, include_pending=True)
        assert w._review_pending_ids == [g.id for g in p.grains if not g.confirmed]
        assert tuple(w.canvas._grains) == tuple(g.id for g in p.grains)
        assert [r.grain_id for r in w.grain_table.model().rows] == [g.id for g in p.grains]
        assert w.histogram.values == sorted(m.equivalent_diameter for m in w._measured.measurements if m.major)
        for layer, preview in w.canvas._previews.items():
            assert preview == _overview(w.canvas._grains, size, w.canvas._colors, layer)

    w._select(a.id)
    w.delete_grain(a.id)
    verify()
    w.undo()
    verify()
    multi = Polygon.from_parts([a.polygon, b.polygon])
    w._replace_review_grains(a, {a.id, b.id}, (multi,), "合并")
    verify()
    w._replace_review_grains(w._review_grain(), {a.id}, multi.parts, "拆分")
    verify()
    w._accept_polygon("grain", box(21, 10, 12).points)
    verify()
    w.undo()
    verify()
    w.redo()
    verify()
    w._select_review_row(a.id, [p.grains[10].id, p.grains[25].id])
    w._batch_confirm_review_rows()
    verify()
    w.review_status.setCurrentIndex(w.review_status.findData("pending"))
    pending = w._review_pending_ids[:2]
    w._select(pending[0])
    w._confirm_and_advance()
    assert w.selection == pending[1] and pending[0] not in w._review_pending_ids


def test_dense_filtered_batch_reuses_scene_and_keeps_queue_scope(desk):
    w = desk
    size = w.photo.image.size
    p = Project(w.photo.path, image_size=size)
    for i in range(1400):
        p.add_grain(box(10+16*(i % 70), 20+16*(i//70)), False)
    w._activate(w.photo, p)
    index = w.canvas._index
    preview = w.canvas._previews.copy()
    assert w.grain_table.horizontalHeader().selectionModel() is not w.grain_table.selectionModel()
    w.grain_table.selectAll()
    assert len(w._selected_review_ids()) == 1400
    before = w.canvas.view_position()
    assert w.canvas.fit_grains(iter(w._selected_review_ids()))
    assert w.canvas.view_position() == before
    w._select(None)
    w.review_search.setText("G00")
    w.review_status.setCurrentIndex(w.review_status.findData("pending"))
    w.grain_table.selectAll()
    assert len(w._selected_review_ids()) == 99
    assert not w.review_requeue.isEnabled()
    w._batch_confirm_review_rows()
    assert w.canvas._index is index and w.canvas._previews == preview
    assert len(w._review_rows_by_id) == 0
    assert w.analysis == analyze(*size, p.grains)
    assert sum(g.confirmed for g in p.grains) == 99
    assert all(w.canvas._grains[g.id].confirmed == g.confirmed for g in p.grains)
    w.undo()
    assert w.canvas._index is index and w.canvas._previews == preview
    assert len(w._review_pending_ids) == 99
    assert w.analysis.summary.pending_count == 1400
    w._clear_area_filters()
    w._begin_area()
    w._accept_area(box(0, 0, 328).points)
    selected = set(w._review_scope_ids)
    assert 80 < len(selected) < 1400
    w.grain_table.selectAll()
    w._batch_confirm_review_rows()
    assert not w._review_pending_ids and w.review_requeue.isEnabled()
    assert {g.id for g in p.grains if g.confirmed} == selected
    assert w.analysis == analyze(*size, p.grains)
    w._requeue_selected_review_rows()
    assert set(w._review_pending_ids) == selected
    assert w.analysis.summary.pending_count == 1400
    w._switch_area(None)
    w.grain_table.selectAll()
    w._batch_confirm_review_rows()
    assert w.analysis == w._measured == analyze(*size, p.grains)
    assert not w.review_batch_confirm.isEnabled()
    assert w.review_requeue.isEnabled()
    w.undo()
    assert w.analysis.summary.pending_count == 1400
    assert len(w._selected_review_ids()) == 1400
    p.calibration = Calibration(1.5, 2, "µm")
    w._refresh_annotations()
    assert w._measured == analyze(*size, p.grains, calibration=p.calibration, include_pending=True)
    assert w.canvas._index is index


def test_dense_vector_preview_and_reversible_import(desk, monkeypatch):
    from PySide6.QtWidgets import QDialog
    from petrocontour.outline_export import contour_svg
    from petrocontour.vector_review import VectorDialog

    w = desk
    source = Project(w.photo.path, image_size=w.photo.image.size)
    for i in range(570):
        source.add_grain(box(9+16*(i % 60), 15+16*(i//60)), False, category="斜长石")
    svg = contour_svg(source.grains, source.image_size, labels=True)

    def accept(dialog):
        assert dialog.apply.isEnabled() and len(dialog.preview._grains) == 570
        assert dialog.preview._previews.keys() == {"overlay", "mask"}
        assert w.project.grains == []
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(VectorDialog, "exec", accept)
    w._receive_vectors(lambda: svg)
    assert w.project.grains == source.grains
    assert len(w._selected_review_ids()) == 570
    assert w._measured == analyze(*source.image_size, source.grains, include_pending=True)
    w.undo()
    w._finish_area_updates()
    assert not w.project.grains
    w.redo()
    assert w.project.grains == source.grains


def test_command_from_home_returns_to_editor_before_drawing(desk):
    w = desk
    w.open_demo()
    w.page("home")
    w.navigation.resume.click()
    assert w._page == "image"
    w.page("home")
    f = Finder(w)
    f.field.setText("框选复核区")
    f._apply()
    assert w._page == "image" and w.canvas._mode == "area_box"


def test_worker_waits_for_a_modal_edit_and_rechecks_the_project(desk):
    from PySide6.QtWidgets import QDialog

    w = desk
    gate = Event()

    def work():
        assert gate.wait(3)
        return [("new", box(24, 24))], {}

    assert w._run_segmentation(work, background=True)
    dialog = QDialog(w)
    dialog.open()
    try:
        gate.set()
        assert w.runner.worker.wait(3000)
        QTest.qWait(150)
        assert w.runner.active and not w.project.grains
        w._accept_polygon("grain", box(75, 75).points)
    finally:
        dialog.reject()
    wait_for_task(w)
    assert w.project.grains[0].polygon == box(75, 75)
    assert w.runner.records[0].status == "已丢弃"


def test_full_resolution_gap_search_adds_all_missed_grains_only_once(desk, monkeypatch):
    from PySide6.QtWidgets import QDialog

    w = desk
    frame = Image.new("RGB", (930, 690))
    for x in range(10, 890, 20):
        for y in range(10, 650, 20):
            frame.paste("white", (x, y, x+10, y+10))
    photo = Photo(frame, w.photo.path, frame.size, 1)
    p = Project(photo.path, image_size=frame.size)
    lead = p.add_grain(box(10, 10), True)
    w._activate(photo, p)
    make_form = w._form

    def accept_default(*args):
        dialog, form = make_form(*args)
        monkeypatch.setattr(dialog, "exec", lambda: QDialog.DialogCode.Accepted)
        return dialog, form

    monkeypatch.setattr(w, "_form", accept_default)
    w.suggest()
    assert len(p.grains) == 44*32 and p.grains[0] is lead
    assert w.analysis.summary.pending_count == 44*32-1
    assert w._measured.summary.target_area == 44*32*100
    w.suggest()
    assert len(p.grains) == 44*32 and len(w.history) == 1
    w.undo()
    w._finish_area_updates()
    assert p.grains == [lead]


def test_pending_only_sorted_confirmation_updates_ranks_and_small_window_controls(desk):
    w = desk
    p = Project(w.photo.path, image_size=w.photo.image.size)
    for i in range(850):
        p.add_grain(box(10+16*(i % 70), 20+16*(i//70), 5+i%9), False)
    w._activate(w.photo, p)
    w.resize(1050, 575)
    QApplication.processEvents()
    assert not w.queue_options.isChecked() and w.review_order.isHidden()
    w.queue_options.click()
    w.review_order.setCurrentIndex(2)
    w.review_status.setCurrentIndex(w.review_status.findData("pending"))
    w.queue_options.click()
    assert not w.queue_options.isChecked() and w.review_order.currentIndex() == 2
    expected = list(w._review_pending_ids)
    resets = []
    w.grain_table.model().modelReset.connect(lambda: resets.append(True))
    for i in [427, 0, -1, 7, 1, 83, 0, 0, 0]:
        current = expected.pop(i)
        w._select(current)
        w._confirm_and_advance()
        assert w.selection == expected[0 if i == -1 else i]
        assert w._review_pending_ids == expected
        assert list(w._review_rows_by_id.items()) == [(key, n) for n, key in enumerate(expected)]
    assert not resets
    assert w.analysis == analyze(*w.photo.image.size, p.grains)
    w.undo()
    assert len(w._review_pending_ids) == len(expected)+1
    w.grain_table.selectAll()
    assert w._selected_review_ids() == w._review_pending_ids


def test_switching_a_dense_scene_releases_previous_project_and_can_close_immediately(desk):
    import weakref

    w = desk
    frame = w.photo
    p = Project(frame.path, image_size=frame.image.size)
    for i in range(4200):
        p.add_grain(box(10+12*(i % 80), 10+12*(i//80), 5), False)
    w._activate(frame, p)
    w._select(p.grains[-1].id)
    previous = weakref.ref(p), weakref.ref(p.grains[0]), weakref.ref(w._measured)
    del p
    w._activate(frame, Project(frame.path, image_size=frame.image.size))
    assert w.runner._cleanup_pool is not None
    assert not w.canvas._grains and not w.grain_table.model().rows and not w.history
    assert w.close()
    assert all(ref() is None for ref in previous)
