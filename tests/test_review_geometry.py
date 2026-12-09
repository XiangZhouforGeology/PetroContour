import unittest

import numpy as np

from petrocontour.core import Polygon, _mask
from petrocontour.review_geometry import add_hole, merge_grains, pixel_area, remove_hole, split_grain


def box(left, top, right, bottom):
    return Polygon(((left, top), (right, top), (right, bottom), (left, bottom)))


def pixels(polygon, width=16, height=16):
    x, y, local = _mask(polygon, width, height)
    result = np.zeros((height, width), dtype=np.bool_)
    if local.size:
        result[y:y + local.shape[0], x:x + local.shape[1]] = local
    return result


class ExactEditTests(unittest.TestCase):
    def test_straight_split_conserves_pixels_and_ownership_with_hole(self):
        original = Polygon(box(2, 2, 14, 13).points, [box(4, 5, 6, 9).points])
        pieces = split_grain(original, (8, 0), (8, 16), 16, 16)
        self.assertEqual(len(pieces), 2)
        first, second = map(pixels, pieces)
        self.assertFalse(np.any(first & second))
        np.testing.assert_array_equal(first | second, pixels(original))
        self.assertEqual(sorted(len(piece.holes) for piece in pieces), [0, 1])

    def test_diagonal_cut_assigns_pixel_center_ties_only_once(self):
        original = box(2, 2, 11, 11)
        pieces = split_grain(original, (0, 0), (13, 13), 16, 16)
        first, second = map(pixels, pieces)
        self.assertEqual(first.sum(), 36)
        self.assertEqual(second.sum(), 45)
        self.assertFalse(np.any(first & second))

    def test_concave_cross_section_can_have_more_than_two_pieces(self):
        original = Polygon(((1, 1), (13, 1), (13, 3), (3, 3), (3, 8), (13, 8),
                            (13, 10), (1, 10)))
        pieces = split_grain(original, (8, 0), (8, 12), 16, 16)
        self.assertEqual(len(pieces), 3)
        combined = sum(pixels(piece).astype(int) for piece in pieces)
        np.testing.assert_array_equal(combined, pixels(original))

    def test_invalid_and_grazing_cuts_preserve_original(self):
        original = box(2, 2, 11, 11)
        for first, second in (((2, 5), (2, 5)), ((2, 0), (2, 12)), ((0, 5), (float("nan"), 6))):
            with self.subTest(first=first, second=second), self.assertRaises(ValueError):
                split_grain(original, first, second, 16, 16)

    def test_merge_edge_adjacent_and_overlapping_exactly(self):
        grains = (box(2, 2, 6, 6), box(6, 2, 10, 6), box(7, 4, 12, 8))
        result = merge_grains(grains, 16, 16)
        np.testing.assert_array_equal(pixels(result), np.logical_or.reduce([pixels(p) for p in grains]))

    def test_merge_retains_ring_hole(self):
        grains = (box(2, 2, 11, 4), box(2, 8, 11, 10), box(2, 4, 4, 8), box(9, 4, 11, 8))
        result = merge_grains(grains, 16, 16)
        self.assertEqual(len(result.holes), 1)
        self.assertFalse(pixels(result)[5, 5])
        self.assertEqual(pixels(result).sum(), 52)

    def test_merge_rejects_disconnected_diagonal_and_excluded_roi(self):
        with self.assertRaisesRegex(ValueError, "不相连"):
            merge_grains((box(2, 2, 5, 5), box(5, 5, 8, 8)), 16, 16)
        with self.assertRaisesRegex(ValueError, "分析区外"):
            merge_grains((box(2, 2, 5, 5), box(5, 2, 8, 5)), 16, 16, roi=box(3, 2, 10, 8))


