import os
from types import SimpleNamespace
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication, QMenu

from petrocontour.canvas import AnnotationCanvas
from petrocontour.core import Grain, Polygon
from petrocontour.review_view import ReviewViewMixin


class _ReviewHost(ReviewViewMixin):
    def __init__(self):
        self.canvas = AnnotationCanvas()
        self.canvas.resize(500, 400)
        image = QImage(1000, 800, QImage.Format.Format_RGB888)
        image.fill(QColor("#202020"))
        self.canvas.set_image(image)
        self.project = SimpleNamespace(grains=[
            Grain("G1", Polygon(((100, 100), (300, 100), (300, 200), (100, 200)))),
        ])
        self.selection = "G1"
        self.messages = []

    def notice(self, message):
        self.messages.append(message)


class ReviewViewTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.application = QApplication.instance() or QApplication([])

    def setUp(self):
        self.host = _ReviewHost()
        self.canvas = self.host.canvas

    def tearDown(self):
        self.canvas.close()

    def test_focus_particle_with_context(self):
        self.host.review_focus_selected()
        position = self.canvas.view_position()
        self.assertEqual(position.center, (200, 150))
        self.assertAlmostEqual(position.zoom, (500 - 2 * 64) / 200)
        self.assertIn("G1", self.host.messages[-1])

    def test_center_at_original_pixels_via_menu(self):
        menu = QMenu()
        self.host.build_review_view_menu(menu)
        menu.actions()[1].trigger()
        position = self.canvas.view_position()
        self.assertEqual(position.center, (200, 150))
        self.assertEqual(position.zoom, 1.0)

    def test_no_selection_leaves_view_unchanged(self):
        self.host.selection = None
        before = self.canvas.view_position()
        self.host.review_focus_selected()
        self.assertEqual(self.canvas.view_position(), before)
        self.assertTrue(self.host.messages)
