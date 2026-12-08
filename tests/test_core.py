import csv
import hashlib
import math
from pathlib import Path
from random import Random
import tempfile
import unittest

from PIL import Image, ImageDraw

from petrocontour.core import (
    Calibration,
    Grain,
    Polygon,
    analyze,
    draw_overlay,
    open_image,
    suggest_grains,
    write_measurements,
    write_summary,
)


def rectangle(x0, y0, x1, y1):
    return Polygon(((x0, y0), (x1, y0), (x1, y1), (x0, y1)))


class AnalysisTests(unittest.TestCase):
    def test_interior_rectangle_has_pixel_center_area_and_equal_area_ellipse(self):
        analysis = analyze(18, 20, [Grain("G7", rectangle(2, 4, 10, 8))])
        item = analysis.measurements[0]
        self.assertEqual(item.grain_id, "G7")
        self.assertEqual(item.status, "complete")
        self.assertEqual(item.area, 32)
        self.assertEqual((item.centroid_x, item.centroid_y), (6, 6))
        self.assertEqual(item.aspect_ratio, 2)
        self.assertEqual(item.angle_deg, 0)
        self.assertAlmostEqual(math.pi * item.major * item.minor / 4, 32)
        self.assertAlmostEqual(item.equivalent_diameter, math.sqrt(128 / math.pi))
        self.assertEqual(analysis.summary.roi_area, 360)
        self.assertAlmostEqual(analysis.summary.area_fraction, 32 / 360)

    def test_integer_boundary_uses_half_open_rectangle(self):
        for width in (1, 3, 16, 33, 70):
            with self.subTest(width=width):
                item = analyze(width + 4, 10, (
                    Grain("A", rectangle(2, 2, 2 + width, 4)),
                )).measurements[0]
                self.assertEqual(item.area, width * 2)

    def test_anisotropic_spacing_changes_physical_axis_ratio(self):
        scale = Calibration(0.5, 2, "mm")
        analysis = analyze(20, 20, [Grain("A", rectangle(2, 2, 10, 6))], calibration=scale)
        item = analysis.measurements[0]
        self.assertEqual(analysis.summary.unit, "mm")
        self.assertEqual(item.area, 32)
        self.assertEqual(item.aspect_ratio, 2)
        self.assertEqual(item.angle_deg, 90)
        self.assertEqual((item.centroid_x, item.centroid_y), (3, 8))
        self.assertEqual((item.centroid_x_px, item.centroid_y_px), (6, 4))
        self.assertAlmostEqual(item.major, 2 * math.sqrt(64 / math.pi))

    def test_direction_is_axial_and_in_image_coordinate_convention(self):
        rising = Polygon([(2, 4.6), (9, 11.6), (11.6, 9), (4.6, 2)])
        falling = Polygon([(x, 14 - y) for x, y in rising.points])
        analysis = analyze(16, 16, [Grain("R", rising), Grain("F", falling)])
        self.assertAlmostEqual(analysis.measurements[0].angle_deg, 45)
        self.assertAlmostEqual(analysis.measurements[1].angle_deg, 135)

    def test_equal_moments_omit_arbitrary_direction(self):
        item = analyze(9, 9, [Grain("square", rectangle(2, 2, 5, 5))]).measurements[0]
        self.assertAlmostEqual(item.aspect_ratio, 1)
        self.assertEqual(item.major, item.minor)
        self.assertIsNone(item.angle_deg)

    def test_roi_area_accounts_for_hole_and_grain_rings(self):
        roi = Polygon(rectangle(1, 1, 12, 12).points, [rectangle(8, 8, 10, 10).points])
        ring = Polygon(rectangle(2, 2, 7, 7).points, [rectangle(3, 3, 5, 5).points])
        analysis = analyze(15, 15, [Grain("ring", ring)], roi)
        self.assertEqual(analysis.summary.roi_area, 117)
        self.assertEqual(analysis.summary.target_area, 21)
        self.assertEqual(analysis.measurements[0].area, 21)

    def test_counts_overlapping_areas_once_in_area_fraction(self):
        items = [Grain("one", rectangle(2, 2, 8, 8)), Grain("two", rectangle(4, 4, 9, 9))]
        result = analyze(12, 12, items)
        self.assertEqual(result.summary.complete_count, 2)
        self.assertEqual(result.summary.target_area, 45)
        self.assertEqual([entry.area for entry in result.measurements], [36, 25])

    def test_roi_clip_excludes_edge_shape_but_retains_visible_area(self):
        roi = rectangle(3, 3, 11, 11)
        items = [
            Grain("crossing", rectangle(1, 4, 7, 7)),
            Grain("touching", rectangle(5, 3, 7, 5)),
            Grain("interior", rectangle(5, 8, 8, 10)),
            Grain("excluded", rectangle(12, 12, 15, 15)),
        ]
        analysis = analyze(16, 16, items, roi)
        results = analysis.measurements
        self.assertEqual([item.status for item in results], ["edge", "edge", "complete", "outside"])
        self.assertEqual(results[0].area, 12)
        self.assertEqual((results[0].centroid_x, results[0].centroid_y), (5, 5.5))
        self.assertIsNone(results[0].major)
        self.assertIsNone(results[0].equivalent_diameter)
        self.assertEqual(analysis.summary.target_area, 20)
        self.assertEqual(analysis.summary.edge_count, 2)
        self.assertEqual(analysis.summary.complete_count, 1)
        self.assertEqual(analysis.summary.outside_count, 1)

    def test_touches_excluded_hole(self):
        roi = Polygon(rectangle(1, 1, 11, 11).points, [rectangle(4, 4, 6, 6).points])
        item = analyze(12, 12, [Grain("near hole", rectangle(2, 4, 4, 6))], roi).measurements[0]
        self.assertEqual(item.status, "edge")
        self.assertEqual(item.area, 4)

    def test_image_edges_in_all_four_directions(self):
        boxes = (
            (-2, 4, 2, 6), (8, 4, 12, 6), (4, -2, 6, 2), (4, 8, 6, 12),
        )
        for index, box in enumerate(boxes):
            with self.subTest(box=box):
                item = analyze(10, 10, [Grain(str(index), rectangle(*box))]).measurements[0]
                self.assertEqual(item.status, "edge")
                self.assertEqual(item.area, 4)

    def test_pending_contour_does_not_affect_results(self):
        item = Grain("maybe", rectangle(1, 1, 6, 6), confirmed=False)
        result = analyze(10, 10, [item])
        self.assertEqual(result.summary.pending_count, 1)
        self.assertEqual(result.summary.target_area, 0)
        self.assertIsNone(result.measurements[0].area)

    def test_empty_and_outside_statuses_are_distinct(self):
        shapes = [
            Grain("subpixel", rectangle(4.01, 4.01, 4.02, 4.02)),
            Grain("line", Polygon([(3, 1), (3, 2), (3, 3)])),
            Grain("off frame", rectangle(12, 12, 16, 16)),
        ]
        result = analyze(10, 10, shapes)
        self.assertEqual([item.status for item in result.measurements], ["empty", "empty", "outside"])
        self.assertEqual(result.summary.empty_count, 2)

    def test_one_pixel_contour_is_measurable_without_direction(self):
        item = analyze(10, 10, [Grain("one", rectangle(4, 4, 5, 5))]).measurements[0]
        self.assertEqual(item.area, 1)
        self.assertAlmostEqual(item.major, 2 / math.sqrt(math.pi))
        self.assertIsNone(item.angle_deg)

    def test_empty_valid_roi_has_zero_counts_and_area_fraction(self):
        result = analyze(10, 10, [], rectangle(1, 1, 7, 8))
        self.assertEqual(result.summary.roi_area, 42)
        self.assertEqual(result.summary.area_fraction, 0)
        self.assertEqual(result.summary.complete_count, 0)
        self.assertEqual(result.measurements, [])

    def test_zero_size_or_empty_roi_raises(self):
        for width, height, roi in ((0, 10, None), (10, -1, None),
                                   (10, 10, rectangle(17, 2, 19, 7)),
                                   (10, 10, rectangle(3.01, 2.01, 3.03, 2.05))):
            with self.subTest(size=(width, height), roi=roi):
                with self.assertRaises(ValueError):
                    analyze(width, height, [], roi)

    def test_duplicate_grain_identifiers_are_invalid(self):
        grains = [Grain("same", rectangle(2, 2, 4, 4)), Grain("same", rectangle(5, 5, 7, 7))]
        with self.assertRaises(ValueError):
            analyze(10, 10, grains)

    def test_calibration_from_diagonal_scale(self):
        calibration = Calibration.from_segment((2, 3), (5, 7), 500, "um")
        self.assertEqual(calibration.unit, "µm")
        self.assertEqual(calibration.x_per_pixel, 100)
        self.assertEqual(calibration.y_per_pixel, 100)
        analysis = analyze(10, 10, [Grain("G", rectangle(2, 2, 4, 4))], calibration=calibration)
        self.assertEqual(analysis.measurements[0].area, 40000)

    def test_invalid_scales_and_rings(self):
        for point, length in (((1, 1), 2), ((1, 4), 0), ((1, 4), float("inf")),
                              ((float("nan"), 4), 2), ((1, 4), -2)):
            with self.subTest(point=point, length=length):
                with self.assertRaises(ValueError):
                    Calibration.from_segment((1, 1), point, length)
        for points in ([], [(1, 1), (1, 1), (1, 1)],
                       [(1, 1), (2, 3), (float("inf"), 2)]):
            with self.subTest(points=points):
                with self.assertRaises(ValueError):
                    Polygon(points)

    def test_nonconvex_and_combined_roi_clipping(self):
        roi = Polygon([(1, 1), (8, 1), (8, 3), (4, 3), (4, 8), (1, 8)])
        analysis = analyze(10, 10, [Grain("L", rectangle(2, 2, 6, 6))], roi)
        self.assertEqual(analysis.summary.roi_area, 29)
        self.assertEqual(analysis.summary.target_area, 10)
        self.assertEqual(analysis.measurements[0].status, "edge")


class ImageAndExportTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name)

    def test_all_exif_orientation_modes_and_source_coordinate_mapping(self):
        image = Image.new("RGB", (7, 4))
        image.putdata([(x * 35, y * 60, 50) for y in range(4) for x in range(7)])
        for orientation in range(1, 9):
            with self.subTest(orientation=orientation):
                metadata = image.getexif()
                metadata[274] = orientation
                path = self.folder / f"sample-{orientation}.jpg"
                image.save(path, exif=metadata)
                digest = hashlib.sha256(path.read_bytes()).hexdigest()
                photo = open_image(path)
                self.assertEqual(photo.source_size, (7, 4))
                self.assertEqual(photo.orientation, orientation)
                expected_size = (4, 7) if orientation in range(5, 9) else (7, 4)
                self.assertEqual((photo.width, photo.height), expected_size)
                with Image.open(path) as original:
                    for y in range(photo.height):
                        for x in range(photo.width):
                            old_x, old_y = photo.source_point(x + 0.5, y + 0.5)
                            pixel = original.getpixel((int(old_x), int(old_y)))
                            self.assertEqual(photo.image.getpixel((x, y)), pixel)
                self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), digest)

    def test_grayscale_png_and_multichannel_tiff(self):
        for mode, extension in (("L", "png"), ("RGBA", "tiff")):
            with self.subTest(mode=mode, extension=extension):
                path = self.folder / f"薄片-{mode}.{extension}"
                Image.new(mode, (12, 14)).save(path)
                photo = open_image(path)
                self.assertEqual(photo.image.mode, "RGB")
                self.assertEqual(photo.image.size, (12, 14))

    def test_broken_image_does_not_silently_open(self):
        path = self.folder / "sample.jpg"
        path.write_bytes(b"invalid")
        with self.assertRaises(OSError):
            open_image(path)

    def test_measurements_export_bom_missing_values_and_summary(self):
        item = Grain("矿物-1", rectangle(2, 2, 4, 4))
        unsure = Grain("=draft", rectangle(5, 5, 6, 6), confirmed=False)
        analysis = analyze(10, 10, [item, unsure], calibration=Calibration(0.1, 0.2, "µm"))
        measurements_path = self.folder / "颗粒.csv"
        summary_path = self.folder / "汇总.csv"
        write_measurements(measurements_path, analysis)
        write_summary(summary_path, analysis)
        self.assertTrue(measurements_path.read_bytes().startswith(b"\xef\xbb\xbf"))
        with measurements_path.open(encoding="utf-8-sig", newline="") as data:
            rows = list(csv.DictReader(data))
        self.assertEqual(rows[0]["grain_id"], "矿物-1")
        self.assertEqual(rows[0]["unit"], "µm")
        self.assertAlmostEqual(float(rows[0]["area"]), 0.08)
        self.assertEqual(rows[1]["grain_id"], "'=draft")
        self.assertEqual(rows[1]["status"], "pending")
        self.assertEqual(rows[1]["area"], "")
        with summary_path.open(encoding="utf-8-sig", newline="") as data:
            row = next(csv.DictReader(data))
        self.assertEqual(row["complete_count"], "1")
        self.assertEqual(row["pending_count"], "1")
        self.assertEqual(row["y_per_pixel"], "0.2")
        self.assertAlmostEqual(float(row["area_fraction"]), 0.04)

    def test_overlay_keeps_original_and_roi(self):
        image = Image.new("RGB", (30, 25), "black")
        roi = rectangle(1, 1, 28, 24)
        annotated = draw_overlay(image, [Grain("A", rectangle(3, 3, 20, 16))], roi)
        self.assertEqual(annotated.size, image.size)
        self.assertEqual(image.getpixel((3, 3)), (0, 0, 0))
        self.assertEqual(annotated.getpixel((3, 3)), (107, 240, 207))
        self.assertEqual(annotated.getpixel((1, 1)), (184, 219, 255))