class GapAndBridgeTests(unittest.TestCase):
    def test_gap_removes_exact_band_pixels_and_keeps_ownership(self):
        original = box(2, 2, 11, 10)
        pieces = split_grain(original, (6, 0), (6, 16), 16, 16, gap=2)
        retained = np.logical_or.reduce([pixels(piece) for piece in pieces])
        expected = pixels(original)
        expected[:, 5:7] = False
        np.testing.assert_array_equal(retained, expected)
        self.assertEqual(pixel_area(original, 16, 16) - sum(pixel_area(p, 16, 16) for p in pieces), 16)

    def test_invalid_or_destructive_gap_fails(self):
        original = box(2, 2, 11, 10)
        for gap in (-1, float("inf"), 20):
            with self.subTest(gap=gap), self.assertRaises(ValueError):
                split_grain(original, (6, 0), (6, 16), 16, 16, gap)

    def test_bridge_adds_minimum_missing_pixels_and_keeps_all_selected_pixels(self):
        grains = (box(2, 2, 5, 5), box(6, 2, 9, 5))
        original = np.logical_or.reduce([pixels(p) for p in grains])
        bridged = pixels(merge_grains(grains, 16, 16, max_gap=1))
        self.assertTrue(np.all(bridged[original]))
        self.assertEqual(bridged.sum() - original.sum(), 1)
        self.assertEqual((bridged & ~original)[:, 5].sum(), 1)

    def test_bridge_goes_around_excluded_grain_only_with_sufficient_budget(self):
        selected = (box(2, 4, 3, 5), box(4, 4, 5, 5))
        barrier = box(3, 4, 4, 5)
        with self.assertRaisesRegex(ValueError, "间隙内无法连接"):
            merge_grains(selected, 16, 16, 2, exclude=[barrier])
        result = pixels(merge_grains(selected, 16, 16, 3, exclude=[barrier]))
        self.assertFalse(np.any(result & pixels(barrier)))
        self.assertEqual(result.sum(), 5)

    def test_roi_hole_blocks_bridge_and_can_make_the_merge_impossible(self):
        selected = (box(2, 2, 3, 3), box(4, 2, 5, 3))
        roi = Polygon(box(1, 2, 7, 3).points, [box(3, 2, 4, 3).points])
        with self.assertRaisesRegex(ValueError, "间隙内无法连接"):
            merge_grains(selected, 16, 16, 15, roi)

    def test_multiple_components_use_one_missing_pixel_per_bridge(self):
        grains = (box(1, 3, 2, 4), box(3, 3, 4, 4), box(5, 3, 6, 4))
        merged = pixels(merge_grains(grains, 16, 16, 1))
        self.assertEqual(merged.sum(), 5)
        self.assertTrue(merged[3, 1:6].all())


class HoleEditTests(unittest.TestCase):
    def test_hole_add_and_remove_exact_area_without_changing_outer_ring(self):
        original = box(2, 2, 14, 14)
        with_hole = add_hole(original, list(box(5, 5, 8, 9).points), 16, 16)
        self.assertEqual(with_hole.points, original.points)
        self.assertEqual(pixel_area(with_hole, 16, 16), 132)
        self.assertFalse(pixels(with_hole)[8, 7])
        np.testing.assert_array_equal(pixels(remove_hole(with_hole, 0)), pixels(original))

    def test_add_second_hole_and_remove_only_selected_hole(self):
        original = add_hole(box(1, 1, 15, 15), box(3, 3, 5, 5), 16, 16)
        both = add_hole(original, box(9, 9, 12, 13), 16, 16)
        first_only = remove_hole(both, 1)
        self.assertEqual(first_only, original)
        self.assertEqual(len(both.holes), 2)
        with self.assertRaises(ValueError):
            remove_hole(both, -1)

    def test_reject_self_intersection_and_crossing_a_concave_boundary(self):
        original = Polygon(((1, 1), (13, 1), (13, 3), (3, 3), (3, 8), (13, 8),
                            (13, 10), (1, 10)))
        with self.assertRaisesRegex(ValueError, "外轮廓内部"):
            add_hole(original, box(2, 2, 12, 9), 16, 16)
        with self.assertRaisesRegex(ValueError, "自交"):
            add_hole(box(1, 1, 15, 15), [(2, 2), (8, 8), (2, 8), (8, 2)], 16, 16)

    def test_reject_nested_touching_and_pixel_adjacent_holes(self):
        original = add_hole(box(1, 1, 15, 15), box(4, 4, 7, 7), 16, 16)
        for invalid in (box(2, 2, 10, 10), box(4.2, 4.2, 6, 6), box(7, 4, 9, 7)):
            with self.subTest(invalid=invalid), self.assertRaisesRegex(ValueError, "重叠、接触或互相包含"):
                add_hole(original, invalid, 16, 16)
        with self.assertRaisesRegex(ValueError, "完整的像素间隔"):
            add_hole(original, box(7.1, 4, 9, 7), 16, 16)
if __name__ == "__main__":
    unittest.main()
