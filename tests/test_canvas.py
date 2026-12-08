import os
from pathlib import Path
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PIL import Image
from PySide6.QtCore import QMimeData, QPoint, QPointF, Qt, QUrl
from PySide6.QtGui import QColor, QDropEvent, QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from petrocontour.canvas import AnnotationCanvas


class AnnotationCanvasTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.application = QApplication.instance() or QApplication([])

    def setUp(self):
        self.canvas = AnnotationCanvas()
        self.canvas.resize(520, 420)
        self.canvas.show()
        self.canvas.activateWindow()
        self.canvas.setFocus()
        self.application.processEvents()

    def tearDown(self):
        self.canvas.close()
        self.application.processEvents()

    def load_image(self):
        source = QImage(400, 300, QImage.Format.Format_RGB888)
        source.fill(QColor("#284852"))
        self.canvas.set_image(source)
        self.application.processEvents()

    def at(self, point):
        return self.canvas._to_view(point).toPoint()

    def click(self, point):
        QTest.mouseClick(self.canvas, Qt.MouseButton.LeftButton, pos=self.at(point))

    def test_empty_canvas_opens_by_button_and_enter(self):
        opens = []
        self.canvas.image_open_requested.connect(lambda: opens.append(True))
        self.canvas.grab()
        QTest.mouseClick(self.canvas, Qt.MouseButton.LeftButton, pos=QPoint(260, 284))
        QTest.keyClick(self.canvas, Qt.Key.Key_Return)
        self.assertEqual(opens, [True, True])

    def test_polygon_coordinates_and_escape(self):
        self.load_image()
        drawn = []
        self.canvas.polygon_drawn.connect(lambda mode, points: drawn.append((mode, points)))
        self.canvas.set_mode("roi")
        for point in ((10, 20), (200, 22), (100, 120)):
            self.click(point)
        QTest.keyClick(self.canvas, Qt.Key.Key_Return)
        self.assertEqual(drawn, [("roi", ((10, 20), (200, 22), (100, 120)))])
        self.canvas.set_mode("grain")
        for point in ((120, 32), (200, 40), (150, 95)):
            self.click(point)
        QTest.keyClick(self.canvas, Qt.Key.Key_Escape)
        QTest.keyClick(self.canvas, Qt.Key.Key_Enter)
        self.assertEqual(len(drawn), 1)

    def test_calibration_in_original_pixel_coordinates(self):
        self.load_image()
        self.canvas.zoom_in()
        self.canvas.zoom_in()
        events = []
        self.canvas.calibration_drawn.connect(events.append)
        self.canvas.set_mode("calibrate")
        first, second = (128, 112), (272, 112)
        self.click(first)
        self.click(first)
        self.assertEqual(events, [])
        self.click(second)
        self.assertEqual(len(events), 1)
        for actual, expected in zip(events[0], (first, second)):
            for actual_axis, expected_axis in zip(actual, expected):
                self.assertAlmostEqual(actual_axis, expected_axis, delta=0.4)

    def test_select_edit_and_delete_with_hole(self):
        self.load_image()
        selected, edits, deletes = [], [], []
        self.canvas.selection_changed.connect(selected.append)
        self.canvas.polygon_edited.connect(lambda identifier, vertices: edits.append((identifier, vertices)))
        self.canvas.deletion_requested.connect(deletes.append)
        exterior = ((25, 30), (100, 30), (100, 100), (25, 100))
        hole = ((50, 50), (75, 50), (75, 75), (50, 75))
        self.canvas.set_annotations(None, (("G01", exterior, (hole,)),))

        self.click((60, 60))
        self.click((30, 45))
        self.assertEqual(selected, [None, "G01"])
        QTest.mousePress(self.canvas, Qt.MouseButton.LeftButton, pos=self.at((25, 30)))
        QTest.mouseMove(self.canvas, self.at((44, 22)))
        QTest.mouseRelease(self.canvas, Qt.MouseButton.LeftButton, pos=self.at((44, 22)))
        self.assertEqual(edits, [("G01", ((44, 22), *exterior[1:]))])
        QTest.keyClick(self.canvas, Qt.Key.Key_Delete)
        self.assertEqual(deletes, ["G01"])

    def test_pan_and_fit_keep_annotations_in_image_frame(self):
        self.load_image()
        before = self.at((128, 100))
        self.canvas.set_mode("pan")
        end = before + QPoint(25, -16)
        QTest.mousePress(self.canvas, Qt.MouseButton.LeftButton, pos=before)
        QTest.mouseMove(self.canvas, end)
        QTest.mouseRelease(self.canvas, Qt.MouseButton.LeftButton, pos=end)
        self.assertEqual(self.at((128, 100)), end)
        self.canvas.fit_image()
        self.assertEqual(self.at((128, 100)), before)

    def test_large_image_preview_and_visible_original_tiles(self):
        source = Image.new("RGB", (5690, 10086), "#214051")
        source.paste("#B23528", (2800, 5000, 2900, 5100))
        self.canvas.set_image(source)
        self.canvas.grab()
        self.assertIsNotNone(self.canvas._preview)
        self.assertFalse(self.canvas._tiles)
        self.canvas.original_size()
        tile_render = self.canvas.grab().toImage()
        self.assertEqual(tile_render.pixelColor(260, 210).name(), "#b23528")
        self.assertTrue(self.canvas._tiles)
        self.assertLessEqual(len(self.canvas._tiles), 4)

    def test_local_photo_drop(self):
        urls = []
        self.canvas.image_file_dropped.connect(urls.append)
        with tempfile.TemporaryDirectory() as folder:
            local_file = Path(folder) / "薄片.jpg"
            mime = QMimeData()
            mime.setUrls([QUrl("https://example.com/remote.jpg"), QUrl.fromLocalFile(str(local_file))])
            event = QDropEvent(
                QPointF(12, 15), Qt.DropAction.CopyAction, mime,
                Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
            )
            self.canvas.dropEvent(event)
            self.assertEqual([Path(path) for path in urls], [local_file])


if __name__ == "__main__":
    unittest.main()
