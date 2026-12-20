"""Offline price-evidence fixtures; no provider data, PDF fetching, or model code."""

from contextlib import redirect_stdout
import csv
from datetime import datetime
from hashlib import sha256
import io
import json
import unittest
from unittest.mock import patch

from scraper import price_readiness as pr

BEAN = ("Produce", "Fixture Bean", "Loose", "Local", "kg")
CABBAGE = ("Produce", "Fixture Cabbage", "Firm", "Imported", "kg")
EARLY = "2026-12-19"
LATE = "2026-12-20"
CUTOFF = "2026-12-21T12:00:00+08:00"
DA = "https://www.da.gov.ph/wp-content/uploads/2026/12/"


def url(day: str) -> str:
    return DA + f"Daily-Price-Index-December-{int(day[-2:])}-2026.pdf"


def stored(day=EARLY, key=BEAN, **changes):
    return {
        **dict(zip(pr.IDENTITY, key)),
        "report_date": day, "price_index": "19.25", "source_pdf": url(day),
        **changes,
    }


def proof(day=EARLY, key=BEAN, **changes):
    return {
        **stored(day, key),
        "pdf_report_date": day, "statistic": pr.EXPECTED_STATISTIC, "market": "NCR",
        "source_unit": key[4], "pdf_sha256": "a" * 64, "pdf_page": "1",
        "pdf_cell": f"Fixture row {key[1]} prevailing column", "mapping_ref": "fixture-crosswalk",
        "captured_at": day + "T19:00:00+08:00", "reviewed_at": day + "T20:00:00+08:00",
        **changes,
    }


def report(rows, proofs, keys=(BEAN,), start=EARLY, end=LATE, cutoff=CUTOFF, age=7):
    return pr.audit(
        rows, proofs, set(keys), pr.calendar_day(start), pr.calendar_day(end),
        pr.instant(cutoff), age,
    )


