"""Fictional offline receipts composed with the real reviewed price adapter."""

from copy import deepcopy
import unittest

import pandas as pd

from evaluation import development_price_snapshot as price
from evaluation import verified_weekly_news as news
from evaluation import weekly_price_news_receipt as both
from test_development_price_snapshot import (
    CUTOFF, LABEL_CUTOFF, ORIGIN, SECOND_SERIES, SERIES, fixture,
)
from test_verified_price_inputs import preprocessor_from_checked_source
from test_verified_weekly_news import receipt as fictional_news


FREEZE = "2026-01-30T21:00:00+08:00"


def article(**changes):
    fields = {
        "published_at": "2026-01-29T12:00:00+08:00", "published_date": "2026-01-29",
        "captured_at": "2026-01-29T14:00:00+08:00", "reviewed_at": "2026-01-30T20:00:00+08:00",
        "mapped_series": [tuple(SERIES.split("||"))],
    }
    return fictional_news(**{**fields, **changes})


def by_series(receipt):
    return {row["series"]: row for row in receipt["news_by_series"]}


class WeeklyPriceNewsReceiptTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.preprocessor = preprocessor_from_checked_source()

    def snapshot(self, *, history_start="2026-01-23", missing_day=None):
        raw, reviewed = fixture((SERIES, SECOND_SERIES))
        if missing_day is not None:
            raw = [row for row in raw if row["report_date"] != missing_day]
            reviewed = [row for row in reviewed if row["report_date"] != missing_day]
        return price.prepare_development_snapshot(
            self.preprocessor, pd.DataFrame(raw), pd.DataFrame(reviewed),
            origins=[{"origin": ORIGIN, "feature_cutoff": CUTOFF}],
            declared_series=[SERIES, SECOND_SERIES], history_start=history_start,
            development_start=ORIGIN, development_through="2026-03-01", label_cutoff=LABEL_CUTOFF,
        )

    def combined(self, snapshot=None, news_rows=(), absences=(), freeze=FREEZE):
        panels, report = self.snapshot() if snapshot is None else snapshot
        return both.prepare_combined_weekly_receipt(
            panels, report, origin=ORIGIN, frozen_at=freeze,
            news_receipts=news_rows, absence_receipts=absences,
        )

    def absence(self, series_row, **changes):
        values = {
            "series": series_row["series"], "forecast_origin_manila": ORIGIN,
            "policy": both.COVERAGE_POLICY, "news_freeze_policy": news.FREEZE_POLICY,
            "complete_for_declared_archive": True, "independent_review_verified": True,
            "publication_window_start_manila": "2026-01-23",
            "publication_window_end_manila": "2026-01-29",
            "series_evidence_sha256": series_row["series_evidence_sha256"],
            "qualifying_mapped_article_count": 0, "archive_manifest_sha256": "d" * 64,
            "coverage_review_sha256": "e" * 64,
            "capture_complete_at": "2026-01-30T00:30:00+08:00",
            "reviewed_at": "2026-01-30T20:30:00+08:00",
        }
        return {**values, **changes}

    def test_binds_one_exact_price_and_news_snapshot_to_all_weekly_keys(self):
        observed = self.snapshot()
        receipt, diagnostic = self.combined(observed, news_rows=[article()])
        self.assertEqual(receipt["price_input_panel_sha256"],
                         observed[1]["origins"][ORIGIN]["input_panel_sha256"])
        self.assertEqual(receipt["feature_cutoff_utc"], "2026-01-30T14:00:00+00:00")
        self.assertEqual(receipt["proposed_frozen_at_utc"], "2026-01-30T13:00:00+00:00")
        self.assertEqual(receipt["latest_used_instants_utc"], {
            "price_review": "2026-01-30T11:00:00+00:00",
            "news_or_absence": "2026-01-30T12:00:00+00:00",
            "combined": "2026-01-30T12:00:00+00:00",
        })
        self.assertEqual({(key["series"], key["forecast_step"]) for key in receipt["weekly_expected_keys"]},
                         {(series, step) for series in (SERIES, SECOND_SERIES) for step in (1, 2, 3, 4)})
        self.assertEqual(by_series(receipt)[SERIES]["reviewed_news_count_7d"], 1)
        self.assertIsNone(by_series(receipt)[SECOND_SERIES]["news_presence"])
        self.assertEqual(diagnostic["label_gate_counts"], {"all_seven_reviewed_days_attested": 8})
        self.assertFalse(diagnostic["model_checked"])
        self.assertFalse(diagnostic["scores_computed"])
        self.assertFalse(receipt["historical_freeze_verified"])
        self.assertFalse(receipt["training_authorized"])

    def test_news_intake_uses_proposed_freeze_before_conflict_resolution(self):
        observed = self.snapshot()
        expected, _ = self.combined(observed, news_rows=[article()])
        competing = article(source_content_sha256="d" * 64, review_sha256="e" * 64,
                            reviewed_at="2026-01-30T21:30:00+08:00")
        exact = article(source_content_sha256="f" * 64, review_sha256="c" * 64,
                        reviewed_at=FREEZE)
        actual, diagnostic = self.combined(observed, news_rows=[competing, exact, article()])
        self.assertEqual(actual, expected)
        self.assertEqual(diagnostic["news_review_rejections"], {"not_available_strictly_before_freeze": 2})

    def test_price_hash_scope_and_latest_used_review_are_required(self):
        observed = self.snapshot()
        with self.assertRaisesRegex(ValueError, "strictly before"):
            self.combined(observed, freeze="2026-01-30T19:00:00+08:00")
        with self.assertRaisesRegex(ValueError, "share the origin day"):
            self.combined(observed, freeze="2026-01-29T21:00:00+08:00")
        with self.assertRaisesRegex(ValueError, "no later than cutoff"):
            self.combined(observed, freeze="2026-01-30T22:00:01+08:00")
        tampered = {ORIGIN: observed[0][ORIGIN].copy(deep=True)}
        tampered[ORIGIN].loc[tampered[ORIGIN].index[0], "price_index"] = 37.0
        with self.assertRaisesRegex(ValueError, "differs from its origin digest"):
            self.combined((tampered, observed[1]))
        report = deepcopy(observed[1])
        report["targets"].remove(next(r for r in report["targets"] if r["forecast_horizon"] == "weekly"))
        with self.assertRaisesRegex(ValueError, "retain all four"):
            self.combined((observed[0], report))

    def test_missing_reviewed_target_day_never_rewrites_frozen_input_receipt(self):
        full = self.snapshot()
        partial = self.snapshot(missing_day="2026-02-02")
        first, _ = self.combined(full, news_rows=[article()])
        other, diagnostic = self.combined(partial, news_rows=[article()])
        self.assertEqual(first, other)
        self.assertEqual(diagnostic["label_gate_counts"], {
            "all_seven_reviewed_days_attested": 6, "all_seven_reviewed_days_required": 2,
        })
        for row in diagnostic["weekly_labels"]:
            if row["forecast_step"] == 1:
                self.assertEqual(row["label_diagnostic"], "all_seven_reviewed_days_required")

    def test_reserved_weekly_targets_never_read_their_actuals(self):
        raw, reviewed = fixture((SERIES, SECOND_SERIES))
        panels, report = price.prepare_development_snapshot(
            self.preprocessor, pd.DataFrame(raw), pd.DataFrame(reviewed),
            origins=[{"origin": ORIGIN, "feature_cutoff": CUTOFF}],
            declared_series=[SERIES, SECOND_SERIES], history_start="2026-01-23",
            development_start=ORIGIN, development_through="2026-02-20",
            reserved_from="2026-02-21", label_cutoff="2026-02-21T00:00:00+08:00",
        )

        class ForbiddenActual:
            def __float__(self):
                raise AssertionError("reserved actual must never be parsed")

        for target in report["targets"]:
            if target["forecast_horizon"] == "weekly" and target["target_status"] == "reserved_holdout_target":
                target["actual"] = ForbiddenActual()
        bound, diagnostic = self.combined((panels, report))
        self.assertEqual(len(bound["weekly_expected_keys"]), 8)
        self.assertEqual(diagnostic["label_gate_counts"], {
            "all_seven_reviewed_days_attested": 4, "reserved_holdout_target": 4,
        })

    def test_forged_complete_label_flag_and_price_only_candidate_do_not_become_evidence(self):
        panels, report = self.snapshot()
        baseline, _ = self.combined((panels, report))
        edited = deepcopy(report)
        row = next(r for r in edited["targets"] if r["forecast_horizon"] == "weekly")
        row["observed_days"] = 6
        row["candidate_prediction"] = 40.0
        row["candidate_status"] = "matched_candidate_active"
        edited["candidate_model_id"] = "synthetic price-only"
        merged, diagnostics = self.combined((panels, edited))
        self.assertEqual(baseline, merged)
        self.assertEqual(diagnostics["label_gate_counts"]["all_seven_reviewed_days_required"], 1)
        self.assertFalse(diagnostics["model_checked"])

    def test_only_matching_independent_completeness_claim_produces_zero(self):
        observed = self.snapshot()
        base, _ = self.combined(observed, news_rows=[article()])
        self.assertIsNone(by_series(base)[SECOND_SERIES]["news_presence"])
        proof = self.absence(by_series(base)[SECOND_SERIES])
        derived, _ = self.combined(observed, news_rows=[article()], absences=[proof])
        missing = by_series(derived)[SECOND_SERIES]
        self.assertEqual(missing["news_presence"], 0)
        self.assertEqual(missing["reviewed_news_count_7d"], 0)
        self.assertEqual(missing["news_status"], "independently_attested_absence_in_declared_archive")
        self.assertEqual(derived["latest_used_instants_utc"]["combined"], "2026-01-30T12:30:00+00:00")
        self.assertNotEqual(base["combined_input_sha256"], derived["combined_input_sha256"])

    def test_coverage_must_bind_exact_scope_and_have_completed_before_freeze(self):
        observed = self.snapshot()
        base, _ = self.combined(observed)
        for changes in (
            {"series_evidence_sha256": "a" * 64}, {"independent_review_verified": False},
            {"reviewed_at": FREEZE}, {"capture_complete_at": "2026-01-29T23:59:59+08:00"},
            {"publication_window_end_manila": "2026-01-28"}, {"qualifying_mapped_article_count": True},
        ):
            with self.subTest(changes=changes):
                proof = self.absence(by_series(base)[SECOND_SERIES], **changes)
                bound, _ = self.combined(observed, absences=[proof])
                self.assertIsNone(by_series(bound)[SECOND_SERIES]["news_presence"])
        proof = self.absence(by_series(base)[SECOND_SERIES])
        bound, _ = self.combined(observed, absences=[proof, proof])
        self.assertIsNone(by_series(bound)[SECOND_SERIES]["news_presence"])
        self.assertNotEqual(by_series(bound)[SECOND_SERIES]["news_status"], "no_independent_archive_coverage")

    def test_unresolved_in_scope_news_cannot_be_converted_to_zero_by_a_claim(self):
        observed = self.snapshot()
        base, _ = self.combined(observed)
        proof = self.absence(by_series(base)[SECOND_SERIES])
        unknown = article(publication_source="unknown", mapped_series=[tuple(SECOND_SERIES.split("||"))])
        bound, _ = self.combined(observed, news_rows=[unknown], absences=[proof])
        row = by_series(bound)[SECOND_SERIES]
        self.assertEqual(row["news_status"], "ambiguous_coverage_or_unresolved_news")
        self.assertIsNone(row["news_presence"])
        known_late = {**unknown, "reviewed_at": CUTOFF}
        early, _ = self.combined(observed, news_rows=[known_late], absences=[proof])
        self.assertEqual(by_series(early)[SECOND_SERIES]["news_presence"], 0)

    def test_before_authorized_news_history_stays_unknown_without_using_receipts(self):
        observed = self.snapshot(history_start="2026-01-24")
        bound, diagnostic = self.combined(observed, news_rows=[article()])
        self.assertEqual(by_series(bound)[SERIES]["news_status"], "news_window_before_authorized_history")
        self.assertIsNone(by_series(bound)[SERIES]["reviewed_news_count_7d"])
        self.assertEqual(diagnostic["news_review_rejections"], {})


if __name__ == "__main__":
    unittest.main()
