"""Checks for sampled grayscale recognition and source-image coordinates."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np
from PIL import Image

from petrocontour.core import Polygon, open_image
from petrocontour.gray_sampling import gray_pixels, open_gray, read_gray, recognize_grays


def rectangle(left, top, right, bottom):
    return Polygon(((left, top), (right, top), (right, bottom), (left, bottom)))


class GraySamplingTests(unittest.TestCase):
    def test_nearest_tolerance_inclusive_and_ties_follow_click_order(self):
        pixels = np.array([[89, 90, 100, 109, 110, 111, 120, 130, 131]], dtype=np.uint8)
        result = recognize_grays(pixels, [120, 100, 120], 10)
        np.testing.assert_array_equal(result.class_map, [[0, 2, 2, 2, 1, 1, 1, 1, 0]])
        np.testing.assert_array_equal(result.mask, [[False, True, True, True, True, True, True, True, False]])
        self.assertEqual(result.class_map.dtype, np.uint16)
        self.assertEqual(result.mask.dtype, np.bool_)
        self.assertEqual(result.class_counts, (4, 3, 0))
        self.assertEqual(result.roi_pixels, 9)
        self.assertEqual(result.samples, (120, 100, 120))
        self.assertEqual(result.tolerance, 10)

    def test_exact_matching_includes_zero_level_when_requested(self):
        pixels = np.array([[0, 1, 2, 3, 255]], dtype=np.uint8)
        result = recognize_grays(pixels, [255, 0, 2], 0)
        np.testing.assert_array_equal(result.class_map, [[2, 0, 3, 0, 1]])

    def test_source_photo_rgb_conversion_matches_pillow_luminance(self):
        pixels = np.array([[[220, 15, 20], [112, 113, 111], [7, 9, 115]]], dtype=np.uint8)
        image = Image.fromarray(pixels)
        result = gray_pixels(image)
        np.testing.assert_array_equal(result, np.asarray(image.convert("L")))
        self.assertEqual(read_gray(result, 1.9, 0.9), int(result[0, 1]))

    def test_native_16bit_tiff_keeps_raw_levels(self):
        pixels = np.array([[0, 355, 4097], [800, 10240, 65000]], dtype=np.uint16)
        with TemporaryDirectory() as directory:
            source = Path(directory) / "薄片-16bit.tiff"
            Image.fromarray(pixels).save(source)
            loaded = open_gray(source)
        np.testing.assert_array_equal(loaded, pixels)
        self.assertEqual(loaded.dtype.itemsize, 2)
        self.assertEqual(read_gray(loaded, 2.1, 1.9), 65000)
        result = recognize_grays(loaded, [65000, 10240, 4097], 0)
        np.testing.assert_array_equal(result.class_map, [[0, 0, 3], [0, 2, 1]])

    def test_native_signed_integer_and_float_planes_retain_values(self):
        pixels = np.array([[-4, 0, 255, 1024]], dtype=np.int32)
        np.testing.assert_array_equal(gray_pixels(Image.fromarray(pixels)), pixels)
        intensity = np.array([[-4.5, -4.125, np.nan, np.inf, -np.inf, 1024.25]], dtype=np.float32)
        loaded = gray_pixels(Image.fromarray(intensity))
        np.testing.assert_array_equal(loaded, intensity)
        result = recognize_grays(loaded, [-4.25, 1024.5], 0.25)
        np.testing.assert_array_equal(result.class_map, [[1, 1, 0, 0, 0, 2]])
        with self.assertRaisesRegex(ValueError, "没有有限灰度值"):
            read_gray(loaded, 2.8, 0)

    def test_orientation_and_display_coordinate_agree_with_workspace(self):
        raw = np.array([[6, 31, 87], [51, 204, 238]], dtype=np.uint8)
        image = Image.fromarray(raw)
        exif = image.getexif()
        exif[274] = 6
        with TemporaryDirectory() as directory:
            path = Path(directory) / "oriented.png"
            image.save(path, exif=exif)
            gray = open_gray(path)
            displayed = open_image(path).image.convert("L")
        np.testing.assert_array_equal(gray, np.asarray(displayed))
        self.assertEqual(gray.shape, (3, 2))
        self.assertEqual(read_gray(gray, 1.25, 0.6), 6)

    def test_roi_uses_pixel_center_raster_and_excludes_holes(self):
        pixels = np.full((7, 9), 120, dtype=np.uint8)
        roi = Polygon(rectangle(1, 1, 8, 6).points, [rectangle(3, 2, 5, 5).points])
        result = recognize_grays(pixels, [120], 0, roi=roi)
        expected = np.zeros(pixels.shape, dtype=np.bool_)
        expected[1:6, 1:8] = True
        expected[2:5, 3:5] = False
        self.assertEqual(result.roi_pixels, 29)
        self.assertEqual(result.class_counts, (29,))
        np.testing.assert_array_equal(result.mask, expected)

    def test_roi_can_cross_image_edges_or_have_no_pixels(self):
        pixels = np.full((7, 9), 120, dtype=np.uint8)
        visible = recognize_grays(pixels, [120], 0, roi=rectangle(-4, -4, 2, 3))
        self.assertEqual(visible.roi_pixels, 6)
        self.assertEqual(visible.class_counts, (6,))
        outside = recognize_grays(pixels, [120], 0, roi=rectangle(20, 30, 24, 34))
        self.assertEqual(outside.roi_pixels, 0)
        self.assertFalse(outside.mask.any())

    def test_minimum_area_uses_four_connected_union_and_keeps_class_ids(self):
        pixels = np.array([[10, 20, 0, 0], [0, 0, 10, 0], [0, 0, 0, 20]], dtype=np.uint8)
        result = recognize_grays(pixels, [10, 20], 0, min_area_px=2)
        np.testing.assert_array_equal(result.class_map, [[1, 2, 0, 0], [0, 0, 0, 0], [0, 0, 0, 0]])
        self.assertEqual(result.class_counts, (1, 1))

    def test_boundary_coordinates_and_invalid_parameters(self):
        pixels = np.arange(12, dtype=np.uint8).reshape(3, 4)
        self.assertEqual(read_gray(pixels, 3.999, 2.999), 11)
        self.assertEqual(read_gray(pixels, 2, 1), 6)
        for x, y in ((-0.001, 0), (0, 3), (4, 0), (0, float("nan")), (float("inf"), 1)):
            with self.subTest(x=x, y=y), self.assertRaises(ValueError):
                read_gray(pixels, x, y)
        for samples, tolerance, min_area in (
            ([], 1, 1), ([np.inf], 1, 1), ([1], -1, 1), ([1], np.nan, 1), ([1], 1, 0), ([1], 1, 1.2),
        ):
            with self.subTest(samples=samples, tolerance=tolerance, min_area=min_area), self.assertRaises(ValueError):
                recognize_grays(pixels, samples, tolerance, min_area_px=min_area)
        with self.assertRaises(ValueError):
            recognize_grays(np.zeros((2, 3, 4)), [0], 1)

    def test_uint16_output_supports_more_than_255_clicked_classes(self):
        pixels = np.array([[9, 256, 700]], dtype=np.uint16)
        result = recognize_grays(pixels, range(701), 0)
        np.testing.assert_array_equal(result.class_map, [[10, 257, 701]])
        self.assertEqual(len(result.class_counts), 701)
        self.assertEqual(sum(result.class_counts), 3)

    def test_vectorized_matches_scalar_nearest_with_many_unordered_samples(self):
        random = np.random.default_rng(4873)
        pixels = random.integers(-1024, 1025, (31, 47), dtype=np.int32)
        samples = random.integers(-700, 701, 54).tolist()[::-1]
        expected = np.zeros(pixels.shape, dtype=np.uint16)
        for y, x in np.ndindex(pixels.shape):
            distance, sample_index = min(
                (abs(int(pixels[y, x]) - sample), sample_index) for sample_index, sample in enumerate(samples)
            )
            expected[y, x] = sample_index + 1 if distance <= 8 else 0
        np.testing.assert_array_equal(recognize_grays(pixels, samples, 8).class_map, expected)

    def test_full_resolution_assignment_spans_all_blocks(self):
        width, height = 2048, 1536
        ramp = np.arange(width).astype(np.uint8)
        pixels = np.broadcast_to(ramp, (height, width))
        result = recognize_grays(pixels, [15, 230], 2)
        self.assertEqual(result.class_map.shape, (height, width))
        self.assertEqual(result.class_counts, (61440, 61440))
        self.assertEqual(result.class_map[0, 15], 1)
        self.assertEqual(result.class_map[height - 1, 230], 2)
        self.assertEqual(result.class_map[height - 1, 233], 0)


if __name__ == "__main__":
    unittest.main()