def csv_bytes(rows, columns):
    buffer = io.StringIO(newline="")
    writer = csv.DictWriter(buffer, fieldnames=columns, lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return buffer.getvalue().encode("utf-8")


class PriceReadinessTests(unittest.TestCase):
    def test_complete_exact_series_equal_price_repeats_are_not_called_copies(self):
        alternative = DA + "December-20-2026-DPI-AFC.pdf"
        rows = [stored(), stored(LATE, source_pdf=alternative)]
        proofs = [proof(), proof(LATE, source_pdf=alternative)]
        outcome = report(rows, proofs)
        self.assertEqual(outcome["status"], "evidence_consistent_for_review")
        self.assertEqual(outcome["latest_fully_evidenced_report_date"], LATE)
        self.assertEqual(outcome["continuous_evidence_through"], LATE)
        self.assertEqual(outcome["consistent_series_dates"], 2)
        self.assertEqual(outcome["affected_series_date_counts"], {})
        self.assertEqual(outcome, report(rows[::-1], proofs[::-1]))
        for field in ("training_authorized", "publication_authorized", "source_authentication_performed"):
            self.assertIs(outcome[field], False)

    def test_older_source_copy_is_detected_despite_latest_stored_date(self):
        outcome = report([stored(), stored(LATE, source_pdf=url(EARLY))], [proof(), proof(LATE)])
        self.assertEqual(outcome["latest_exact_stored_report_date"], LATE)
        self.assertEqual(outcome["latest_fully_evidenced_report_date"], EARLY)
        self.assertEqual(outcome["continuous_evidence_through"], EARLY)
        self.assertEqual(outcome["affected_series_date_counts"]["suspected_copied_from_older_report"], 1)
        self.assertEqual(outcome["affected_series_date_counts"]["source_document_mismatch"], 1)
        self.assertEqual(outcome["status"], "blocked")

    def test_missing_link_or_future_source_is_not_mislabeled_as_copied(self):
        for source, reason in [("", "missing_source_pdf"), (url(LATE), "source_date_mismatch")]:
            with self.subTest(source=source):
                counts = report([stored(source_pdf=source)], [proof()], end=EARLY)["affected_series_date_counts"]
                self.assertIn(reason, counts)
                self.assertNotIn("suspected_copied_from_older_report", counts)

    def test_explicit_imputation_is_never_observed_even_with_valid_source(self):
        for marker in ({"is_observed": "FALSE"}, {"is_imputed": "true"}, {"observation_kind": "forward_filled"}):
            with self.subTest(marker=marker):
                outcome = report([stored(**marker)], [proof()], end=EARLY)
                self.assertEqual(outcome["consistent_series_dates"], 0)
                self.assertIn("explicitly_nonobserved_or_imputed", outcome["affected_series_date_counts"])

    def test_unknown_observation_flag_is_not_interpreted_as_valid(self):
        outcome = report([stored(is_observed="maybe")], [proof()], end=EARLY)
        self.assertIn("unrecognized_observation_flag", outcome["affected_series_date_counts"])

    def test_range_average_wrong_statistic_and_non_ncr_cannot_supply_dpi(self):
        range_url = DA + "Price-Monitoring-December-19-2026.pdf"
        tests = (
            (stored(source_pdf=range_url), proof(source_pdf=range_url), "wrong_source_statistic_family"),
            (stored(statistic="average_retail"), proof(), "stored_statistic_mismatch"),
            (stored(), proof(statistic="range_average"), "evidence_statistic_or_market_mismatch"),
            (stored(), proof(market="outside NCR"), "evidence_statistic_or_market_mismatch"),
        )
        for raw, evidence, reason in tests:
            with self.subTest(reason=reason):
                self.assertIn(reason, report([raw], [evidence], end=EARLY)["affected_series_date_counts"])

    def test_source_dates_are_from_known_official_pdf_path_not_query_or_text(self):
        samples = [
            "https://www.da.gov.ph.evil.example/wp-content/uploads/2026/12/Daily-Price-Index-December-19-2026.pdf",
            "https://www.da.gov.ph@evil.example/wp-content/uploads/2026/12/Daily-Price-Index-December-19-2026.pdf",
            url(EARLY) + "?token=not-a-valid-provenance-parameter",
            DA + "undated.pdf#" + url(EARLY),
            DA + "Daily-Price-Index-December-52-2026.pdf",
            "http:" + url(EARLY)[6:],
        ]
        for candidate in samples:
            with self.subTest(candidate=candidate):
                result = report([stored(source_pdf=candidate)], [proof()], end=EARLY)
                self.assertIn("unrecognized_da_source", result["affected_series_date_counts"])
                self.assertNotIn(candidate, json.dumps(result))

    def test_diff_revision_and_header_date_fail_even_with_same_price(self):
        revision = DA + "Daily-Price-Index-December-19-2026-rev2.pdf"
        result = report([stored()], [proof(source_pdf=revision, pdf_report_date=LATE)], end=EARLY)
        self.assertEqual(result["affected_series_date_counts"], {
            "pdf_header_date_mismatch": 1, "source_document_mismatch": 1,
        })

    def test_reviewed_value_and_physical_unit_must_match_exactly(self):
        result = report([stored()], [proof(price_index="19.2501", source_unit="P/unit")], end=EARLY)
        self.assertEqual(result["affected_series_date_counts"], {
            "evidence_unit_mismatch": 1, "reviewed_price_mismatch": 1,
        })
        result = report([stored()], [proof(price_index="19.2500")], end=EARLY)
        self.assertEqual(result["status"], "evidence_consistent_for_review")

    def test_missing_cell_hash_mapping_and_invalid_prices_are_distinct(self):
        result = report(
            [stored(price_index="Infinity")],
            [proof(price_index="0", pdf_sha256="missing", pdf_cell="", mapping_ref="")],
            end=EARLY,
        )
        self.assertEqual(result["affected_series_date_counts"], {
            "incomplete_pdf_cell_or_mapping_evidence": 1, "invalid_reviewed_price": 1,
            "invalid_stored_price": 1,
        })

    def test_wrong_or_unknown_origin_never_substitutes_for_exact_known_key(self):
        result = report([stored(origin="Unknown"), stored(origin="Imported")], [proof()], end=EARLY)
        self.assertEqual(result["missing_exact_stored_series_dates"], 1)
        self.assertIn("unknown_origin", result["affected_series_date_counts"])
        self.assertEqual(result["consistent_series_dates"], 0)
        result = report([stored(), stored(origin="Imported")], [proof()], end=EARLY)
        self.assertEqual(result["status"], "evidence_consistent_for_review")
        self.assertNotIn("Imported", json.dumps(result))

    def test_unknown_unit_and_unknown_evidence_origin_are_visible(self):
        result = report([stored(unit="Unknown")], [proof(origin="Unknown")], end=EARLY)
        self.assertIn("unknown_unit", result["affected_series_date_counts"])
        self.assertIn("evidence_unknown_origin", result["affected_series_date_counts"])
        self.assertIn("missing_reviewed_pdf_cell", result["affected_series_date_counts"])

    def test_duplicates_and_legacy_writer_identity_collisions_block(self):
        result = report([stored(), stored(), stored(unit="piece")], [proof(), proof()], end=EARLY)
        self.assertEqual(result["affected_series_date_counts"], {
            "duplicate_exact_stored_rows": 1, "duplicate_reviewed_pdf_cells": 1,
            "legacy_upsert_key_collision": 1,
        })
        alternate_category = report([stored(), stored(product_category="Other")], [proof()], end=EARLY)
        self.assertIn("legacy_upsert_key_collision", alternate_category["affected_series_date_counts"])

    def test_review_must_be_strictly_before_cutoff_with_a_known_offset(self):
        for review, reason in [
            ("2026-12-21T04:00:00Z", "evidence_not_ready_before_cutoff"),
            ("2026-12-21T12:01:00+08:00", "evidence_not_ready_before_cutoff"),
            ("2026-12-20T12:01:00", "invalid_capture_or_review_time"),
            ("2026-12-20T12:01:00-00:00", "invalid_capture_or_review_time"),
            ("2026-12-19T10:59:59Z", "inconsistent_capture_review_order"),
        ]:
            with self.subTest(review=review):
                result = report([stored()], [proof(reviewed_at=review)], end=EARLY)
                self.assertIn(reason, result["affected_series_date_counts"])
        result = report(
            [stored()], [proof(captured_at="2026-12-18T23:00:00+08:00")], end=EARLY,
        )
        self.assertIn("inconsistent_capture_review_order", result["affected_series_date_counts"])

    def test_newest_single_series_never_hides_missing_series_day(self):
        result = report(
            [stored(), stored(LATE), stored(key=CABBAGE)],
            [proof(), proof(LATE), proof(key=CABBAGE)], keys=(BEAN, CABBAGE),
        )
        self.assertEqual(result["required_series_dates"], 4)
        self.assertEqual(result["consistent_series_dates"], 3)
        self.assertEqual(result["latest_exact_stored_report_date"], LATE)
        self.assertEqual(result["latest_fully_evidenced_report_date"], EARLY)
        self.assertEqual(result["continuous_evidence_through"], EARLY)
        self.assertEqual(result["status"], "blocked")

    def test_same_url_with_different_pdf_digests_is_mixed_daily_vintage(self):
        result = report(
            [stored(), stored(key=CABBAGE)],
            [proof(), proof(key=CABBAGE, pdf_sha256="b" * 64)],
            keys=(BEAN, CABBAGE), end=EARLY,
        )
        self.assertEqual(result["affected_series_date_counts"], {"mixed_pdf_vintages_on_day": 2})
        self.assertIsNone(result["latest_fully_evidenced_report_date"])

    def test_one_reviewed_pdf_cell_cannot_satisfy_two_exact_series(self):
        loc = "R17: prevailing column"
        result = report(
            [stored(), stored(key=CABBAGE)], [proof(pdf_cell=loc), proof(key=CABBAGE, pdf_cell=loc)],
            keys=(BEAN, CABBAGE), end=EARLY,
        )
        self.assertEqual(result["affected_series_date_counts"], {"reviewed_pdf_cell_reused_for_other_series": 2})

    def test_upload_month_is_not_the_reviewed_report_date(self):
        source = "https://www.da.gov.ph/wp-content/uploads/2027/01/Daily-Price-Index-December-20-2026-rev2.pdf"
        rows = [stored(LATE, source_pdf=source)]
        proofs = [proof(LATE, source_pdf=source, captured_at="2027-01-02T11:00:00+08:00", reviewed_at="2027-01-02T12:00:00+08:00")]
        result = report(rows, proofs, start=LATE, cutoff="2027-01-03T12:00:00+08:00", age=20)
        self.assertEqual(result["status"], "evidence_consistent_for_review")
        earlier = report(rows, proofs, start=LATE, cutoff=CUTOFF, age=20)
        self.assertIn("evidence_not_ready_before_cutoff", earlier["affected_series_date_counts"])

    def test_gap_before_latest_complete_day_stays_a_blocker(self):
        result = report([stored(LATE)], [proof(LATE)])
        self.assertEqual(result["missing_exact_stored_series_dates"], 1)
        self.assertEqual(result["latest_fully_evidenced_report_date"], LATE)
        self.assertIsNone(result["continuous_evidence_through"])
        self.assertEqual(result["status"], "blocked")

    def test_stale_evidence_uses_manila_calendar_and_explicit_age_limit(self):
        result = report(
            [stored(LATE)], [proof(LATE)], start=LATE, cutoff="2026-12-27T17:00:00Z", age=7,
        )
        self.assertEqual(result["scope"]["cutoff_manila_day"], "2026-12-28")
        self.assertEqual(result["latest_fully_evidenced_age_days"], 8)
        self.assertEqual(result["blocking_reasons"], ["stale_fully_evidenced_coverage"])

    def test_unparseable_scoped_date_blocks_without_fabricating_a_day(self):
        broken = stored(report_date=EARLY + "T00:00:00")
        result = report([stored(), broken], [proof()], end=EARLY)
        self.assertEqual(result["consistent_series_dates"], 1)
        self.assertEqual(result["invalid_scoped_stored_dates"], 1)
        self.assertEqual(result["blocking_reasons"], ["invalid_scoped_stored_report_dates"])

    def test_csv_rejects_ragged_duplicate_and_raw_source_only_columns(self):
        columns = ",".join(pr.TABLE_COLUMNS)
        ordinary = csv_bytes([stored()], pr.TABLE_COLUMNS).decode("utf-8").splitlines()[1]
        bad = (
            f"{columns},report_date\n{ordinary},2026-12-19\n",
            f"{columns}\n{ordinary},extra-field\n",
            f"{columns}\nshort,row\n",
            "report_date,product_specification,price_index,source_pdf\n2026-12-19,Fixture,1,dummy\n",
        )
        for sample in bad:
            with self.subTest(sample=sample), patch.object(pr.sys, "stdin", mock_stdin(sample.encode())):
                with self.assertRaises(ValueError):
                    pr._read_csv("-", pr.TABLE_COLUMNS)

    def test_csv_reader_rejects_remote_paths_before_stat_and_limits_input(self):
        for path in ("https://example.invalid/export.csv", "//server/share/export.csv", r"\\server\share\export.csv"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                pr._read_csv(path, pr.TABLE_COLUMNS)
        with patch.object(pr, "MAX_BYTES", 3), patch.object(pr.sys, "stdin", mock_stdin(b"too long")):
            with self.assertRaises(ValueError):
                pr._read_csv("-", pr.TABLE_COLUMNS)

    def test_cli_no_evidence_retains_blocked_exit_and_private_data_not_echoed(self):
        payload = csv_bytes([stored()], pr.TABLE_COLUMNS)
        output = io.StringIO()
        with patch.object(pr.sys, "stdin", mock_stdin(payload)), redirect_stdout(output):
            code = pr.main(self.args())
        result = json.loads(output.getvalue())
        self.assertEqual(code, 1)
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["input_sha256"], {"stored_csv": sha256(payload).hexdigest(), "reviewed_csv": None})
        self.assertIn("evidence_csv_not_supplied", result["blocking_reasons"])
        self.assertNotIn(url(EARLY), output.getvalue())

    def test_cli_positive_exact_fixture_is_review_only_and_uses_real_csv_reader(self):
        payloads = {
            "stored-fixture.csv": csv_bytes([stored()], pr.TABLE_COLUMNS),
            "reviewed-fixture.csv": csv_bytes([proof()], pr.EVIDENCE_COLUMNS),
        }
        output = io.StringIO()
        with patch.object(pr, "Path", side_effect=lambda p: FileFixture(payloads[p])), redirect_stdout(output):
            code = pr.main(self.args(rows="stored-fixture.csv") + ["--evidence", "reviewed-fixture.csv"])
        self.assertEqual(code, 0)
        result = json.loads(output.getvalue())
        self.assertEqual(result["status"], "evidence_consistent_for_review")
        self.assertEqual(result["input_sha256"]["reviewed_csv"], sha256(payloads["reviewed-fixture.csv"]).hexdigest())
        self.assertIs(result["training_authorized"], False)
        self.assertNotIn("fixture-crosswalk", output.getvalue())

    def test_scope_error_and_malformed_csv_return_separate_exit_two(self):
        output = io.StringIO()
        with patch.object(pr.sys, "stdin", mock_stdin(b"definitely not csv")), redirect_stdout(output):
            self.assertEqual(pr.main(self.args()), 2)
        self.assertEqual(json.loads(output.getvalue())["blocking_reasons"], ["unreadable_or_invalid_stored_csv"])
        args = self.args()
        args[args.index(CUTOFF)] = "2026-12-21T12:00:00"
        output = io.StringIO()
        with patch.object(pr, "_read_csv", side_effect=AssertionError("invalid scope must not open an input")), redirect_stdout(output):
            self.assertEqual(pr.main(args), 2)
        self.assertEqual(json.loads(output.getvalue())["blocking_reasons"], ["invalid_audit_scope"])
        with self.assertRaises(ValueError):
            pr.audit([], [], {BEAN}, pr.calendar_day(EARLY), pr.calendar_day(EARLY), datetime(2026, 12, 21), 7)

    @staticmethod
    def args(rows="-"):
        return ["--rows", rows, "--start", EARLY, "--end", EARLY, "--cutoff", CUTOFF, "--series", "||".join(BEAN)]


class mock_stdin:
    def __init__(self, data):
        self.buffer = io.BytesIO(data)


class FileFixture:
    def __init__(self, data):
        self.data = data

    def stat(self):
        return type("StatFixture", (), {"st_mode": 0o100600, "st_size": len(self.data)})()

    def open(self, mode):
        if mode != "rb":
            raise AssertionError("only reads are permitted")
        return io.BytesIO(self.data)


if __name__ == "__main__":
    unittest.main()
