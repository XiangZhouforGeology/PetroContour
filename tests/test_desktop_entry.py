"""User-facing regressions for opening a photograph, editing and learning the controls."""
import json
import os
from dataclasses import replace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PIL import Image
import pytest
from PySide6.QtCore import QPoint, QSettings, Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QAbstractButton, QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox,
    QDoubleSpinBox, QFileDialog, QLabel, QMenuBar, QMessageBox, QPushButton,
)

from petrocontour import theme, ui
from petrocontour.core import Calibration
from petrocontour.guides import LESSONS, show_guide
from petrocontour.minerals import MINERALS
from petrocontour.project import Project, load_project, photo_sha256, save_project
from petrocontour.project_output import default_directory
from petrocontour.ui import MainWindow


@pytest.fixture
def desk(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    settings = QSettings(str(tmp_path / "appearance.ini"), QSettings.Format.IniFormat)
    monkeypatch.setattr(theme, "preferences", lambda: settings)
    window = MainWindow()
    window.resize(1060, 700)
    window.show()
    app.processEvents()
    photo = tmp_path / "照片 01.斜长石.tif"
    image = Image.new("L", (120, 80), 55)
    image.paste(175, (12, 12, 41, 37))
    image.paste(178, (70, 46, 107, 69))
    image.save(photo)
    monkeypatch.setattr(QMessageBox, "warning", lambda _, title, reason: pytest.fail(f"{title} {reason}"))
    monkeypatch.setattr(QMessageBox, "question", lambda *a: QMessageBox.StandardButton.Cancel)
    yield window, photo
    window.dirty = False
    window.close()
    app.processEvents()


def test_drop_creates_project_and_restores_mineral_review_and_results(desk):
    window, photo = desk
    assert window.sidebar.currentIndex() == 0
    sidecar = photo.with_suffix(".pcproj")
    digest = photo_sha256(photo)
    window.canvas.image_file_dropped.emit(str(photo))
    assert window.sidebar.currentIndex() == 1
    assert window.project_path == sidecar and not window.dirty
    assert load_project(sidecar) == window.project
    assert not default_directory(photo).exists()
    window.target.setCurrentIndex(window.target.findText("斜长石"))
    assert window.dirty and window.project.target == "斜长石"
    window.auto_btn.click()
    assert window._last_result.metadata["input"]["target"] == "斜长石"
    assert all(g.category == "亮颗粒" for g in window.project.grains)
    window._set_categories({window.project.grains[0].id}, "斜长石")
    window.export_btn.click()
    assert not window.dirty and window.project_path == sidecar
    snapshot = default_directory(photo) / "project.pcproj"
    assert load_project(sidecar) == load_project(snapshot) == window.project
    window.target.setEditText("斜长石 · 斑晶")
    assert window.save_current()
    assert load_project(snapshot).target == "斜长石"
    assert window._open_photo(photo)
    assert window.target.currentText() == window.project.target == "斜长石 · 斑晶"
    assert window.project.grains[0].category == "斜长石"
    assert photo_sha256(photo) == digest


def test_mineral_substring_custom_and_category_picker(desk, monkeypatch):
    w, photo = desk
    assert w._open_photo(photo)
    assert w.target.isEditable() and w.target.currentText() == ""
    assert len(set(MINERALS)) == len(MINERALS) >= 30
    assert {"斜长石", "单斜辉石", "石英", "钾长石", "橄榄石", "磷灰石"} <= set(MINERALS)
    w.target.completer().setCompletionPrefix("辉石")
    assert w.target.completer().completionCount() >= 3
    w.target.setEditText("Pl-1")
    w.auto_btn.click()
    w._select(w.project.grains[0].id)

    def accept(dialog):
        choice = dialog.findChild(QComboBox, "mineralPicker")
        assert dialog.findChild(QAbstractButton, "info_target") is None
        assert choice.findText("Pl-1") >= 0 and choice.findText("磷灰石") >= 0
        assert choice.currentText() == "亮颗粒"
        choice.setCurrentText("磷灰石")
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(QDialog, "exec", accept)
    w.category_btn.click()
    assert [g.category for g in w.project.grains] == ["磷灰石", "亮颗粒"]
    assert w.project.target == "Pl-1"
    w.undo()
    assert w.project.grains[0].category == "亮颗粒"


def _expand(field):
    QTest.mouseClick(field, Qt.MouseButton.LeftButton, pos=QPoint(field.width() - 10, field.height() // 2))
    QApplication.processEvents()
    assert field.view().isVisible()
    return field.view()


def _click_option(view, row, *, info=False):
    index = view.model().index(row, 0)
    view.scrollTo(index)
    QApplication.processEvents()
    rect = view.visualRect(index)
    assert rect.height() >= 28 and rect.right() < view.viewport().width()
    point = QPoint(rect.right() - 16, rect.center().y()) if info else rect.center()
    QTest.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=point)
    QApplication.processEvents()


def test_first_launch_quick_clicks_seed_only_the_first_new_project(desk):
    w, photo = desk
    assert w.target.isEnabled() and w.illumination.isEnabled()
    assert not w.auto_btn.isEnabled() and not w.save_btn.isEnabled()
    for field, name in [(w.target, "普通辉石"), (w.illumination, "正交偏光（XPL）")]:
        activated = []
        field.textActivated.connect(activated.append)
        view = _expand(field)
        _click_option(view, field.findText(name))
        assert not view.isVisible() and activated == [name] and field.currentText() == name
    assert w.project is None and not w.dirty and not photo.with_suffix(".pcproj").exists()
    w.canvas.image_file_dropped.emit(str(photo))
    saved = load_project(w.project_path)
    assert saved == w.project and not w.dirty
    assert (saved.target, saved.illumination) == ("普通辉石", "正交偏光（XPL）")
    second = photo.with_name("另一张照片.png")
    Image.new("L", (80, 60)).save(second)
    assert w._open_photo(second)
    assert (w.project.target, w.project.illumination) == ("", "")


@pytest.mark.parametrize("legacy", [False, True])
def test_preselection_never_replaces_existing_records(desk, legacy):
    w, photo = desk
    saved = Project(photo, photo_sha256(photo), (120, 80), (120, 80), specimen="已有样品",
                    target="黑云母" if legacy else "", illumination="单偏光（PPL）")
    path = default_directory(photo) / "project.pcproj" if legacy else photo.with_suffix(".pcproj")
    path.parent.mkdir(exist_ok=True)
    save_project(path, saved)
    before = path.read_bytes()
    w.target.setEditText("Fe 富集区")
    w.illumination.setCurrentText("反射光")
    assert w._open_photo(photo) and w.project == saved and not w.dirty
    assert (w.target.currentText(), w.illumination.currentText()) == (saved.target, saved.illumination)
    assert path.read_bytes() == before


def test_each_popup_row_has_its_own_read_only_notes_and_returns_to_the_row(desk):
    from petrocontour.controls import FieldHelp
    from petrocontour.mineral_notes import MINERAL_NOTES, OBSERVATION_NOTES

    w, photo = desk
    assert w._open_photo(photo)
    for field, entries in ((w.target, MINERAL_NOTES), (w.illumination, OBSERVATION_NOTES)):
        original = field.currentText()
        view = _expand(field)
        for row, (name, entry) in enumerate(entries.items()):
            _click_option(view, row, info=True)
            dialog = QApplication.activeModalWidget()
            assert isinstance(dialog, FieldHelp) and dialog.browser.currentText() == name
            assert not view.isVisible() and dialog.subtitle.text() == entry.subtitle
            dialog.findChild(QPushButton, "primary").click()
            QApplication.processEvents()
            assert view.isVisible() and view.currentIndex().data() == name
            assert view.viewport().rect().contains(view.visualRect(view.currentIndex()).center())
            assert field.currentText() == original and not w.dirty
        field.hidePopup()
    assert w.project == load_project(w.project_path)


def test_empty_prompt_and_filtered_completion_notes_preserve_search_and_selection(desk):
    w, photo = desk
    edit = w.target.lineEdit()
    QTest.mouseClick(edit, Qt.MouseButton.LeftButton)
    view = w.target.completer().popup()
    assert view.isVisible() and view.model().rowCount() == len(MINERALS)
    edit.insert("辉石")
    QApplication.processEvents()
    names = [view.model().index(i, 0).data() for i in range(view.model().rowCount())]
    assert names == [name for name in MINERALS if "辉石" in name]
    row = names.index("普通辉石")
    _click_option(view, row, info=True)
    dialog = QApplication.activeModalWidget()
    assert dialog.browser.currentText() == "普通辉石"
    dialog.accept()
    QApplication.processEvents()
    assert view.isVisible() and edit.text() == "辉石" and view.model().rowCount() == len(names)
    _click_option(view, row)
    assert edit.text() == "普通辉石" and not view.isVisible()
    w.target.lineEdit().clear_button.click()
    assert w._open_photo(photo) and w.project.target == ""


def test_popup_keyboard_help_and_cancel_do_not_commit_the_highlight(desk):
    w, _ = desk
    w.illumination.setCurrentIndex(1)
    view = _expand(w.illumination)
    QTest.keyClick(view, Qt.Key.Key_Down)
    QTest.keyClick(view, Qt.Key.Key_F1)
    dialog = QApplication.activeModalWidget()
    assert dialog.browser.currentText() == "正交偏光（XPL）"
    dialog.reject()
    QApplication.processEvents()
    assert w.illumination.currentIndex() == 1 and not view.isVisible()
    view = _expand(w.illumination)
    QTest.keyClick(view, Qt.Key.Key_Down)
    QTest.keyClick(view, Qt.Key.Key_Return)
    assert w.illumination.currentIndex() == 2


def test_category_row_help_respects_custom_names_and_separate_click_targets(desk, monkeypatch):
    w, photo = desk
    w.target.setEditText("Fe 富集区")
    assert w._open_photo(photo)
    w.auto_btn.click()
    w._select(w.project.grains[0].id)
    original = list(w.project.grains)

    def browse(dialog):
        dialog.show()
        QApplication.processEvents()
        field = dialog.findChild(QComboBox, "mineralPicker")
        view = _expand(field)
        row = field.findText("Fe 富集区")
        rect = view.visualRect(view.model().index(row, 0))
        QTest.mousePress(view.viewport(), Qt.MouseButton.LeftButton, pos=QPoint(rect.right() - 16, rect.center().y()))
        QTest.mouseRelease(view.viewport(), Qt.MouseButton.LeftButton, pos=rect.center())
        assert view.isVisible() and field.currentText() == original[0].category
        _click_option(view, row, info=True)
        notes = QApplication.activeModalWidget()
        assert notes.parentWidget() is dialog and "Fe 富集区" in notes.browser.currentText()
        notes.reject()
        assert field.currentText() == original[0].category
        dialog.reject()
        return QDialog.DialogCode.Rejected

    monkeypatch.setattr(QDialog, "exec", browse)
    w._assign_category()
    assert w.project.grains == original and w.project.target == "Fe 富集区"


def test_existing_incompatible_and_broken_projects_survive_import(desk):
    w, photo = desk
    primary = photo.with_suffix(".pcproj")
    primary.write_bytes(b"do not replace")
    other = photo.with_name(photo.name + ".pcproj")
    save_project(other, Project(photo, "0"*64, (120, 80)))
    before = other.read_bytes()
    assert w._open_photo(photo)
    assert w.project_path.name == photo.name + "-2.pcproj"
    w.target.setCurrentText("方解石")
    assert w.save_current() and w._open_photo(photo)
    assert w.project.target == "方解石"
    assert other.read_bytes() == before and primary.read_bytes() == b"do not replace"
    with pytest.raises(FileExistsError):
        save_project(primary, w.project, create_only=True)


def test_same_stem_and_altered_source_have_independent_projects(desk):
    w, photo = desk
    assert w._open_photo(photo)
    sidecar = w.project_path
    w.target.setEditText("石英")
    assert w.save_current()
    second = photo.with_suffix(".png")
    Image.new("L", (120, 80)).save(second)
    assert w._open_photo(second)
    assert w.project_path != sidecar and not w.project.target
    Image.new("L", (120, 80), 120).save(photo)
    assert w._open_photo(photo)
    assert w.project_path != sidecar and not w.project.target
    assert load_project(sidecar).target == "石英"


def test_legacy_result_snapshot_is_resumed_without_modifying_it(desk):
    w, photo = desk
    old = Project(photo, photo_sha256(photo), (120, 80), (120, 80), specimen="旧编号", target="黑云母")
    folder = default_directory(photo)
    folder.mkdir()
    snapshot = folder / "project.pcproj"
    save_project(snapshot, old)
    record = snapshot.read_bytes()
    assert w._open_photo(photo)
    assert w.project_path == photo.with_suffix(".pcproj") and w.project == old
    assert load_project(w.project_path) == old
    assert snapshot.read_bytes() == record


def test_read_only_photo_directory_can_use_save_as(desk, monkeypatch):
    w, photo = desk
    def blocked(*args):
        raise PermissionError("read only")

    monkeypatch.setattr(ui, "open_photo_project", blocked)
    assert w._open_photo(photo)
    assert w.project_path is None and w.dirty and "另选目录" in w.message.text()
    destination = photo.parent / "新目录" / "自定义.pcproj"
    destination.parent.mkdir()
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args: (str(destination), ""))
    assert w.save_current() and w.project_path == destination
    assert load_project(destination) == w.project
    assert not photo.with_suffix(".pcproj").exists()


def test_external_edits_are_preserved_and_dirty_close_can_be_cancelled(desk, monkeypatch):
    w, photo = desk
    assert w._open_photo(photo)
    external = replace(w.project, specimen="由同事保存的工程")
    save_project(w.project_path, external)
    w.target.setCurrentText("石英")
    errors = []
    monkeypatch.setattr(QMessageBox, "warning", lambda _, title, reason: errors.append(reason))
    assert not w.save_current() and "其他位置" in errors[-1]
    w.auto_btn.click()
    w.export_btn.click()
    assert not default_directory(photo).exists() and load_project(w.project_path) == external
    w.bar.close_button.click()
    assert w.isVisible() and w.dirty


def test_opening_invalid_pixels_creates_no_file_and_keeps_previous_project(desk, monkeypatch):
    w, photo = desk
    assert w._open_photo(photo)
    prior = w.project
    invalid = photo.parent / "损坏.png"
    invalid.write_bytes(b"not a photo")
    monkeypatch.setattr(QMessageBox, "warning", lambda *a: None)
    assert not w._open_photo(invalid)
    assert w.project is prior and not invalid.with_suffix(".pcproj").exists()


def test_frameless_navigation_resize_maximize_and_restore(desk):
    w, _ = desk
    assert w.windowFlags() & Qt.WindowType.FramelessWindowHint
    assert not w.findChildren(QMenuBar)
    assert len(w.bar._edges) == 8 and all(e.isVisible() for e in w.bar._edges)
    assert w.more_button.menu() and w.history_action and w.review_workspace_menu
    QTest.mouseDClick(w.bar, Qt.MouseButton.LeftButton, pos=QPoint(42, 25))
    QApplication.processEvents()
    assert w.isMaximized() and w.bar.max_button.accessibleName() == "还原"
    assert all(not e.isVisible() for e in w.bar._edges)
    w.bar.max_button.click()
    QApplication.processEvents()
    assert not w.isMaximized() and w.bar.max_button.accessibleName() == "最大化"
    w.bar.min_button.click()
    assert w.isMinimized()
    w.showNormal()


def test_guides_switch_illustrations_without_editing_and_return_to_work(desk):
    w, photo = desk
    assert w._open_photo(photo)
    original = w.project
    for key in LESSONS:
        guide = show_guide(w, key)
        QApplication.processEvents()
        assert guide.isVisible() and guide.diagram.topic == key
        guide.switches.button(0).click()
        first = guide.diagram.grab().toImage()
        guide.switches.button(1).click()
        assert first != guide.diagram.grab().toImage()
        assert all(label.text() for label in guide.instructions)
    guide.bar.close_button.click()
    assert not guide.isVisible() and w.project is original and not w.dirty
    w.findChild(QPushButton, "guideLink").click()
    assert w._guide.isVisible()
    assert w.project == load_project(w.project_path)


def test_shortcuts_coexist_with_custom_mineral_input(desk):
    w, photo = desk
    assert w._open_photo(photo)
    w.activateWindow()
    edit = w.target.lineEdit()
    edit.setFocus()
    QApplication.processEvents()
    QTest.keyClicks(edit, "grshv")
    assert w.project.target == "grshv" and w.canvas._mode == "select"
    w.canvas.setFocus()
    QTest.keyClick(w.canvas, Qt.Key.Key_S, Qt.KeyboardModifier.ControlModifier)
    assert not w.dirty and load_project(w.project_path).target == "grshv"
    QTest.keyClick(w.canvas, Qt.Key.Key_F1)
    assert w._guide.isVisible() and w._guide.diagram.topic == "scale"


def test_center_first_show_and_remember_user_position_during_session(desk):
    w, _ = desk
    delta = w.frameGeometry().center() - w.screen().availableGeometry().center()
    assert delta.manhattanLength() <= 2
    w.move(42, 33)
    position = w.pos()
    w.hide()
    w.show()
    QApplication.processEvents()
    assert w.pos() == position


def test_clear_mineral_button_inside_editor_and_reselect(desk):
    w, photo = desk
    assert w._open_photo(photo)
    edit = w.target.lineEdit()
    clear = edit.findChild(QAbstractButton, "clearMineral")
    for value in ["普通辉石", "Fe 富集区域", "普通辉石"]:
        w.target.setCurrentText(value)
        QApplication.processEvents()
        assert clear.isVisible() and edit.rect().contains(clear.geometry())
        assert clear.height() >= 16 and edit.textMargins().right() >= clear.width()
        QTest.mouseClick(clear, Qt.MouseButton.LeftButton)
        assert w.project.target == "" and not clear.isVisible() and w.target.currentIndex() == -1
    w.target.setCurrentIndex(w.target.findText("普通辉石"))
    assert w.project.target == "普通辉石"


@pytest.mark.parametrize(("topic", "expected"), [
    ("target", "Plagioclase"), ("illumination", "XPL"), ("spacing", "0.5"),
    ("automatic", "20 px²"), ("mask", "单通道"),
])
def test_context_help_opens_local_popups_without_changing_the_project(desk, topic, expected):
    w, photo = desk
    assert w._open_photo(photo)
    trigger = w.findChild(QAbstractButton, "info_" + topic)
    if topic in ("target", "illumination"):
        assert trigger is None
        field = getattr(w, topic)
        row = field.findText("斜长石") if topic == "target" else 0
        _click_option(_expand(field), row, info=True)
    else:
        QTest.mouseClick(trigger, Qt.MouseButton.LeftButton)
    QApplication.processEvents()
    dialog = w.findChild(QDialog, "fieldHelp")
    assert dialog.isVisible()
    assert any(expected in line.text() for line in dialog.findChildren(QLabel))
    dialog.reject()
    assert not w.dirty and w.project == load_project(w.project_path)


def test_spacing_popup_linking_units_cancel_undo_and_save(desk):
    w, photo = desk
    assert w._open_photo(photo)
    captured = []

    def set_spacing():
        dialog = QApplication.activeModalWidget()
        if not isinstance(dialog, QDialog):
            return
        try:
            x, y = dialog.findChildren(QDoubleSpinBox)
            same = dialog.findChild(QCheckBox)
            x.setValue(0.5)
            linked = same.isChecked() and not y.isEnabled() and y.value() == 0.5
            same.click()
            y.setValue(0.7)
            captured.append((linked, y.isEnabled()))
            dialog.findChild(QComboBox).setCurrentText("mm")
            ok = dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok)
            QTest.mouseClick(ok, Qt.MouseButton.LeftButton)
        finally:
            if dialog.isVisible():
                dialog.reject()

    QTimer.singleShot(0, set_spacing)
    QTest.mouseClick(w.spacing_btn, Qt.MouseButton.LeftButton)
    assert captured == [(True, True)]
    assert w.project.calibration == Calibration(0.5, 0.7, "mm")
    assert w.project.calibration_line is None and w.dirty
    w.undo()
    assert w.project.calibration is None
    w.redo()
    assert w.save_current()
    assert load_project(w.project_path).calibration == Calibration(0.5, 0.7, "mm")


