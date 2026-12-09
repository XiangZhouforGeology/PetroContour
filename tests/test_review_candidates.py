import unittest

from petrocontour.core import Grain, Polygon
from petrocontour.review_candidates import CandidateSkip, plan_candidates


def box(left, top, right, bottom):
    return Polygon(((left, top), (right, top), (right, bottom), (left, bottom)))


class QueuePlanningTests(unittest.TestCase):
    def test_exact_duplicates_with_existing_and_earlier_new_candidates(self):
        existing_shape = box(2, 2, 6, 6)
        new_shape = box(9, 9, 15, 15)
        existing = Grain("reviewed", existing_shape)
        plan = plan_candidates([existing], [existing_shape, new_shape, new_shape], 20, 20)
        self.assertEqual(plan.retained, (existing,))
        self.assertEqual(plan.additions, (new_shape,))
        self.assertEqual(plan.skips, (CandidateSkip(0, "duplicate", 1.0), CandidateSkip(2, "duplicate", 1.0)))
        self.assertEqual(plan.duplicate_count, 2)
        self.assertTrue(plan.changed)

    def test_exact_mask_duplicate_generated_from_different_vertex_positions(self):
        existing = Grain("reviewed", box(2, 2, 6, 6))
        candidate = box(1.9, 1.9, 6.1, 6.1)
        self.assertNotEqual(candidate, existing.polygon)
        plan = plan_candidates([existing], [candidate], 20, 20, duplicate_coverage=1)
        self.assertEqual(plan.skips, (CandidateSkip(0, "duplicate", 1.0),))
        self.assertFalse(plan.changed)

    def test_keep_pending_or_replace_without_suppressing_new_queue(self):
        accepted = Grain("complete", box(16, 16, 20, 20))
        pending = Grain("pending", box(1, 1, 5, 5), confirmed=False)
        existing = [accepted, pending]
        keep = plan_candidates(existing, [pending.polygon], 25, 25)
        self.assertEqual(keep.retained, tuple(existing))
        self.assertFalse(keep.changed)
        replace = plan_candidates(existing, [pending.polygon, accepted.polygon], 25, 25, keep_pending=False)
        self.assertEqual(replace.retained, (accepted,))
        self.assertEqual(replace.additions, (pending.polygon,))
        self.assertEqual(replace.removed_pending, 1)
        self.assertEqual(replace.duplicate_count, 1)
        self.assertTrue(replace.changed)
        self.assertEqual(existing, [accepted, pending])

    def test_replace_empty_queue_removes_only_pending(self):
        accepted = Grain("complete", box(5, 5, 9, 9))
        pending = Grain("pending", box(1, 1, 4, 4), confirmed=False)
        plan = plan_candidates([pending, accepted], [], 20, 20, keep_pending=False)
        self.assertEqual(plan.retained, (accepted,))
        self.assertEqual(plan.removed_pending, 1)
        self.assertEqual(plan.additions, ())
        self.assertTrue(plan.changed)

    def test_partial_overlap_is_kept_whole_below_threshold(self):
        existing = Grain("reviewed", box(2, 2, 6, 6))
        candidate = box(3, 2, 7, 6)
        accepted = plan_candidates([existing], [candidate], 20, 20, duplicate_coverage=0.76)
        self.assertIs(accepted.additions[0], candidate)
        skipped = plan_candidates([existing], [candidate], 20, 20, duplicate_coverage=0.75)
        self.assertFalse(skipped.changed)
        self.assertEqual(skipped.skips, (CandidateSkip(0, "duplicate", 0.75),))

    def test_hole_pixels_do_not_cover_a_distinct_candidate(self):
        ring = Polygon(box(2, 2, 15, 15).points, [box(5, 5, 10, 10).points])
        existing = Grain("ring", ring)
        hole = box(6, 6, 9, 9)
        plan = plan_candidates([existing], [hole, ring], 20, 20)
        self.assertEqual(plan.additions, (hole,))
        self.assertEqual(plan.skips, (CandidateSkip(1, "duplicate", 1.0),))

    def test_empty_and_outside_candidates_report_skips_without_an_edit(self):
        plan = plan_candidates([], [box(2.01, 2.01, 2.02, 2.02), box(22, 22, 25, 25)], 20, 20)
        self.assertEqual(plan.skips, (CandidateSkip(0, "empty"), CandidateSkip(1, "empty")))
        self.assertEqual(plan.empty_count, 2)
        self.assertFalse(plan.changed)

    def test_many_separate_candidates_and_broad_reference(self):
        existing = Grain("long", box(0, 1, 12000, 4))
        covered = box(11000, 2, 11005, 3)
        distinct = [box(133 * i, 7, 133 * i + 5, 9) for i in range(200)]
        plan = plan_candidates([existing], [covered, *distinct, distinct[-1]], 27000, 12)
        self.assertEqual(plan.additions, tuple(distinct))
        self.assertEqual(plan.skips, (CandidateSkip(0, "duplicate", 1.0), CandidateSkip(201, "duplicate", 1.0)))

    def test_invalid_range_or_frame(self):
        for threshold in (0, -1, 1.05, float("nan")):
            with self.subTest(threshold=threshold), self.assertRaises(ValueError):
                plan_candidates([], [], 20, 20, duplicate_coverage=threshold)
        with self.assertRaises(ValueError):
            plan_candidates([], [], 0, 20)


if __name__ == "__main__":
    unittest.main()
