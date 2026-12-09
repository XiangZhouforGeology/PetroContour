import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PIL import Image
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
import pytest

from petrocontour.core import Photo, Polygon
from petrocontour.project import Project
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