def test_form_instructions_render_and_cancel_without_editing(desk, monkeypatch):
    w, photo = desk
    assert w._open_photo(photo)
    dialogs = []

    def cancel(dialog):
        dialogs.append(dialog.windowTitle())
        return QDialog.DialogCode.Rejected

    monkeypatch.setattr(QDialog, "exec", cancel)
    monkeypatch.setattr(QFileDialog, "getOpenFileNames", lambda *args: ([str(photo)], ""))
    w.spacing_btn.click()
    w.suggest_btn.click()
    w.find_action.trigger()
    w.mask_btn.click()
    assert dialogs == ["输入每个像素代表的实际长度", "按亮度或颜色分割", "在缩略图中补找颗粒", "导入分割掩膜"]
    assert not w.dirty and w.project == load_project(w.project_path)


def test_layer_buttons_and_pan_allow_comparison_without_losing_draft(desk):
    w, photo = desk
    assert w._open_photo(photo)
    assert not isinstance(w.layer, QComboBox) and w.splitter.handleWidth() >= 14
    assert w.tools["pan"].parentWidget() is w.layer.parentWidget()
    w.tools["pan"].click()
    assert w.canvas._mode == "pan"
    w.tools["grain"].click()
    QTest.mouseClick(w.canvas, Qt.MouseButton.LeftButton, pos=w.canvas._to_view((25, 20)).toPoint())
    draft = list(w.canvas._draft)
    assert draft
    for index, value in [(0, "original"), (2, "mask"), (1, "overlay")]:
        QTest.mouseClick(w.layer.group.button(index), Qt.MouseButton.LeftButton)
        assert w.layer.currentData() == w.canvas._layer == value
        assert w.canvas._draft == draft and w.canvas._mode == "grain"
    assert not w.dirty


