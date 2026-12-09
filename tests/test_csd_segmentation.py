import unittest

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

from petrocontour.core import Calibration, Polygon, _mask
from petrocontour.csd_segmentation import SegmentationConfig, SegmentationLimitError, segment_grains


def box(left, top, right, bottom):
    return ((left, top), (right, top), (right, bottom), (left, bottom))


SCALE = Calibration(0.01, 0.02, "mm")


class SegmentationTests(unittest.TestCase):
    def test_roi_coordinates_physical_area_and_partial_grain(self):
        image = Image.new("L", (40, 30), 10)
        brush = ImageDraw.Draw(image)
        brush.rectangle((10, 10, 13, 13), fill=180)
        brush.rectangle((2, 4, 5, 7), fill=220)
        brush.point((20, 9), fill=220)
        brush.rectangle((21, 11, 26, 16), fill=230)
        brush.rectangle((30, 5, 36, 7), fill=230)
        roi = Polygon(box(4, 2, 29, 25))
        config = SegmentationConfig(threshold=180, min_area_px=4, max_area_px=25)
        result = segment_grains(image, roi, SCALE, config)

        diag = result.diagnostics
        self.assertEqual((diag.roi_pixels, diag.components, diag.foreground_pixels), (575, 4, 61))
        self.assertEqual((diag.rejected_small, diag.rejected_large, diag.accepted_pixels), (1, 1, 24))
        self.assertEqual((diag.complete_components, diag.edge_components), (1, 1))
        self.assertEqual(diag.evidence, "segmentation-dependent")
        self.assertEqual(result.roi, roi)
        self.assertEqual(result.calibration, SCALE)
        self.assertEqual(result.config, config)
        edge, complete = result.analysis.measurements
        self.assertEqual((edge.status, complete.status), ("edge", "complete"))
        self.assertIsNone(edge.major)
        self.assertIsNotNone(complete.major)
        self.assertAlmostEqual(complete.area, 0.0032)
        self.assertAlmostEqual(complete.centroid_x, 0.12)
        self.assertAlmostEqual(complete.centroid_y, 0.24)
        self.assertAlmostEqual(result.analysis.summary.area_fraction, 24 / 575)

    def test_dark_includes_exact_threshold_and_excludes_roi_hole(self):
        image = Image.new("L", (30, 30), 160)
        brush = ImageDraw.Draw(image)
        brush.rectangle((3, 3, 6, 6), fill=20)
        brush.rectangle((12, 12, 15, 15), fill=20)
        brush.point((7, 6), fill=21)
        roi = Polygon(box(1, 1, 29, 29), (box(10, 10, 18, 18),))
        result = segment_grains(image, roi, SCALE, SegmentationConfig("dark", 20, 1))
        self.assertEqual(result.diagnostics.roi_pixels, 28**2 - 8**2)
        self.assertEqual(result.diagnostics.foreground_pixels, 16)
        self.assertEqual(result.diagnostics.accepted_components, 1)
        self.assertEqual(result.analysis.summary.complete_count, 1)

    def test_warm_signed_chroma_selects_red_condition_at_threshold(self):
        image = Image.new("RGB", (40, 15), (100, 100, 100))
        brush = ImageDraw.Draw(image)
        brush.rectangle((2, 4, 4, 6), fill=(110, 50, 40))
        brush.rectangle((8, 4, 10, 6), fill=(110, 111, 40))
        brush.rectangle((14, 4, 16, 6), fill=(20, 30, 150))
        brush.rectangle((20, 4, 22, 6), fill=(110, 50, 41))
        roi = Polygon(box(0, 0, image.width, image.height))
        result = segment_grains(image, roi, SCALE, SegmentationConfig("warm", 70, 1))
        self.assertEqual(result.diagnostics.foreground_pixels, 9)
        self.assertEqual(result.diagnostics.components, 1)
        self.assertAlmostEqual(result.analysis.measurements[0].centroid_x_px, 3.5)

    def test_four_connectivity_and_holes_use_exact_pipeline(self):
        image = Image.new("L", (14, 14), 0)
        brush = ImageDraw.Draw(image)
        brush.rectangle((2, 2, 5, 5), fill=200)
        brush.rectangle((3, 3, 4, 4), fill=0)
        brush.point((6, 6), fill=200)
        brush.point((7, 6), fill=200)
        roi = Polygon(box(0, 0, 14, 14))
        result = segment_grains(image, roi, SCALE, SegmentationConfig("bright", 200, 1))
        self.assertEqual(len(result.grains), 2)
        self.assertEqual(len(result.grains[0].polygon.holes), 1)
        self.assertEqual(result.diagnostics.accepted_pixels, 14)

    def test_keeps_more_than_interactive_preview_cap(self):
        image = Image.new("L", (110, 110), 0)
        brush = ImageDraw.Draw(image)
        for row in range(10):
            for col in range(10):
                x, y = 3 + col * 10, 3 + row * 10
                brush.rectangle((x, y, x + 3, y + 3), fill=255)
        roi = Polygon(box(0, 0, *image.size))
        config = SegmentationConfig(min_area_px=16)
        result = segment_grains(image, roi, SCALE, config)
        self.assertEqual(len(result.grains), 100)
        self.assertEqual(result.analysis.summary.complete_count, 100)
        self.assertEqual(result.grains[-1].id, "A00100")
        self.assertEqual(result, segment_grains(image, roi, SCALE, config))

    def test_full_resolution_does_not_remove_fine_features(self):
        image = Image.new("L", (1400, 12), 0)
        image.putpixel((1299, 5), 200)
        result = segment_grains(
            image, Polygon(box(1250, 0, 1350, 12)),
            SCALE, SegmentationConfig(min_area_px=1),
        )
        self.assertEqual(result.diagnostics.accepted_pixels, 1)
        self.assertEqual(result.analysis.measurements[0].centroid_x_px, 1299.5)

    def test_median_filter_matches_full_frame_across_strip_boundaries(self):
        random = np.random.default_rng(18)
        pixels = np.where(random.random((542, 29)) > 0.80, 255, 0).astype(np.uint8)
        pixels[253:276, 6:16] = 255
        image = Image.fromarray(pixels)
        roi = Polygon(box(3, 7, 24, 536))
        config = SegmentationConfig(min_area_px=1, median_kernel=5)
        expected_mask = np.asarray(image.filter(ImageFilter.MedianFilter(5))) >= 128
        foreground = int(np.count_nonzero(expected_mask[7:536, 3:24]))
        result = segment_grains(image, roi, SCALE, config)
        self.assertGreater(foreground, 0)
        self.assertEqual(result.diagnostics.foreground_pixels, foreground)
        self.assertEqual(result.diagnostics.accepted_pixels, foreground)

    def test_contour_round_trip_preserves_every_selected_pixel(self):
        random = np.random.default_rng(26)
        roi = Polygon(((4, 3), (39, 6), (34, 34), (10, 35)))
        rx, ry, valid = _mask(roi, 42, 38)
        raster_roi = np.zeros((38, 42), dtype=bool)
        raster_roi[ry:ry + valid.shape[0], rx:rx + valid.shape[1]] = valid
        for density in (0.1, 0.35, 0.6, 0.8):
            with self.subTest(density=density):
                pixels = random.random(raster_roi.shape) < density
                image = Image.fromarray(np.where(pixels, 255, 0).astype(np.uint8))
                result = segment_grains(image, roi, SCALE, SegmentationConfig(min_area_px=1))
                raster = np.zeros_like(pixels)
                for grain in result.grains:
                    x, y, footprint = _mask(grain.polygon, 42, 38)
                    raster[y:y + footprint.shape[0], x:x + footprint.shape[1]] |= footprint
                np.testing.assert_array_equal(raster, pixels & raster_roi)

    def test_empty_foreground_and_roi_are_distinct(self):
        image = Image.new("L", (15, 10), 0)
        result = segment_grains(image, Polygon(box(0, 0, 15, 10)), SCALE)
        self.assertEqual(result.diagnostics.foreground_pixels, 0)
        self.assertAlmostEqual(result.analysis.summary.roi_area, 0.03)
        self.assertEqual(result.analysis.summary.area_fraction, 0)
        with self.assertRaisesRegex(ValueError, "contains no image pixels"):
            segment_grains(image, Polygon(box(30, 30, 40, 40)), SCALE)
        with self.assertRaisesRegex(ValueError, "physical"):
            segment_grains(image, Polygon(box(0, 0, 15, 10)), Calibration(1, 1, "px"))
        with self.assertRaisesRegex(ValueError, "explicit"):
            segment_grains(image, None, SCALE)

    def test_complexity_limits_fail_before_silent_truncation(self):
        image = Image.new("L", (20, 20), 0)
        brush = ImageDraw.Draw(image)
        brush.rectangle((2, 2, 4, 4), fill=255)
        brush.rectangle((8, 8, 10, 10), fill=255)
        roi = Polygon(box(0, 0, 20, 20))
        with self.assertRaisesRegex(SegmentationLimitError, "foreground spans"):
            segment_grains(image, roi, SCALE, SegmentationConfig(min_area_px=1, max_spans=4))
        with self.assertRaisesRegex(SegmentationLimitError, "eligible objects"):
            segment_grains(image, roi, SCALE, SegmentationConfig(min_area_px=1, max_grains=1))

    def test_rejects_invalid_configuration(self):
        for config in (
            {"method": "other"}, {"threshold": -1}, {"threshold": True},
            {"method": "warm", "threshold": 0}, {"min_area_px": 0},
            {"min_area_px": 5, "max_area_px": 4}, {"median_kernel": 4},
            {"max_grains": 0}, {"max_spans": 0},
        ):
            with self.subTest(config=config), self.assertRaises(ValueError):
                SegmentationConfig(**config)


if __name__ == "__main__":
    unittest.main()
