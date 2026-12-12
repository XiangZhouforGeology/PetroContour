"""User-facing regressions for opening a photograph, editing and learning the controls."""
import json
import os
from dataclasses import replace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PIL import Image
import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QComboBox, QDialog, QFileDialog, QMenuBar, QMessageBox, QPushButton

from petrocontour import ui
from petrocontour.guides import LESSONS, show_guide
from petrocontour.minerals import MINERALS
from petrocontour.project import Project, load_project, photo_sha256, save_project
from petrocontour.project_output import default_directory
from petrocontour.ui import MainWindow


@pytest.fixture
def desk(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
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
