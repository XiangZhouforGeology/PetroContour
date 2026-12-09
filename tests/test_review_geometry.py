import unittest

import numpy as np

from petrocontour.core import Polygon, _mask
from petrocontour.review_geometry import merge_grains, split_grain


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


if __name__ == "__main__":
    unittest.main()
