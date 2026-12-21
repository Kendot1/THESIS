"""Fictional, no-fit checks for the matched weekly development diagnostics."""

from copy import deepcopy
from datetime import date
import unittest

import pandas as pd

from evaluation import development_price_snapshot as dev
from evaluation.prospective_horizons_v3 import target_bounds
from evaluation.verified_price_inputs import PHYSICAL_UNIT_REGISTRY_POLICY
from evaluation.weekly_volatility_diagnostics import compare_weekly_volatility
from test_development_price_snapshot import fixture
from test_verified_price_inputs import preprocessor_from_checked_source

SERIES = "Produce||Fixture Bean||Loose||Local||kg"
SECOND = "Produce||Fixture Bean||Pack||Local||piece"
ORIGIN = "2026-01-30"
ACTUALS = (110.0, 130.0, 130.0, 115.0)
CANDIDATE = (112.0, 124.0, 126.0, 116.0)
REFERENCE = (110.0,) * 4
DIGEST = "a" * 64


def receipt(origin):
    return {
        "status": "reviewed_inputs_prepared", "physical_unit_registry_policy": PHYSICAL_UNIT_REGISTRY_POLICY,
        "feature_cutoff_utc": origin + "T14:00:00+00:00",
        "latest_input_review_at_utc": origin + "T11:00:00+00:00",
        "input_panel_sha256": DIGEST,
    }


def report_fixture(*, origins=(ORIGIN,), series=(SERIES,), actuals=ACTUALS, anchor=100.0):
    report = {
        "contract": dev.AUDIT_CONTRACT, "label_policy": dev.LABEL_POLICY, "target_definition": dev.TARGET_DEFINITION,
        "prospective_result": False, "training_authorized": False, "publication_authorized": False,
        "history_start": "2026-01-01", "development_start": min(origins), "development_through": "2026-04-01",
        "reserved_from": "2026-10-06", "latest_closed_label_day_in_scope": "2026-04-01",
        "labels_available_strictly_before_utc": "2026-04-02T00:00:00+08:00", "max_anchor_age_days": 7,
        "origins": {origin: receipt(origin) for origin in origins}, "targets": [],
        "label_panel": {"status": "reviewed_inputs_prepared", "physical_unit_registry_policy": PHYSICAL_UNIT_REGISTRY_POLICY},
    }
    for origin in origins:
        for name in series:
            for step, actual in enumerate(actuals, 1):
                start, end = target_bounds(date.fromisoformat(origin), "weekly", step)
                report["targets"].append({
                    "series": name, "origin": origin, "forecast_horizon": "weekly", "forecast_step": step,
                    "target_period_start": start.isoformat(), "target_period_end": end.isoformat(),
                    "period_days": 7, "observed_days": 7, "target_status": "complete_reviewed_label", "actual": actual,
                    "anchor_status": "origin_known_persistence", "anchor_report_date": origin,
                    "anchor_age_days": 0, "anchor": anchor, "input_panel_sha256": DIGEST,
                    "latest_input_review_at_utc": report["origins"][origin]["latest_input_review_at_utc"],
                })
    return report


def forecast_rows(report, values):
    return [
        {
            **{field: row[field] for field in dev.KEY_FIELDS},
            "feature_cutoff": report["origins"][row["origin"]]["feature_cutoff_utc"],
            "frozen_at": row["origin"] + "T21:00:00+08:00",
            "input_panel_sha256": row["input_panel_sha256"],
            "anchor": row["anchor"], "prediction": values[row["forecast_step"] - 1], "prediction_status": "active",
        }
        for row in report["targets"] if row["forecast_horizon"] == "weekly"
    ]


