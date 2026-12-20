"""No-fit checks for invariance of observed series/date/price labels."""

from pathlib import Path
import sys
import types
import unittest
from unittest.mock import patch

import numpy as np
import pandas as pd

from evaluation.observed_panel_prefix import audit_observed_prefix, require_observed_prefix_stability

CUTOFF = "2026-02-09"
LATER = "2026-02-10"


def raw_row(day, price, unit="kg", observed=True, product="Fixture Vegetable"):
    return dict(product_category="Produce", product_name=product, product_variant="Loose",
                origin="Local", unit=unit, price_index=price, report_date=day, is_observed=observed)


def fixture_panel(frame):
    clean = frame.copy()
    clean["report_date"] = pd.to_datetime(clean.report_date)
    clean["observed_price"] = clean.price_index.where(clean.is_observed)
    return clean


class ObservedPanelPrefixTests(unittest.TestCase):
    def test_newer_witness_must_not_silently_relabel_earlier_evidence(self):
        raw = pd.DataFrame([raw_row(CUTOFF, 20, "unknown"), raw_row(LATER, 80, observed=False)])

        def leaking_canonicalizer(frame):
            clean = fixture_panel(frame)
            if len(clean) > 1:
                clean.loc[clean.unit.eq("unknown"), "unit"] = "kg"
            return clean

        result = audit_observed_prefix(raw, CUTOFF, leaking_canonicalizer)
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["historical_keys_lost"], 1)
        self.assertEqual(result["historical_keys_added"], 1)
        self.assertEqual(result["historical_prices_changed"], 0)
        self.assertEqual(result["prefix_observed_rows"], 1)
        self.assertEqual(result["full_panel_observed_rows_through_cutoff"], 1)
        with self.assertRaisesRegex(ValueError, "later_rows_changed_historical_observations"):
            require_observed_prefix_stability(raw, CUTOFF, leaking_canonicalizer)

    def test_retrospectively_rewritten_price_cannot_pass_when_row_count_matches(self):
        raw = pd.DataFrame([raw_row(CUTOFF, 20), raw_row(LATER, 80)])

        def leaking_canonicalizer(frame):
            clean = fixture_panel(frame)
            if len(clean) > 1:
                clean.loc[clean.report_date.eq(pd.Timestamp(CUTOFF)), "observed_price"] = 50
            return clean

        result = audit_observed_prefix(raw, CUTOFF, leaking_canonicalizer)
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["historical_prices_changed"], 1)

    def test_later_value_does_not_count_for_prefix_or_change_the_input(self):
        raw = pd.DataFrame([raw_row(LATER, 80), raw_row(CUTOFF, 20)])
        preserved = raw.copy(deep=True)
        result = require_observed_prefix_stability(raw, CUTOFF, fixture_panel)
        self.assertEqual(result["status"], "prefix_stable_only")
        self.assertEqual(result["prefix_observed_rows"], 1)
        self.assertEqual(result["rows_after_cutoff"], 1)
        pd.testing.assert_frame_equal(raw, preserved)
        self.assertNotIn("Fixture Vegetable", str(result))

    def test_imputed_feature_values_are_not_labels(self):
        raw = pd.DataFrame([raw_row("2026-02-08", 20), raw_row(CUTOFF, 900, observed=False),
                            raw_row(LATER, 40)])

        def changing_implied_feature(frame):
            clean = fixture_panel(frame)
            clean.loc[~clean.is_observed, "price_index"] = 100 if len(clean) > 2 else 30
            return clean

        result = require_observed_prefix_stability(raw, CUTOFF, changing_implied_feature)
        self.assertEqual(result["prefix_observed_rows"], 1)

    def test_duplicate_canonical_key_is_blocked_instead_of_matched(self):
        raw = pd.DataFrame([raw_row(CUTOFF, 20), raw_row(CUTOFF, 20), raw_row(LATER, 80)])
        result = audit_observed_prefix(raw, CUTOFF, fixture_panel)
        self.assertEqual(result["reason"], "prefix_canonicalization_unreviewable")

    def test_no_later_rows_or_no_observed_prefix_cannot_certify_stability(self):
        no_later = pd.DataFrame([raw_row(CUTOFF, 20)])
        no_history = pd.DataFrame([raw_row(LATER, 20)])
        no_labels = pd.DataFrame([raw_row(CUTOFF, 20, observed=False), raw_row(LATER, 40)])
        self.assertEqual(audit_observed_prefix(no_later, CUTOFF, fixture_panel)["reason"],
                         "no_later_rows_to_test")
        self.assertEqual(audit_observed_prefix(no_history, CUTOFF, fixture_panel)["reason"],
                         "no_raw_prefix_rows")
        self.assertEqual(audit_observed_prefix(no_labels, CUTOFF, fixture_panel)["reason"],
                         "no_observed_prefix_rows")

    def test_invalid_dates_and_bad_canonical_values_fail_closed(self):
        for bad_date in (19, "2026-02-30", "2026-02-09T12:00:00+08:00"):
            with self.subTest(bad_date=bad_date):
                raw = pd.DataFrame([raw_row(bad_date, 20), raw_row(LATER, 40)])
                self.assertEqual(audit_observed_prefix(raw, CUTOFF, fixture_panel)["reason"],
                                 "invalid_raw_report_dates")
        for bad_price in (np.nan, np.inf, -1, 0):
            with self.subTest(bad_price=bad_price):
                raw = pd.DataFrame([raw_row(CUTOFF, bad_price), raw_row(LATER, 40)])
                self.assertEqual(audit_observed_prefix(raw, CUTOFF, fixture_panel)["reason"],
                                 "prefix_canonicalization_unreviewable")

    def test_no_file_or_model_is_needed_for_the_guard(self):
        scopes = []
        raw = pd.DataFrame([raw_row(CUTOFF, 20), raw_row(LATER, 40)])

        def canonicalize(frame):
            scopes.append(len(frame))
            return fixture_panel(frame)

        require_observed_prefix_stability(raw, CUTOFF, canonicalize)
        self.assertEqual(scopes, [1, 2])


