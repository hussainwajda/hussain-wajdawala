"""Splitting a series where its level actually moved."""

import unittest

import _ctx  # noqa: F401
from qc.changepoint import segment


class TestSegment(unittest.TestCase):
    def test_a_steady_series_is_one_segment(self):
        self.assertEqual(segment([5.0] * 40, tolerance=2.0, min_len=5), [(0, 40)])

    def test_a_step_is_found_at_the_right_place(self):
        values = [1.0, 1.2, 0.9, 1.1, 1.0, 0.95, 1.05, 1.1,
                  9.0, 9.2, 8.9, 9.1, 9.0, 8.95, 9.05, 9.1]
        self.assertEqual(segment(values, tolerance=2.0, min_len=4),
                         [(0, 8), (8, 16)])

    def test_noise_alone_does_not_split(self):
        import random
        rng = random.Random(4)
        values = [rng.gauss(0, 1) for _ in range(60)]
        self.assertEqual(segment(values, tolerance=2.0, min_len=6), [(0, 60)])

    def test_one_wild_value_does_not_carve_the_record_in_two(self):
        values = [1.0] * 30
        values[15] = 90.0
        self.assertEqual(segment(values, tolerance=2.0, min_len=5), [(0, 30)])

    def test_a_step_smaller_than_the_tolerance_is_ignored(self):
        values = [1.0] * 20 + [1.5] * 20
        self.assertEqual(segment(values, tolerance=2.0, min_len=5), [(0, 40)])

    def test_two_steps(self):
        values = [0.0] * 15 + [10.0] * 15 + [20.0] * 15
        self.assertEqual(segment(values, tolerance=3.0, min_len=5),
                         [(0, 15), (15, 30), (30, 45)])

    def test_empty(self):
        self.assertEqual(segment([], tolerance=1.0, min_len=2), [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