def test_themes_persist_across_examples_and_about_contact_is_clickable(desk):
    w, photo = desk
    assert w._open_photo(photo)
    assert w.theme_key == "porcelain" and len(w.theme_button.items) >= 4
    example = w.open_example()
    sheets = set()
    for key, action in w.theme_button.items.items():
        action.trigger()
        assert w.theme_key == example.theme_key == theme.current_theme() == key
        sheets.add(w.styleSheet())
    assert len(sheets) == len(theme.THEMES)
    example.close()
    new = MainWindow()
    assert new.theme_key == w.theme_key
    new.close()
    w.author.click()
    dialog = w.findChild(QDialog, "softwareInfo")
    labels = dialog.findChildren(QLabel)
    assert any("中国地质大学（武汉）" in line.text() and "周翔" in line.text() for line in labels)
    assert any("mailto:zhouxiang@cug.edu.cn" in line.text() and line.openExternalLinks() for line in labels)
    dialog.reject()
    assert not w.dirty


@pytest.mark.parametrize("width", [1050, 1150, 1260, 1450])
def test_single_row_image_toolbar_and_embedded_help_hit_targets(desk, width):
    w, photo = desk
    assert w._open_photo(photo)
    w.target.setCurrentText("普通辉石")
    w.resize(width, 700)
    QApplication.processEvents()
    bar = w.image_bar
    items = [bar.layer, bar.title, bar.pan, bar.buttons[0], bar.zoom, *bar.buttons[1:]]
    assert all(not item.width() or bar.rect().contains(item.geometry()) for item in items)
    assert all(a.geometry().right() < b.geometry().left() for a, b in zip(items, items[1:]))
    for button in [*w.layer.group.buttons(), *bar.buttons, bar.pan]:
        assert button.width() >= button.fontMetrics().horizontalAdvance(button.text())
        assert abs(button.mapTo(bar, button.rect().center()).y() - bar.rect().center().y()) <= 2
    for key, field in [("automatic", w.auto_btn),
                       ("spacing", w.spacing_btn), ("mask", w.mask_btn)]:
        info = w.findChild(QAbstractButton, "info_" + key)
        assert info.parentWidget() is field.parentWidget()
        assert field.geometry().contains(info.geometry())
        assert w.childAt(info.mapTo(w, info.rect().center())) is info
    for key in ("target", "illumination"):
        assert w.findChild(QAbstractButton, "info_" + key) is None
    clear = w.target.lineEdit().clear_button
    assert clear.mapTo(w.target, QPoint(clear.width(), 0)).x() < w.target.width() - 22