def legacy_feature_fixture_classes():
    """Load only the checked-in compute modules without provider/config startup."""
    root = Path(__file__).resolve().parents[1]
    config = types.ModuleType("config")
    config.__path__ = []
    settings = types.ModuleType("config.settings")
    settings.get_settings = lambda: types.SimpleNamespace(
        max_fill_days=7, lag_days=[1, 7], rolling_windows=[7, 14])
    data = types.ModuleType("data")
    data.__path__ = []
    utils = types.ModuleType("utils")
    utils.__path__ = []
    logger = types.ModuleType("utils.logger")
    logger.get_logger = lambda _: types.SimpleNamespace(info=lambda *_: None)

    def load(path, name):
        module = types.ModuleType(name)
        module.__file__ = str(path)
        exec(compile(path.read_bytes(), str(path), "exec"), module.__dict__)
        return module

    modules = {"config": config, "config.settings": settings, "data": data,
               "utils": utils, "utils.logger": logger}
    with patch.dict(sys.modules, modules):
        pre = load(root / "data/preprocessor.py", "data.preprocessor")
        sys.modules["data.preprocessor"] = pre
        lag = load(root / "features/lag_features.py", "features.lag_features")
    return pre.DataPreprocessor, lag.LagFeatures


def canonicalizer(processor):
    settings = ({} if "apply_source_quality_exclusions" not in processor.validate.__code__.co_varnames
                else {"apply_source_quality_exclusions": False})
    return lambda frame: processor.validate(frame, **settings)


class LegacyPriceFidelityTests(unittest.TestCase):
    def test_real_shock_survives_weekly_feature_but_copied_value_is_not_a_label(self):
        Preprocessor, LagFeatures = legacy_feature_fixture_classes()
        rows = [
            raw_row(str(day.date()), 30 if day.day >= 8 else 20)
            for day in pd.date_range("2026-02-01", CUTOFF)
        ]
        # Unobserved 900 must not be included as a target or manufacture a shock.
        rows[4]["price_index"], rows[4]["is_observed"] = 900, False
        raw = pd.DataFrame([*rows, raw_row(LATER, 40)])
        canonicalize = canonicalizer(Preprocessor())
        stable = require_observed_prefix_stability(raw, CUTOFF, canonicalize)
        self.assertEqual(stable["prefix_observed_rows"], 8)
        panel = canonicalize(raw)
        copied = panel.loc[panel.report_date.eq(pd.Timestamp("2026-02-05"))].iloc[0]
        self.assertFalse(copied.is_observed)
        self.assertTrue(pd.isna(copied.observed_price))
        self.assertEqual(copied.price_index, 20)
        featured = LagFeatures().transform(panel)
        weekly_move = featured.loc[featured.report_date.eq(pd.Timestamp(CUTOFF)), "price_pct_change_7d"].item()
        self.assertAlmostEqual(weekly_move, 0.5)


if __name__ == "__main__":
    unittest.main()
