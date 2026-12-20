"""Fictional, no-fit point-in-time news feature fixtures."""

import unittest

from evaluation import verified_weekly_news as news


ORIGIN = "2026-09-14T12:00:00+08:00"
SERIES = ("Vegetables", "Fixture Squash", "Whole", "Local", "kg")
OTHER = ("Vegetables", "Fixture Squash", "Whole", "Imported", "kg")
URL = "https://news.abs-cbn.com/business/fictional-source"


def receipt(**changes):
    return {
        "canonical_url": URL,
        "source_content_sha256": "a" * 64,
        "review_sha256": "b" * 64,
        "publication_source": "article_published_meta",
        "publication_precision": "timestamp",
        "published_at": "2026-09-13T10:00:00+08:00",
        "published_date": "2026-09-13",
        "captured_at": "2026-09-13T12:00:00+08:00",
        "reviewed_at": "2026-09-13T13:00:00+08:00",
        "availability_verified": True,
        "mapped_series": [SERIES],
        **changes,
    }


def prepare(receipts, *, series=(SERIES,), cutoff=ORIGIN):
    return news.prepare_verified_weekly_news(receipts, series_scope=series, available_through=cutoff)


def by_series(rows):
    return {tuple(row[field] for field in news.SERIES_FIELDS): row["reviewed_news_article_count_7d"]
            for row in rows}


