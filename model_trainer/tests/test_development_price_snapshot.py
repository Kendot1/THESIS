"""Synthetic no-fit tests of the reviewed point-in-time development adapter."""

from datetime import date, timedelta
from hashlib import sha256
import csv
import io
import unittest

import pandas as pd

from evaluation import development_price_snapshot as dev
from test_verified_price_inputs import preprocessor_from_checked_source

SERIES = "Produce||Fixture Bean||Loose||Local||kg"
SECOND_SERIES = "Produce||Fixture Bean||Pack||Local||piece"
MONTHS = "January February March April May June July August September October November December".split()
ORIGIN = "2026-01-30"
CUTOFF = "2026-01-30T22:00:00+08:00"
LABEL_CUTOFF = "2026-03-02T22:00:00+08:00"
FROZEN_COLS = (
    *dev.KEY_FIELDS, "feature_cutoff", "frozen_at", "input_panel_sha256", "anchor",
    "prediction", "prediction_status", "status_reason",
)


def fake_day(day, series=SERIES):
    day = date.fromisoformat(day) if isinstance(day, str) else day
    d = day.isoformat()
    key = dict(zip(dev.SERIES_FIELDS, series.split("||"), strict=True))
    value = "20.00" if d <= ORIGIN else "40.00"
    url = (
        f"https://www.da.gov.ph/wp-content/uploads/{day:%Y/%m}/"
        f"Daily-Price-Index-{MONTHS[day.month - 1]}-{day.day}-{day.year}.pdf"
    )
    raw = {**key, "report_date": d, "price_index": value, "source_pdf": url, "is_observed": True}
    proof = {
        **raw, "pdf_report_date": d, "market": "NCR", "statistic": "ncr_prevailing_retail",
        "source_unit": key["unit"], "pdf_sha256": sha256(("synthetic-pdf:" + d).encode()).hexdigest(),
        "pdf_page": "1",
        "pdf_cell": f"table1:row-{key['product_variant']}:prevailing", "mapping_ref": "synthetic-reviewed-map",
        "captured_at": d + "T18:00:00+08:00", "reviewed_at": d + "T19:00:00+08:00",
    }
    return raw, proof


def fixture(series=(SERIES,)):
    a, b = date(2026, 1, 24), date(2026, 3, 1)
    rows, proofs = zip(*(fake_day(a + timedelta(days=i), s)
                         for s in series for i in range((b - a).days + 1)), strict=True)
    return list(rows), list(proofs)


def candidate_rows(report):
    return [{
        **{field: row[field] for field in dev.KEY_FIELDS},
        "feature_cutoff": report["origins"][row["origin"]]["feature_cutoff_utc"],
        "frozen_at": report["origins"][row["origin"]]["feature_cutoff_utc"],
        "input_panel_sha256": row["input_panel_sha256"],
        "anchor": row["anchor"], "prediction": row["actual"],
        "prediction_status": "active", "status_reason": "",
    } for row in report["targets"] if row["actual"] is not None and row["anchor"] is not None]