def test_browse_all_minerals_and_observations_without_editing_desk(desk):
    from petrocontour.controls import FieldHelp
    from petrocontour.mineral_notes import MINERAL_NOTES, OBSERVATION_NOTES

    w, photo = desk
    assert w._open_photo(photo)
    w.target.setCurrentText("普通辉石")
    w.illumination.setCurrentText("背散射电子（BSE）")
    assert w.save_current()
    assert len(MINERAL_NOTES) == 32 and len(OBSERVATION_NOTES) == 6
    for control, entries in ((w.target, MINERAL_NOTES), (w.illumination, OBSERVATION_NOTES)):
        assert tuple(control.itemText(i) for i in range(control.count())) == tuple(entries)
        _click_option(_expand(control), control.findText(control.currentText()), info=True)
        dialog = QApplication.activeModalWidget()
        assert isinstance(dialog, FieldHelp) and dialog.browser.currentText() == control.currentText()
        assert not control.view().isVisible()
        texts = set()
        for name, entry in entries.items():
            dialog.browser.setCurrentText(name)
            QApplication.processEvents()
            assert dialog.subtitle.text() == entry.subtitle and dialog.note.text() == entry.note
            assert tuple((title.text(), body.text()) for title, body in dialog.sections) == entry.sections
            assert dialog.height() <= 570
            for _, paragraph in dialog.sections:
                assert paragraph.height() >= paragraph.heightForWidth(paragraph.width()) - 2
            texts.add(dialog.sections[-1][1].text())
        assert len(texts) == len(entries)
        dialog.reject()
        QApplication.processEvents()
    assert not w.dirty and w.project == load_project(w.project_path)