class VerifiedWeeklyNewsTests(unittest.TestCase):
    def test_legacy_ingestion_row_and_empty_archive_are_missing_not_zero(self):
        legacy = {"url": URL, "created_at": "2026-09-13T11:00:00+08:00",
                  "affected_products": ["Fixture Squash"], "sentiment_score": -1}
        for supplied in ([], [legacy]):
            with self.subTest(supplied=supplied):
                rows, audit = prepare(supplied)
                self.assertEqual(by_series(rows), {SERIES: None})
                self.assertEqual(audit["series_with_unknown_news"], 1)
                self.assertIs(audit["coverage_complete"], False)
                self.assertIs(audit["source_authenticated_by_this_step"], False)
                self.assertIs(audit["training_authorized"], False)
                self.assertIs(audit["publication_authorized"], False)

    def test_uses_seven_complete_manila_publication_days_not_ingestion_recency(self):
        valid = receipt(published_at="2026-09-07T00:00:00+08:00",
                        published_date="2026-09-07")
        stale = receipt(canonical_url=URL + "-old", source_content_sha256="c" * 64,
                        review_sha256="d" * 64, published_at="2026-09-06T23:59:59+08:00",
                        published_date="2026-09-06")
        same_day = receipt(canonical_url=URL + "-same-day", source_content_sha256="e" * 64,
                           review_sha256="f" * 64, published_at="2026-09-14T02:00:00+08:00",
                           captured_at="2026-09-14T03:00:00+08:00",
                           reviewed_at="2026-09-14T04:00:00+08:00")
        rows, audit = prepare([same_day, stale, valid])
        self.assertEqual(by_series(rows), {SERIES: 1})
        self.assertEqual(audit["publication_window_start_manila"], "2026-09-07")
        self.assertEqual(audit["publication_window_end_manila"], "2026-09-13")
        self.assertEqual(audit["rejected_reviews"], {"outside_previous_seven_manila_days": 2})

    def test_precise_timestamp_uses_manila_day_even_when_metadata_date_is_earlier(self):
        row = receipt(published_at="2026-09-13T16:30:00Z", published_date="2026-09-13",
                      captured_at="2026-09-14T00:45:00+08:00",
                      reviewed_at="2026-09-14T01:00:00+08:00")
        rows, audit = prepare([row])
        self.assertIsNone(rows[0]["reviewed_news_article_count_7d"])
        self.assertEqual(audit["rejected_reviews"], {"outside_previous_seven_manila_days": 1})
        # An exact timestamp is sufficient to derive its Manila day.
        rows, _ = prepare([receipt(published_date=None)])
        self.assertEqual(by_series(rows), {SERIES: 1})

    def test_reviewed_date_only_source_waits_past_next_manila_midnight(self):
        row = receipt(publication_precision="date", published_at=None,
                      publication_source="publisher_visible_published")
        early, audit = prepare([row], cutoff="2026-09-14T00:00:00+08:00")
        self.assertEqual(by_series(early), {SERIES: None})
        self.assertEqual(audit["rejected_reviews"], {"not_available_strictly_before_issue": 1})
        later, _ = prepare([row], cutoff="2026-09-13T16:00:01Z")
        self.assertEqual(by_series(later), {SERIES: 1})

    def test_digest_also_binds_publication_capture_and_review_timing(self):
        row = receipt()
        first, audit = prepare([row])
        for change in ({"published_at": "2026-09-13T10:15:00+08:00"},
                       {"captured_at": "2026-09-13T12:15:00+08:00"},
                       {"reviewed_at": "2026-09-13T13:15:00+08:00"}):
            with self.subTest(change=change):
                changed = row | change
                other, other_audit = prepare([changed])
                self.assertEqual(first, other)
                self.assertNotEqual(audit["admitted_context_sha256"],
                                    other_audit["admitted_context_sha256"])
                withheld, conflict_audit = prepare([row, changed])
                self.assertEqual(by_series(withheld), {SERIES: None})
                self.assertEqual(conflict_audit["rejected_reviews"], {"ambiguous_reviewed_article": 2})

    def test_late_feature_revision_cannot_borrow_raw_ingestion_time_or_rewrite_digest(self):
        good = receipt()
        late = receipt(source_content_sha256="d" * 64, review_sha256="e" * 64,
                       created_at="2026-09-12T01:00:00+08:00", reviewed_at=ORIGIN)
        alone, single_audit = prepare([good])
        combined, audit = prepare([late, good])
        self.assertEqual(combined, alone)
        self.assertEqual(audit["admitted_context_sha256"], single_audit["admitted_context_sha256"])
        self.assertEqual(audit["rejected_reviews"], {"not_available_strictly_before_issue": 1})
        at_origin, _ = prepare([late])
        self.assertEqual(by_series(at_origin), {SERIES: None})

    def test_missing_unverified_url_only_or_conflicted_publication_is_not_imputed(self):
        cases = [
            {"publication_precision": "unknown", "published_at": None, "published_date": None},
            {"publication_precision": "date", "published_at": None, "publication_source": "url_date"},
            {"publication_conflict": True},
            {"published_at": "2026-09-13T10:00:00"},
            {"published_at": "2026-09-13T10:00:00-00:00"},
            {"availability_verified": "true"},
            {"review_sha256": "not-a-digest"},
        ]
        for changes in cases:
            with self.subTest(changes=changes):
                rows, audit = prepare([receipt(**changes)])
                self.assertEqual(by_series(rows), {SERIES: None})
                self.assertEqual(sum(audit["rejected_reviews"].values()), 1)

    def test_capture_and_completed_review_chronology_must_be_consistent(self):
        impossible = [
            receipt(captured_at="2026-09-13T09:59:59+08:00"),
            receipt(reviewed_at="2026-09-13T10:30:00+08:00"),
        ]
        rows, audit = prepare(impossible)
        self.assertEqual(by_series(rows), {SERIES: None})
        self.assertEqual(audit["rejected_reviews"], {"invalid_capture_or_review_chronology": 2})

    def test_canonical_exact_scope_does_not_spread_news_by_product_name(self):
        scope = (
            ("Vegetables", "Fixture Squash", "Whole", "Local", "piece"),
            OTHER,
            ("Fruits", "Fixture Squash", "Whole", "Local", "kg"),
            ("Vegetables", "Fixture Squash", "Sliced", "Local", "kg"),
            SERIES,
        )
        rows, _ = prepare([receipt(affected_products=["Fixture Squash"])], series=scope)
        self.assertEqual(by_series(rows), {key: 1 if key == SERIES else None for key in scope})

    def test_deduplicates_body_across_allowed_url_aliases_and_order_is_stable(self):
        first = receipt()
        alias = receipt(canonical_url=URL.replace("news.", "www."), review_sha256="c" * 64)
        left, left_audit = prepare([first, alias])
        right, right_audit = prepare([alias, first])
        self.assertEqual(left, right)
        self.assertEqual(left_audit, right_audit)
        self.assertEqual(by_series(left), {SERIES: 1})
        self.assertEqual(left_audit["rejected_reviews"], {"duplicate_reviewed_body": 1})

    def test_competing_known_revisions_or_scope_conflicts_are_not_guessed(self):
        original = receipt()
        for later in (receipt(source_content_sha256="c" * 64, review_sha256="d" * 64),
                      receipt(canonical_url=URL + "-alias", review_sha256="e" * 64,
                              mapped_series=[OTHER])):
            with self.subTest(later=later):
                rows, audit = prepare([original, later], series=(SERIES, OTHER))
                self.assertEqual(by_series(rows), {SERIES: None, OTHER: None})
                self.assertEqual(audit["rejected_reviews"], {"ambiguous_reviewed_article": 2})

    def test_noncanonical_source_url_or_naive_issue_cannot_enter_feature_set(self):
        for url in ("http://news.abs-cbn.com/business/fixture", "https://abs-cbn.com.fake/fixture",
                    "https://news.abs-cbn.com/business/fixture?tracking=1"):
            rows, audit = prepare([receipt(canonical_url=url)])
            self.assertEqual(by_series(rows), {SERIES: None})
            self.assertEqual(audit["rejected_reviews"], {"invalid_reviewed_article_url": 1})
        with self.assertRaisesRegex(ValueError, "known UTC offset"):
            prepare([], cutoff="2026-09-14T12:00:00")
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            prepare([], series=(SERIES, SERIES))


if __name__ == "__main__":
    unittest.main()