class SuggestionTests(unittest.TestCase):
    def test_bright_ring_has_a_hole_and_uses_original_coordinates(self):
        image = Image.new("L", (48, 48), 5)
        draw = ImageDraw.Draw(image)
        draw.rectangle((8, 7, 23, 21), fill=250)
        draw.rectangle((11, 10, 18, 15), fill=5)
        draw.rectangle((30, 30, 31, 31), fill=200)
        contours = suggest_grains(image, threshold=180, min_area=10)
        self.assertEqual(len(contours), 1)
        self.assertEqual(len(contours[0].holes), 1)
        result = analyze(48, 48, [Grain("G1", contours[0])])
        self.assertEqual(result.summary.target_area, 16 * 15 - 8 * 6)
        self.assertEqual(contours[0].points[0], (8, 7))

    def test_dark_polarity_respects_roi_and_limit(self):
        image = Image.new("L", (48, 48), 230)
        draw = ImageDraw.Draw(image)
        draw.rectangle((7, 7, 16, 16), fill=5)
        draw.rectangle((19, 19, 21, 24), fill=15)
        draw.rectangle((30, 30, 45, 45), fill=5)
        roi = rectangle(1, 1, 29, 29)
        candidates = suggest_grains(image, roi, threshold=30, polarity="dark", limit=1, min_area=5)
        self.assertEqual(len(candidates), 1)
        result = analyze(48, 48, [Grain("G1", candidates[0])], roi)
        self.assertEqual(result.summary.target_area, 100)

    def test_empty_input_candidates_and_invalid_parameters(self):
        image = Image.new("RGB", (24, 24), "black")
        self.assertEqual(suggest_grains(image), [])
        self.assertEqual(suggest_grains(image, limit=0), [])
        for options in ({"threshold": 300}, {"polarity": "auto"}, {"min_area": 0}, {"limit": -1}):
            with self.subTest(options=options):
                with self.assertRaises(ValueError):
                    suggest_grains(image, **options)

    def test_four_connected_diagonal_pixels_stay_separate(self):
        image = Image.new("L", (12, 12), 0)
        image.putpixel((5, 5), 255)
        image.putpixel((6, 6), 255)
        polygons = suggest_grains(image, min_area=1)
        self.assertEqual(len(polygons), 2)
        result = analyze(12, 12, [Grain(str(index), p) for index, p in enumerate(polygons)])
        self.assertEqual(result.summary.target_area, 2)

    def test_threshold_contours_round_trip_binary_pixel_area(self):
        random = Random(9181)
        size = 15
        for probability in (0.1, 0.3, 0.5, 0.7, 0.9):
            for trial in range(8):
                with self.subTest(probability=probability, trial=trial):
                    values = [255 * (random.random() < probability) for _ in range(size ** 2)]
                    image = Image.new("L", (size, size))
                    image.putdata(values)
                    polygons = suggest_grains(image, min_area=1, limit=size ** 2)
                    grains = [Grain(str(index), polygon) for index, polygon in enumerate(polygons)]
                    result = analyze(size, size, grains)
                    self.assertEqual(result.summary.target_area, values.count(255))


if __name__ == "__main__":
    unittest.main()