def test_custom_mineral_and_preimport_help_are_safe(desk):
    w, photo = desk
    assert not w.auto_btn.isEnabled()
    w.findChild(QAbstractButton, "info_automatic").click()
    assert QApplication.activeModalWidget().windowTitle() == "一键分割并计算"
    QApplication.activeModalWidget().reject()
    QApplication.processEvents()
    assert w._open_photo(photo)
    w.target.setCurrentText("Fe 富集区")
    QApplication.processEvents()
    _click_option(_expand(w.target), 0, info=True)
    dialog = QApplication.activeModalWidget()
    dialog.browser.setCurrentIndex(0)
    assert any("Fe 富集区" in label.text() for label in dialog.findChildren(QLabel))
    dialog.reject()
    assert w.project.target == "Fe 富集区" and not w.project.grains


def test_rounded_workspace_and_popups_have_opaque_content_and_square_maximized_frame(desk):
    w, _ = desk

    def alpha(widget, x, y):
        image = widget.grab().toImage()
        return image.pixelColor(x, y).alpha()

    assert alpha(w, 0, 0) == 0 and alpha(w, 20, 10) == 255
    w.showMaximized()
    QApplication.processEvents()
    assert alpha(w, 0, 0) == 255
    w.showNormal()
    QApplication.processEvents()
    assert alpha(w, 0, 0) == 0
    _click_option(_expand(w.illumination), 2, info=True)
    dialog = QApplication.activeModalWidget()
    assert alpha(dialog, 0, 0) == 0 and alpha(dialog, 10, 35) == 255
    dialog.reject()