def candidate_envelope(rows, **changes):
    output = io.StringIO(newline="")
    writer = csv.DictWriter(output, fieldnames=FROZEN_COLS, lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    payload = output.getvalue().encode()
    receipt = {
        "policy": dev.CANDIDATE_POLICY, "target_definition": dev.TARGET_DEFINITION,
        "forecast_sha256": sha256(payload).hexdigest(), "original_availability_verified": True,
        "development_only_verified": True, "independent_review_ref": "synthetic receipt; not real evidence",
        "model_id": "synthetic-candidate", "model_metadata_sha256": "c" * 64,
        **changes,
    }
    return {"candidate_csv": payload, "candidate_receipt": receipt}


class RecordingPreprocessor:
    def __init__(self, implementation):
        self.implementation = implementation
        self.calls = []

    def prepare_verified_prospective(self, raw, reviewed_cells, cutoff):
        self.calls.append((list(raw.report_date), list(reviewed_cells.report_date), cutoff))
        return self.implementation.prepare_verified_prospective(raw, reviewed_cells, cutoff)


class DevelopmentPriceSnapshotTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.implementation = preprocessor_from_checked_source()

    def setUp(self):
        self.recording = RecordingPreprocessor(self.implementation)
        self.raw, self.review = fixture()

    def run_adapter(self, **changes):
        scope = {
            "origins": [{"origin": ORIGIN, "feature_cutoff": CUTOFF}],
            "declared_series": [SERIES], "history_start": "2026-01-24",
            "development_start": ORIGIN, "development_through": "2026-03-01",
            "label_cutoff": LABEL_CUTOFF,
            **changes,
        }
        return dev.prepare_development_snapshot(
            self.recording, pd.DataFrame(self.raw), pd.DataFrame(self.review), **scope)

    def test_real_verified_prep_runs_at_each_origin_and_label_cutoff(self):
        origins = [
            {"origin": "2026-01-31", "feature_cutoff": "2026-01-31T22:00:00+08:00"},
            {"origin": ORIGIN, "feature_cutoff": CUTOFF},
        ]
        panels, report = self.run_adapter(origins=origins)
        self.assertEqual(list(panels), [ORIGIN, "2026-01-31"])
        self.assertEqual(len(self.recording.calls), 3)
        self.assertEqual([max(call[0]) for call in self.recording.calls], [ORIGIN, "2026-01-31", "2026-03-01"])
        self.assertEqual([max(call[1]) for call in self.recording.calls], [ORIGIN, "2026-01-31", "2026-03-01"])
        self.assertEqual([call[2] for call in self.recording.calls], [
            "2026-01-30T14:00:00+00:00", "2026-01-31T14:00:00+00:00", "2026-03-02T14:00:00+00:00",
        ])
        self.assertEqual({r["anchor"] for r in report["targets"] if r["origin"] == ORIGIN}, {20.0})
        self.assertEqual({r["anchor"] for r in report["targets"] if r["origin"] == "2026-01-31"}, {40.0})
        self.assertNotEqual(report["origins"][ORIGIN]["input_panel_sha256"],
                            report["origins"]["2026-01-31"]["input_panel_sha256"])
        self.assertIs(report["prospective_result"], False)
        self.assertIs(report["training_authorized"], False)
        self.assertIs(report["publication_authorized"], False)

    def test_exact_v3_daily_full_week_and_next_month_keys(self):
        _, report = self.run_adapter()
        self.assertEqual(report["target_definition"], "daily7_fullweek4_fullmonth1")
        self.assertEqual(report["eligible_keys"], 12)
        expected = {}
        for row in report["targets"]:
            expected[(row["forecast_horizon"], row["forecast_step"])] = (
                row["target_period_start"], row["target_period_end"], row["observed_days"])
            self.assertEqual(row["actual"], 40.0)
            self.assertEqual(row["anchor"], 20.0)
        self.assertEqual(expected["daily", 1], ("2026-01-31", "2026-01-31", 1))
        self.assertEqual(expected["daily", 7], ("2026-02-06", "2026-02-06", 1))
        self.assertEqual(expected["weekly", 1], ("2026-02-02", "2026-02-08", 7))
        self.assertEqual(expected["weekly", 4], ("2026-02-23", "2026-03-01", 7))
        self.assertEqual(expected["monthly", 1], ("2026-02-01", "2026-02-28", 28))
        self.assertIsNone(report["by_horizon"]["monthly"]["candidate_on_same_eligible_keys"])

    def test_exact_series_does_not_merge_similar_name_or_unit(self):
        self.raw, self.review = fixture(series=(SERIES, SECOND_SERIES))
        _, one = self.run_adapter()
        self.assertEqual({row["series"] for row in one["targets"]}, {SERIES})
        self.assertGreater(one["raw_scope_skips"]["outside_declared_identity"], 0)
        _, both = self.run_adapter(declared_series=[SERIES, SECOND_SERIES])
        self.assertEqual({row["series"] for row in both["targets"]}, {SERIES, SECOND_SERIES})
        self.assertEqual(both["eligible_keys"], 24)

    def test_unknown_in_origin_panel_if_review_was_later_that_day(self):
        idx = next(i for i, r in enumerate(self.review) if r["report_date"] == ORIGIN)
        self.review[idx]["reviewed_at"] = "2026-01-30T22:30:00+08:00"
        panels, report = self.run_adapter()
        self.assertLess(panels[ORIGIN].report_date.max(), pd.Timestamp(ORIGIN))
        self.assertEqual(report["origins"][ORIGIN]["review_rejections"], {"review_not_available_by_cutoff": 1})
        cutoff_audit = report["origins"][ORIGIN]["raw_rejections"]
        self.assertIn("same_row_review_missing_at_cutoff", cutoff_audit)
        self.assertEqual({row["anchor_report_date"] for row in report["targets"]}, {"2026-01-29"})

    def test_later_label_review_is_not_retroactively_available(self):
        idx = next(i for i, r in enumerate(self.review) if r["report_date"] == "2026-02-02")
        self.review[idx]["reviewed_at"] = "2026-02-03T00:00:00+08:00"
        _, report = self.run_adapter(label_cutoff="2026-02-03T00:00:00+08:00")
        targets = {r["target_period_start"]: r for r in report["targets"] if r["forecast_horizon"] == "daily"}
        self.assertEqual(targets["2026-02-02"]["target_status"], "missing_verified_target_days")
        self.assertIsNone(targets["2026-02-02"]["actual"])
        self.assertEqual(targets["2026-02-03"]["target_status"], "target_not_closed_by_label_cutoff")
        self.assertIsNone(targets["2026-02-03"]["observed_days"])
        self.assertEqual(max(self.recording.calls[-1][0]), "2026-02-02")

    def test_imputed_value_cannot_complete_a_week_or_month_label(self):
        idx = next(i for i, row in enumerate(self.raw) if row["report_date"] == "2026-02-04")
        self.raw[idx].update(is_observed=False, price_index="999")
        _, report = self.run_adapter()
        r = next(r for r in report["targets"] if r["forecast_horizon"] == "weekly" and r["forecast_step"] == 1)
        m = next(r for r in report["targets"] if r["forecast_horizon"] == "monthly")
        self.assertEqual((r["observed_days"], r["period_days"], r["actual"]), (6, 7, None))
        self.assertEqual((m["observed_days"], m["period_days"], m["actual"]), (27, 28, None))
        self.assertEqual(report["eligible_keys"], 9)
        self.assertEqual(report["target_status_counts"]["missing_verified_target_days"], 3)

    def test_reserved_or_late_rows_never_reach_the_preprocessor(self):
        extra_raw, extra_proof = fake_day("2026-10-06")
        late_raw, late_proof = fake_day("2026-03-02")
        self.raw += [extra_raw, late_raw]
        self.review += [extra_proof, late_proof]
        _, report = self.run_adapter()
        self.assertEqual(report["raw_scope_skips"], {"after_development_ceiling": 1, "reserved_holdout_day": 1})
        self.assertEqual(report["review_scope_skips"], report["raw_scope_skips"])
        self.assertTrue(all(max(a) <= "2026-03-01" and max(b) <= "2026-03-01" for a,b,_ in self.recording.calls))
        self.assertNotIn("2026-10-06", {r["target_period_end"] for r in report["targets"]})

    def test_target_bounds_crossing_holdout_are_retained_but_unscored(self):
        a, b = fake_day("2026-09-30")
        self.raw, self.review = [a], [b]
        late = {"origin": "2026-09-30", "feature_cutoff": "2026-09-30T22:00:00+08:00"}
        _, report = self.run_adapter(
            origins=[late], history_start="2026-09-30", development_start="2026-09-30",
            development_through="2026-10-05", label_cutoff="2026-10-06T00:00:00+08:00",
        )
        self.assertEqual(len(report["targets"]), 12)
        self.assertTrue(any(row["target_status"] == "reserved_holdout_target" for row in report["targets"]))
        for row in report["targets"]:
            if row["target_status"] == "reserved_holdout_target":
                self.assertIsNone(row["actual"])
                self.assertIsNone(row["observed_days"])

    def test_bad_scope_rejects_without_running_preprocessor(self):
        for options in [
            {"development_through": "2026-10-06"},
            {"reserved_from": "2026-11-01"},
            {"label_cutoff": "2026-10-06T00:00:01+08:00"},
            {"origins": [{"origin": ORIGIN, "feature_cutoff": "2026-01-31T04:00:00+08:00"}]},
            {"origins": [{"origin": ORIGIN, "feature_cutoff": "2026-01-30T22:00:00"}]},
            {"origins": [{"origin": ORIGIN, "feature_cutoff": CUTOFF}] * 2},
            {"origins": [{}]},
            {"declared_series": [SERIES, SERIES]},
        ]:
            with self.subTest(options=options), self.assertRaises(ValueError):
                self.run_adapter(**options)
        self.assertFalse(self.recording.calls)

    def test_stale_or_missing_anchor_never_becomes_persistence(self):
        self.raw = [r for r in self.raw if not "2026-01-25" <= r["report_date"] <= ORIGIN]
        _, report = self.run_adapter(max_anchor_age_days=5)
        self.assertEqual(report["eligible_keys"], 0)
        self.assertEqual(report["anchor_status_counts"], {"stale_verified_origin_anchor": 12})
        self.assertTrue(all(r["anchor"] is None and r["anchor_age_days"] == 6 for r in report["targets"]))
        self.raw = [r for r in self.raw if r["report_date"] > ORIGIN]
        _, report = self.run_adapter()
        self.assertEqual(report["anchor_status_counts"], {"missing_verified_origin_anchor": 12})

    def test_frozen_candidate_scores_exactly_the_same_eligible_population(self):
        _, baseline = self.run_adapter()
        _, scored = self.run_adapter(**candidate_envelope(candidate_rows(baseline)))
        self.assertEqual(scored["matched_candidate_keys"], 12)
        self.assertTrue(scored["comparison_complete_on_eligible_keys"])
        self.assertEqual(scored["candidate_model_id"], "synthetic-candidate")
        for h, n in (("daily", 7), ("weekly", 4), ("monthly", 1)):
            metrics = scored["by_horizon"][h]
            self.assertEqual(metrics["candidate_on_same_eligible_keys"]["n"], n)
            self.assertEqual(metrics["persistence_on_eligible_keys"]["n"], n)
            self.assertEqual(metrics["candidate_on_same_eligible_keys"]["mae"], 0.0)
            self.assertEqual(metrics["persistence_on_eligible_keys"]["mae"], 20.0)
        self.assertTrue(all(r["candidate_status"] == "matched_candidate_active" for r in scored["targets"]))

    def test_missing_candidate_key_withholds_comparative_metrics(self):
        _, baseline = self.run_adapter()
        _, report = self.run_adapter(**candidate_envelope(candidate_rows(baseline)[1:]))
        self.assertEqual(report["eligible_keys"], 12)
        self.assertEqual(report["matched_candidate_keys"], 11)
        self.assertFalse(report["comparison_complete_on_eligible_keys"])
        self.assertTrue(all(v["candidate_on_same_eligible_keys"] is None for v in report["by_horizon"].values()))
        self.assertEqual(report["candidate_status_counts_on_eligible"]["candidate_key_unavailable"], 1)

    def test_duplicate_wrong_series_or_wrong_target_contract_cannot_pair(self):
        _, baseline = self.run_adapter()
        expected = candidate_rows(baseline)
        bad_series = [dict(expected[0], series=SERIES.replace("Local", "Imported")), *expected[1:]]
        wrong_unit = [dict(expected[0], series=SERIES.replace("||kg", "||piece")), *expected[1:]]
        wrong_date = [dict(expected[0], target_period_end="2026-02-01"), *expected[1:]]
        for rows in (expected + expected[:1], bad_series, wrong_unit, wrong_date):
            with self.subTest(rows=len(rows)):
                _, report = self.run_adapter(**candidate_envelope(rows))
                self.assertEqual(report["candidate_check"], "candidate_keys_duplicate_or_outside_exact_scope")
                self.assertEqual(report["matched_candidate_keys"], 0)
        _, report = self.run_adapter(**candidate_envelope(expected, target_definition="rolling_daily7_weekly4_monthly30_v2"))
        self.assertEqual(report["candidate_check"], "candidate_receipt_or_artifact_not_verified")

    def test_candidate_input_cutoff_freeze_and_anchor_must_match(self):
        _, baseline = self.run_adapter()
        expected = candidate_rows(baseline)
        for changes, status in [
            ({"frozen_at": "2026-01-30T22:00:01+08:00"}, "candidate_not_available_on_exact_origin_cutoff"),
            ({"feature_cutoff": "2026-01-30T21:30:00+08:00"}, "candidate_not_available_on_exact_origin_cutoff"),
            ({"frozen_at": "2026-01-30T18:30:00+08:00"}, "candidate_frozen_before_verified_inputs"),
            ({"input_panel_sha256": "b" * 64}, "candidate_input_panel_or_anchor_mismatch"),
            ({"anchor": "20.01"}, "candidate_input_panel_or_anchor_mismatch"),
        ]:
            with self.subTest(changes=changes):
                rows = [dict(expected[0], **changes), *expected[1:]]
                _, report = self.run_adapter(**candidate_envelope(rows))
                self.assertEqual(report["targets"][0]["candidate_status"], status)
                self.assertIsNone(report["by_horizon"]["daily"]["candidate_on_same_eligible_keys"])

    def test_candidate_receipt_and_bytes_are_both_required(self):
        _, baseline = self.run_adapter()
        expected = candidate_rows(baseline)
        for envelope in [
            candidate_envelope(expected, original_availability_verified=False),
            candidate_envelope(expected, development_only_verified=False),
            candidate_envelope(expected, forecast_sha256="e" * 64),
            candidate_envelope(expected, model_metadata_sha256=None),
        ]:
            _, report = self.run_adapter(**envelope)
            self.assertEqual(report["candidate_check"], "candidate_receipt_or_artifact_not_verified")
            self.assertEqual(report["matched_candidate_keys"], 0)

    def test_optional_physical_unit_policy_binds_the_snapshot_identity(self):
        panels, report = self.run_adapter()
        panel = panels[ORIGIN]
        cutoff = dev._instant(CUTOFF)
        current = report["origins"][ORIGIN]["physical_unit_registry_policy"]
        another = "fixture-other-registry-policy"
        self.assertEqual(dev._panel_digest(panel, cutoff, current),
                         report["origins"][ORIGIN]["input_panel_sha256"])
        self.assertNotEqual(dev._panel_digest(panel, cutoff, another),
                            report["origins"][ORIGIN]["input_panel_sha256"])

    def test_prepared_manifest_is_order_stable_but_verifiable_input_change_matters(self):
        _, original = self.run_adapter()
        prior = original["origins"][ORIGIN]["input_panel_sha256"]
        self.raw.reverse()
        self.review.reverse()
        _, reordered = self.run_adapter()
        self.assertEqual(reordered["origins"][ORIGIN]["input_panel_sha256"], prior)
        for collection in (self.raw, self.review):
            for row in collection:
                if row["report_date"] == "2026-01-24":
                    row["price_index"] = "20.01"
        _, different = self.run_adapter()
        self.assertNotEqual(different["origins"][ORIGIN]["input_panel_sha256"], prior)
        self.assertEqual(different["targets"][0]["anchor"], original["targets"][0]["anchor"])


if __name__ == "__main__":
    unittest.main()
