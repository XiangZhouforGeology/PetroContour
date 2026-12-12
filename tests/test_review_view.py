import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PIL import Image, ImageOps
from PySide6.QtCore import QPointF
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication, QDialog, QDoubleSpinBox, QMenu, QSpinBox, QWidget

from petrocontour.canvas import AnnotationCanvas
from petrocontour.core import Grain, Polygon, open_image
from petrocontour.review_view import ReviewViewMixin, write_particle_context_png


class _ReviewHost(ReviewViewMixin, QWidget):
    def __init__(self):
        super().__init__()
        self.canvas = AnnotationCanvas(self)
        self.canvas.resize(500, 400)
        image = QImage(1000, 800, QImage.Format.Format_RGB888)
        image.fill(QColor("#202020"))
        self.canvas.set_image(image)
        self.photo = SimpleNamespace(path=Path("岩样.jpg"), width=1000, height=800)
        self.project = SimpleNamespace(sha256="working-image", grains=[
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
        self.host.close()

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

    def test_coordinate_dialog_uses_original_image_bounds(self):
        def accept(dialog):
            x, y = dialog.findChildren(QDoubleSpinBox)
            self.assertEqual((x.maximum(), y.maximum()), (1000.0, 800.0))
            x.setValue(818.25)
            y.setValue(104.375)
            return QDialog.DialogCode.Accepted

        zoom = self.canvas.view_position().zoom
        with patch.object(QDialog, "exec", accept):
            self.host.review_go_to_coordinate()
        position = self.canvas.view_position()
        self.assertAlmostEqual(position.center[0], 818.25)
        self.assertAlmostEqual(position.center[1], 104.375)
        self.assertEqual(position.zoom, zoom)

    def test_remember_restore_center_and_zoom_for_same_image(self):
        self.canvas.center_on((120, 390), 2)
        original = self.canvas.view_position()
        self.host.review_remember_view()
        self.canvas.center_on((18, 570), 1)
        self.host.review_restore_view()
        self.assertEqual(self.canvas.view_position(), original)
        self.host.project.sha256 = "different-image"
        self.canvas.fit_image()
        fitted = self.canvas.view_position()
        self.host.review_restore_view()
        self.assertEqual(self.canvas.view_position(), fitted)

    def test_hidden_unselected_shapes_no_longer_intercept_clicks(self):
        grain = self.host.project.grains[0]
        other = ((400, 100), (500, 100), (500, 200), (400, 200))
        self.canvas.set_annotations(None, ((grain.id, grain.polygon.points), ("G2", other)))
        self.canvas.set_selected("G1")
        self.assertEqual(self.canvas._find_grain(QPointF(450, 150)), "G2")
        menu = QMenu()
        self.host.build_review_view_menu(menu)
        next(item for item in menu.actions() if item.text() == "显示其他颗粒").setChecked(False)
        self.assertIsNone(self.canvas._find_grain(QPointF(450, 150)))
        self.assertEqual(self.canvas._find_grain(QPointF(200, 150)), "G1")

    def test_toggling_fills_reveals_background_but_preserves_selection(self):
        grain = self.host.project.grains[0]
        self.canvas.set_annotations(None, ((grain.id, grain.polygon.points),))
        self.canvas.set_selected(grain.id)
        self.canvas.set_show_labels(False)
        center = self.canvas._to_view((200, 150)).toPoint()
        filled = self.canvas.grab().toImage().pixelColor(center)
        self.canvas.set_annotation_fills(False)
        unfilled = self.canvas.grab().toImage().pixelColor(center)
        self.assertNotEqual(filled, unfilled)
        self.assertEqual(unfilled.name(), "#202020")
        self.assertEqual(self.canvas._find_grain(QPointF(200, 150)), grain.id)

    def test_roi_and_calibration_overlays_toggle_independently(self):
        roi = ((400, 100), (700, 100), (700, 350), (400, 350))
        calibration = ((400, 400), (700, 400))
        self.canvas.set_annotations(roi, (), calibration)
        roi_points = [self.canvas._to_view((x, 100)).toPoint() for x in range(430, 460)]
        scale_point = self.canvas._to_view((500, 400)).toPoint()
        both = self.canvas.grab().toImage()
        self.assertTrue(any(both.pixelColor(point).name() != "#202020" for point in roi_points))
        self.assertNotEqual(both.pixelColor(scale_point).name(), "#202020")
        self.canvas.set_roi_visible(False)
        just_scale = self.canvas.grab().toImage()
        self.assertTrue(all(just_scale.pixelColor(point).name() == "#202020" for point in roi_points))
        self.assertEqual(just_scale.pixelColor(scale_point), both.pixelColor(scale_point))
        self.canvas.set_roi_visible(True)
        self.canvas.set_calibration_visible(False)
        just_roi = self.canvas.grab().toImage()
        self.assertEqual(just_roi.pixelColor(scale_point).name(), "#202020")
        self.assertTrue(any(just_roi.pixelColor(point).name() != "#202020" for point in roi_points))
        self.assertFalse(self.canvas._roi.isEmpty())
        self.assertEqual(self.canvas._calibration, calibration)

    def test_center_on_exact_selected_vertex(self):
        def accept(dialog):
            field = dialog.findChild(QSpinBox)
            self.assertEqual((field.minimum(), field.maximum()), (1, 4))
            field.setValue(2)
            return QDialog.DialogCode.Accepted

        with patch.object(QDialog, "exec", accept):
            self.host.review_focus_vertex()
        self.assertEqual(self.canvas.view_position().center, (300, 100))
        self.assertEqual(self.canvas.view_position().zoom, 4.0)
        self.assertIn("第 2 个顶点", self.host.messages[-1])

    def test_crop_preserves_oriented_original_pixels_and_particle_metadata(self):
        with TemporaryDirectory() as folder:
            source, target = (Path(folder) / name for name in ("原图.tif", "视野.png"))
            image = Image.new("RGB", (30, 40))
            image.putdata([(x % 30, x // 30, x % 251) for x in range(1200)])
            orientation = Image.Exif()
            orientation[274] = 6
            image.save(source, exif=orientation)
            photo = open_image(source)
            grain = Grain("A1", Polygon(((0, 1), (3, 1), (3, 4), (0, 4))))
            bounds = write_particle_context_png(target, photo, grain, padding=2)
            self.assertEqual(bounds, (0, 0, 5, 6))
            with Image.open(target) as result, Image.open(source) as original:
                self.assertEqual(result.tobytes(), ImageOps.exif_transpose(original).crop(bounds).tobytes())
                self.assertEqual(result.size, (5, 6))
                metadata = json.loads(result.info["PetroContour"])
                self.assertEqual(metadata["source"], source.name)
                self.assertEqual(metadata["grain_id"], "A1")
                self.assertEqual(metadata["crop_bounds_px"], list(bounds))
            with self.assertRaises(ValueError):
                write_particle_context_png(source, photo, grain)

    def test_crop_keeps_native_16_bit_values(self):
        with TemporaryDirectory() as folder:
            source, target = (Path(folder) / name for name in ("原图.tif", "视野.png"))
            image = Image.new("I;16", (4, 4))
            image.putpixel((1, 1), 32167)
            image.save(source)
            photo = open_image(source)
            grain = Grain("A1", Polygon(((1, 1), (3, 1), (3, 3), (1, 3))))
            write_particle_context_png(target, photo, grain, padding=0)
            with Image.open(target) as result:
                self.assertEqual(result.getpixel((0, 0)), 32167)
            with self.assertRaisesRegex(ValueError, "内容已变化"):
                write_particle_context_png(target, photo, grain, source_sha256="different-image")