def test_practice_comparison_is_read_only_and_tracks_current_outline(desk, monkeypatch):
    from petrocontour.canvas import _path
    from petrocontour.practice import PHOTO, PracticeComparison

    w, photo = desk
    w.open_demo()
    template = PHOTO.with_suffix(".pcproj")
    original = load_project(template)
    assert w.project == original and w.project_path is None and w.selection == "G0001"
    assert w.compare_btn.isVisible()
    for grain in original.grains:
        w._select(grain.id)
        w.compare_btn.click()
        QApplication.processEvents()
        dialog = QApplication.activeModalWidget()
        assert isinstance(dialog, PracticeComparison) and len(dialog.panes) == 3
        assert all(pane.isVisible() and not pane.partial for pane in dialog.panes)
        before = [pane.grab().toImage() for pane in dialog.panes]
        dialog.toggle.click()
        for pane, image in zip(dialog.panes, before):
            assert not pane.show_outline and pane.grab().toImage() != image
        dialog.reject()
        QApplication.processEvents()
        assert w.project == original and not w.dirty and w.selection == grain.id

    points = list(original.grains[-1].polygon.points)
    x, y = points[0]
    points[0] = (x, y - 3)
    w._edit_polygon("G0004", tuple(points))
    w.compare_btn.click()
    dialog = QApplication.activeModalWidget()
    assert all(pane.outline == _path(points) for pane in dialog.panes)
    dialog.reject()
    assert w.dirty and not w.project.grains[-1].confirmed
    with monkeypatch.context() as guard:
        guard.setattr(ui, "save_project", lambda *_: pytest.fail("attempt to overwrite packaged project"))
        with pytest.raises(ValueError, match="另存"):
            w._write_project(template)
    w._write_project(photo.parent / "修订副本.pcproj")
    assert load_project(w.project_path) == w.project and load_project(template) == original
    w._open_project(template)
    assert w.project_path is None and w.project == original
    assert w._open_photo(photo) and w.compare_btn.isHidden()


def test_overview_preserves_small_grain_and_all_editable_vertices(desk, monkeypatch):
    w, _ = desk
    w.open_demo()
    w._select("G0004")
    canvas = w.canvas
    canvas.fit_image()
    grain = w.project.grains[-1]
    marks = []
    monkeypatch.setattr(canvas, "_draw_point", lambda painter, point, color, radius: marks.append(point))
    canvas.set_calibration_visible(False)
    canvas.grab()
    assert not marks
    first = canvas._to_view(grain.polygon.points[0])
    canvas._refresh_cursor(first)
    canvas.grab()
    assert marks == [first]
    marks.clear()
    canvas._refresh_cursor()
    w.focus_btn.click()
    canvas.grab()
    assert len(marks) > 1
    assert all(canvas._vertex_at(canvas._to_view(p)) == i for i, p in enumerate(grain.polygon.points))
    assert not w.dirty