class WeeklyVolatilityDiagnosticsTests(unittest.TestCase):
    def run_comparison(self, report=None, **overrides):
        report = report if report is not None else report_fixture()
        defaults = {
            "candidate_rows": forecast_rows(report, CANDIDATE), "price_only_rows": forecast_rows(report, REFERENCE),
            "material_move_by_series": {SERIES: 5.0}, "amplitude_tolerance": 0.2,
        }
        return compare_weekly_volatility(report, **{**defaults, **overrides})

    def test_matched_levels_and_offset_vs_weekly_shape(self):
        result = self.run_comparison()
        self.assertEqual(result["status"], "descriptive_matched_development")
        self.assertEqual(result["coverage"]["matched_keys"], 4)
        self.assertEqual(result["coverage"]["expected_keys"], 4)
        score = result["by_series"][SERIES]
        self.assertEqual(score["level_mae"], {"persistence": 21.25, "price_only": 11.25, "candidate": 3.25})
        first = score["anchor_to_first_week"]
        self.assertEqual(first["actual_mean_abs_move"], 10.0)
        self.assertEqual(first["by_model"]["price_only"]["material_direction_hits"], 1)
        self.assertEqual(first["by_model"]["candidate"]["proportionate_on_material"], 1)
        within = score["within_path_weeks"]
        self.assertEqual((within["material_actual"], within["steady_actual"]), (2, 1))
        self.assertEqual((within["material_actual_up"], within["material_actual_down"]), (1, 1))
        self.assertEqual(within["by_model"]["candidate"]["material_up_hits"], 1)
        self.assertEqual(within["by_model"]["candidate"]["material_down_hits"], 1)
        self.assertAlmostEqual(within["actual_mean_abs_move"], 35 / 3)
        self.assertEqual(within["by_model"]["candidate"]["mean_abs_move"], 8.0)
        self.assertEqual(within["by_model"]["candidate"]["amplitude_mae_on_material"], 6.5)
        self.assertEqual(within["by_model"]["candidate"]["material_direction_hits"], 2)
        self.assertEqual(within["by_model"]["candidate"]["under_reaction_on_material"], 2)
        self.assertEqual(within["by_model"]["price_only"]["direction_accuracy_on_material"], 0.0)
        self.assertEqual(within["by_model"]["candidate"]["false_material_movement_rate"], 0.0)
        ranges = score["four_week_ranges"]
        self.assertEqual(ranges["actual_mean_range"], 20.0)
        self.assertEqual(ranges["by_model"]["candidate"]["mean_range"], 14.0)
        self.assertEqual(ranges["by_model"]["price_only"]["below_material_range_on_material_actuals"], 1)
        for flag in ("input_evidence_authenticated_here", "prospective_result", "selection_authorized",
                     "training_authorized", "publication_authorized"):
            self.assertIs(result[flag], False)

    def test_matching_forecast_keys_does_not_verify_retail_market_membership(self):
        report = report_fixture()
        # A report-wide count is not a list of contributing markets for a product/day.
        report["label_panel"]["reported_market_count"] = 12
        for observed_days, status in ((7, "descriptive_matched_development"),
                                      (6, "withheld_incomplete_coverage")):
            with self.subTest(observed_days=observed_days):
                report["targets"][0]["observed_days"] = observed_days
                result = self.run_comparison(report)
                self.assertEqual(result["status"], status)
                self.assertEqual(result["target_price_basis"],
                                 "mean_of_seven_reviewed_daily_ncr_product_index_values")
                self.assertIs(result["retail_market_membership_verified"], False)

    def test_input_order_cannot_change_matched_metrics(self):
        report = report_fixture(origins=(ORIGIN, "2026-01-31"))
        result = self.run_comparison(report)
        lead_sorted = deepcopy(report)
        lead_sorted["targets"].reverse()
        candidate = forecast_rows(lead_sorted, CANDIDATE)
        candidate.reverse()
        self.assertEqual(self.run_comparison(lead_sorted, candidate_rows=candidate), result)

    def test_noisy_and_tiny_changes_are_separately_visible(self):
        report = report_fixture()
        for values, expected in [
            ((115.0, 140.0, 150.0, 170.0), (1, 1, 1, 1, 1)),
            ((110.0, 111.0, 112.0, 111.0), (2, 0, 0, 0, 0)),
        ]:
            with self.subTest(values=values):
                result = self.run_comparison(report, candidate_rows=forecast_rows(report, values))
                measured = result["by_series"][SERIES]["within_path_weeks"]["by_model"]["candidate"]
                self.assertEqual(tuple(measured[key] for key in (
                    "direction_hits_on_material", "material_direction_hits", "over_reaction_on_material",
                    "reversed_on_material", "false_material_movements_on_steady",
                )), expected)

    def test_exact_decimal_boundary_and_empty_denominator(self):
        report = report_fixture(anchor=100.10, actuals=(100.30, 100.40, 100.40, 100.40))
        result = self.run_comparison(
            report, material_move_by_series={SERIES: 0.20},
            candidate_rows=forecast_rows(report, (100.30, 100.40, 100.40, 100.40)),
            price_only_rows=forecast_rows(report, (100.10,) * 4),
        )
        metrics = result["by_series"][SERIES]
        first, within = metrics["anchor_to_first_week"], metrics["within_path_weeks"]
        self.assertEqual(first["material_actual"], 1)
        self.assertEqual(first["by_model"]["candidate"]["material_direction_hit_rate"], 1.0)
        self.assertIsNone(first["by_model"]["candidate"]["false_material_movement_rate"])
        self.assertEqual(within["material_actual"], 0)
        for model in within["by_model"].values():
            self.assertIsNone(model["material_direction_hit_rate"])
            self.assertIsNone(model["amplitude_mae_on_material"])

    def test_incomplete_truth_withholds_all_model_metrics(self):
        for update in ({"observed_days": 6}, {"observed_days": True}, {"actual": float("nan")},
                       {"actual": None}, {"actual": 0}, {"target_status": "missing_verified_target_days"}):
            report = report_fixture()
            report["targets"][1].update(update)
            with self.subTest(update=update):
                result = self.run_comparison(report)
                self.assertEqual(result["status"], "withheld_incomplete_coverage")
                self.assertEqual(result["coverage"]["complete_reviewed_truth"], 3)
                self.assertEqual(result["coverage"]["matched_keys"], 3)
                self.assertIsNone(result["by_series"])

    def test_missing_target_prediction_or_anchor_cannot_shrink_denominator(self):
        report = report_fixture()
        candidate, reference = forecast_rows(report, CANDIDATE), forecast_rows(report, REFERENCE)
        candidate.pop(1)
        reference[2].update(prediction=None, prediction_status="missing", status_reason="fixture not available")
        report["targets"][0].update(anchor_status="stale_verified_origin_anchor", anchor=None)
        result = self.run_comparison(report, candidate_rows=candidate, price_only_rows=reference)
        self.assertEqual(result["coverage"]["candidate_keys"], 3)
        self.assertEqual(result["coverage"]["price_only_available"], 3)
        self.assertEqual(result["coverage"]["origin_known_anchor"], 3)
        self.assertEqual(result["coverage"]["matched_keys"], 1)
        self.assertIsNone(result["by_series"])
        del report["targets"][1]
        result = self.run_comparison(report, candidate_rows=candidate, price_only_rows=reference)
        self.assertEqual(result["coverage"]["snapshot_keys"], 3)
        self.assertEqual(result["coverage"]["expected_keys"], 4)
        self.assertIsNone(result["by_series"])

    def test_missing_genuine_panel_reports_coverage_instead_of_a_fake_anchor(self):
        report = report_fixture()
        report["origins"][ORIGIN].update(
            status="no_reviewed_source_rows_for_cutoff", input_panel_sha256=None, latest_input_review_at_utc=None,
        )
        for row in report["targets"]:
            row.update(anchor_status="missing_verified_origin_anchor", input_panel_sha256=None,
                       latest_input_review_at_utc=None, anchor_report_date=None, anchor_age_days=None, anchor=None)
        result = self.run_comparison(report, candidate_rows=[], price_only_rows=[])
        self.assertEqual(result["coverage"]["complete_reviewed_truth"], 4)
        self.assertEqual(result["coverage"]["origin_known_anchor"], 0)
        self.assertEqual(result["coverage"]["matched_keys"], 0)
        self.assertIsNone(result["by_series"])

    def test_unreviewed_label_panel_cannot_supply_truth(self):
        report = report_fixture()
        report["label_panel"] = {"status": "no_reviewed_source_rows_for_cutoff"}
        result = self.run_comparison(report)
        self.assertEqual(result["coverage"]["complete_reviewed_truth"], 0)
        self.assertIsNone(result["by_series"])
        report["label_panel"] = {"status": "reviewed_inputs_prepared", "physical_unit_registry_policy": None}
        with self.assertRaisesRegex(ValueError, "physical-unit registry"):
            self.run_comparison(report)

    def test_fallback_is_a_real_matched_persistence_row_not_hidden(self):
        report = report_fixture()
        rows = forecast_rows(report, CANDIDATE)
        rows[1].update(prediction=100, prediction_status="fallback", status_reason="unavailable fixture")
        result = self.run_comparison(report, candidate_rows=rows)
        self.assertEqual(result["coverage"]["candidate_fallback"], 1)
        self.assertEqual(result["coverage"]["matched_keys"], 4)
        rows[1]["prediction"] = 101
        with self.assertRaisesRegex(ValueError, "Fallback"):
            self.run_comparison(report, candidate_rows=rows)

    def test_exact_keys_reject_duplicates_partial_identity_and_shifted_windows(self):
        report = report_fixture()
        for change in ({"series": "Produce||Fixture Bean||Loose||Other||kg"}, {"series": SERIES[:-2] + "piece"},
                       {"target_period_start": "2026-02-01"}, {"origin": "2026-01-31"},
                       {"forecast_step": True}, {"forecast_horizon": "daily"}):
            rows = forecast_rows(report, CANDIDATE)
            rows[0].update(change)
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, "weekly target key"):
                self.run_comparison(report, candidate_rows=rows)
        rows = forecast_rows(report, CANDIDATE)
        rows[0] = dict(rows[1])
        with self.assertRaisesRegex(ValueError, "duplicate"):
            self.run_comparison(report, candidate_rows=rows)

    def test_origin_panel_anchor_and_strict_freeze_are_matched(self):
        report = report_fixture()
        for change in (
            {"anchor": 101}, {"feature_cutoff": ORIGIN + "T21:59:59+08:00"},
            {"frozen_at": ORIGIN + "T19:00:00+08:00"},  # Meets the latest review: not strictly after.
            {"frozen_at": ORIGIN + "T22:00:01+08:00"}, {"input_panel_sha256": "b" * 64},
        ):
            rows = forecast_rows(report, CANDIDATE)
            rows[0].update(change)
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, "panel|anchor"):
                self.run_comparison(report, candidate_rows=rows)

    def test_multiple_origins_are_not_independent_trials_or_mixed_units(self):
        report = report_fixture(origins=(ORIGIN, "2026-01-31"), series=(SERIES, SECOND))
        result = self.run_comparison(report, material_move_by_series={SERIES: 5.0, SECOND: 25.0})
        self.assertEqual(result["coverage"]["matched_keys"], 16)
        for score in result["by_series"].values():
            self.assertEqual(score["four_week_ranges"]["paths"], 2)
            self.assertEqual(score["unique_observed_weeks"], 4)
            self.assertEqual(score["within_path_weeks"]["transitions"], 6)
        self.assertEqual(result["by_series"][SERIES]["within_path_weeks"]["material_actual"], 4)
        self.assertEqual(result["by_series"][SECOND]["within_path_weeks"]["material_actual"], 0)
        report["targets"][-1]["actual"] = 999
        with self.assertRaisesRegex(ValueError, "Conflicting observed labels"):
            self.run_comparison(report, material_move_by_series={SERIES: 5.0, SECOND: 25.0})

    def test_full_scope_and_valid_thresholds_are_required(self):
        report = report_fixture(series=(SERIES, SECOND))
        for invalid in ({SERIES: 5}, {SERIES: True}, {SERIES: 0}, {SERIES[:-2] + "P/unit": 5}):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                self.run_comparison(report, material_move_by_series=invalid)
        with self.assertRaises(ValueError):
            self.run_comparison(report, material_move_by_series={SERIES: 5, SECOND: 5}, amplitude_tolerance=1)

    def test_reserved_scope_refused_before_targets_or_forecasts_are_read(self):
        class NoTargetAccess(dict):
            def __getitem__(self, key):
                if key == "targets":
                    raise AssertionError("Touched targets before reserved scope admission")
                return super().__getitem__(key)

        report = report_fixture(origins=("2026-09-10",))
        report.update(
            development_through="2026-10-05", latest_closed_label_day_in_scope="2026-10-05",
            labels_available_strictly_before_utc="2026-10-06T00:00:00+08:00",
        )
        with self.assertRaisesRegex(ValueError, "Reserved weekly target"):
            compare_weekly_volatility(
                NoTargetAccess(report), candidate_rows=object(), price_only_rows=object(),
                material_move_by_series={SERIES: 5.0}, amplitude_tolerance=0.2,
            )

    def test_unclosed_or_other_horizon_prices_are_not_read(self):
        class NoPriceAccess(dict):
            def get(self, key, default=None):
                if key == "actual":
                    raise AssertionError("Read unclosed or undesired actual")
                return super().get(key, default)

        report = report_fixture()
        report.update(latest_closed_label_day_in_scope="2026-02-10",
                      labels_available_strictly_before_utc="2026-02-11T00:00:00+08:00")
        report["targets"][1:] = [NoPriceAccess(row) for row in report["targets"][1:]]
        report["targets"].append(NoPriceAccess(forecast_horizon="monthly"))
        result = self.run_comparison(report)
        self.assertEqual(result["coverage"]["complete_reviewed_truth"], 1)
        self.assertIsNone(result["by_series"])

    def test_entry_accepts_the_real_development_adapter_fixture(self):
        raw, reviewed = fixture()
        for row, proof in zip(raw, reviewed):
            day = date.fromisoformat(row["report_date"])
            values = [value for step, value in enumerate(ACTUALS, start=1)
                      if target_bounds(date.fromisoformat(ORIGIN), "weekly", step)[0] <= day
                      <= target_bounds(date.fromisoformat(ORIGIN), "weekly", step)[1]]
            row["price_index"] = proof["price_index"] = str(values[0] if values else 100.0)
        _, prepared = dev.prepare_development_snapshot(
            preprocessor_from_checked_source(), pd.DataFrame(raw), pd.DataFrame(reviewed),
            origins=[{"origin": ORIGIN, "feature_cutoff": ORIGIN + "T22:00:00+08:00"}],
            declared_series=[SERIES], history_start="2026-01-24", development_start=ORIGIN,
            development_through="2026-03-01", label_cutoff="2026-03-02T22:00:00+08:00",
        )
        # These assertions simulate only the expected diagnostic join/movement;
        # the numbers are supplied fictional forecasts, not generated by a model.
        pristine = deepcopy(prepared)
        result = self.run_comparison(prepared)
        self.assertEqual(result["coverage"]["matched_keys"], 4)
        self.assertEqual(result["by_series"][SERIES]["level_mae"]["candidate"], 3.25)
        self.assertEqual(pristine, prepared)


if __name__ == "__main__":
    unittest.main()
