"""No-model regression fixtures for paired retrospective scores."""

from datetime import date, datetime
from math import nan
import unittest

from evaluation.development_pairs import exact_development_population


def rows():
    return [
        {"series": "Root Crops||Fixture A||Standard||Local||kg", "origin": "2026-02-28",
         "date": "2026-03-01", "horizon": 1, "actual": 80.0,
         "anchor": 75.0, "ensemble": 78.0, "persistence": 75.0},
        {"series": "Root Crops||Fixture B||Standard||Local||kg", "origin": "2026-02-28",
         "date": "2026-03-02", "horizon": 2, "actual": 165.0,
         "anchor": 100.0, "ensemble": 125.0, "persistence": 100.0},
    ]


class DevelopmentPairsTests(unittest.TestCase):
    def test_reordered_same_keys_truth_and_anchor_are_comparable(self):
        other = rows()[::-1]
        other[0]["ensemble"] = 130.0
        other[0]["origin"] = datetime(2026, 2, 28)
        other[0]["date"] = date(2026, 3, 2)
        self.assertTrue(exact_development_population(rows(), other))

    def test_identical_windows_and_counts_do_not_make_other_series_comparable(self):
        other = rows()
        other[1]["series"] = "Root Crops||Fixture C||Standard||Local||kg"
        self.assertFalse(exact_development_population(rows(), other))

    def test_changing_observed_truth_or_its_origin_anchor_is_not_a_pair(self):
        for field in ("actual", "anchor"):
            with self.subTest(field=field):
                other = rows()
                other[1][field] += 1
                self.assertFalse(exact_development_population(rows(), other))

    def test_missing_prediction_on_hard_row_cannot_win_vs_persistence(self):
        test = rows()
        test[1]["ensemble"] = nan
        self.assertFalse(exact_development_population(
            test, test, right_prediction="persistence"))

    def test_invalid_reference_price_also_removes_comparability(self):
        test = rows()
        test[1]["persistence"] = 0
        self.assertFalse(exact_development_population(
            test, test, right_prediction="persistence"))

    def test_duplicate_empty_or_missing_row_is_not_a_pair(self):
        self.assertFalse(exact_development_population([], []))
        self.assertFalse(exact_development_population(rows(), rows()[:1]))
        duplicate = rows() + rows()[:1]
        self.assertFalse(exact_development_population(duplicate, duplicate))

    def test_target_must_match_the_positive_integer_lead(self):
        for field, value in (
            ("horizon", 1.5), ("horizon", 2), ("horizon", True),
            ("date", "2026-03-01T01:00:00"), ("date", "2026-03-01T00:00:00+08:00"),
        ):
            with self.subTest(field=field, value=value):
                invalid = rows()
                invalid[0][field] = value
                self.assertFalse(exact_development_population(invalid, invalid))

    def test_valid_same_rows_compete_against_persistence(self):
        test = rows()
        self.assertTrue(exact_development_population(
            test, test, right_prediction="persistence"))


if __name__ == "__main__":
    unittest.main()
