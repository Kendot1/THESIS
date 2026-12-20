"""No-fit tests for the public verified prospective preparation boundary."""

import hashlib
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit

import pandas as pd

from evaluation import verified_price_inputs as inputs

FIRST = "2026-12-19"
SECOND = "2026-12-20"
THIRD = "2026-12-21"
FIRST_CUTOFF = "2026-12-19T22:00:00+08:00"
CUTOFF = "2026-12-20T22:00:00+08:00"
LATER_CUTOFF = "2026-12-22T12:00:00+08:00"
DA = "https://www.da.gov.ph/wp-content/uploads/2026/12/"
BEAN = "Fixture Bean"
ANCHOR = "Fixture Cabbage"


def raw_row(day=FIRST, product=BEAN, unit="unknown", price="39.00", **changes):
    return {
        "product_category": "Produce", "product_name": product, "product_variant": "Loose",
        "origin": "Local", "unit": unit, "report_date": day, "price_index": price,
        "source_pdf": DA + f"Daily-Price-Index-December-{int(day[-2:])}-2026.pdf",
        **changes,
    }


def cell(day=FIRST, product=BEAN, unit="kg", price="39.00", **changes):
    row = raw_row(day, product, unit, price)
    # Fictional PDF contents differ by document path, not by its hostname alias.
    document = urlsplit(changes.get("source_pdf", row["source_pdf"])).path
    digest = hashlib.sha256(f"synthetic PDF contents: {document}".encode()).hexdigest()
    return {
        **row,
        "pdf_report_date": day, "market": "NCR", "statistic": "ncr_prevailing_retail",
        "source_unit": unit, "pdf_sha256": digest, "pdf_page": "1",
        "pdf_cell": f"row for {product}: prevailing", "mapping_ref": "synthetic-map-record",
        "captured_at": day + "T18:00:00+08:00", "reviewed_at": day + "T19:00:00+08:00",
        **changes,
    }


def preprocessor_from_checked_source(path=None):
    """Use the exact implementation without initialising config or any provider."""
    path = path or Path(__file__).resolve().parents[1] / "data/preprocessor.py"
    config = types.ModuleType("config")
    config.__path__ = []
    settings = types.ModuleType("config.settings")
    settings.get_settings = lambda: types.SimpleNamespace(max_fill_days=7)
    module = types.ModuleType("isolated_price_preprocessor")
    module.__file__ = str(path)
    with patch.dict(sys.modules, {"config": config, "config.settings": settings}):
        exec(compile(path.read_bytes(), str(path), "exec"), module.__dict__)
    return module.DataPreprocessor()


class VerifiedPriceInputTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.processor = preprocessor_from_checked_source()

    def prepare(self, rows, receipts, cutoff=CUTOFF):
        return self.processor.prepare_verified_prospective(
            pd.DataFrame.from_records(rows), pd.DataFrame.from_records(receipts), cutoff)

    def with_anchor(self, row, proofs, cutoff=CUTOFF):
        return self.prepare(
            [raw_row(product=ANCHOR, unit="kg"), row],
            [cell(product=ANCHOR), *proofs], cutoff)

    def test_earlier_valid_observation_gets_only_own_reviewed_unit(self):
        result, audit = self.prepare([raw_row()], [cell()], FIRST_CUTOFF)
        self.assertEqual(result.unit.tolist(), ["kg"])
        self.assertEqual(result.observed_price.tolist(), [39.0])
        self.assertEqual(result.is_observed.tolist(), [True])
        self.assertEqual(result.unit_mapping_ref.tolist(), ["synthetic-map-record"])
        self.assertEqual(result.reviewed_pdf_page.tolist(), ["1"])
        self.assertEqual(result.reviewed_pdf_cell.tolist(), [f"row for {BEAN}: prevailing"])
        self.assertEqual(result.unit_evidence_captured_at_utc.tolist(), ["2026-12-19T10:00:00+00:00"])
        self.assertEqual(audit["unit_identity_policy"], "verified_same_pdf_cell_v1")
        self.assertEqual(audit["physical_unit_registry_policy"], "ncr_dpi_verified_physical_units_v1")
        self.assertIs(audit["training_authorized"], False)
        self.assertIs(audit["publication_authorized"], False)
        self.assertIs(audit["source_authenticated_by_this_step"], False)

    def test_earlier_other_date_unit_is_not_a_review_for_this_row(self):
        panel, audit = self.prepare(
            [raw_row(unit="kg"), raw_row(SECOND, unit="unknown", price="45")],
            [cell()])
        self.assertEqual(panel.observed_price.tolist(), [39.0])
        self.assertEqual(audit["raw_rejections"], {"same_row_review_missing_at_cutoff": 1})

    def test_later_verified_unit_keeps_earlier_unit_even_after_both_are_available(self):
        rows = [raw_row(), raw_row(THIRD, unit="piece", price="51")]
        receipts = [cell(), cell(THIRD, unit="piece", price="51")]
        causal, early = self.prepare(rows, receipts)
        later, _ = self.prepare(rows, receipts, LATER_CUTOFF)
        self.assertEqual(causal.unit.tolist(), ["kg"])
        self.assertEqual(later.sort_values("report_date").unit.tolist(), ["kg", "piece"])
        self.assertEqual(early["raw_rejections"], {"future_report_date": 1})
        self.assertEqual(early["observed_prefix_check"]["status"], "prefix_stable_only")
        self.assertEqual(early["observed_prefix_check"]["historical_keys_added"], 0)

    def test_future_only_review_cannot_relabel_an_unreviewed_earlier_price(self):
        original = raw_row()
        later = raw_row(THIRD, unit="piece")
        panel, audit = self.prepare(
            [raw_row(product=ANCHOR), original, later],
            [cell(product=ANCHOR), cell(THIRD, unit="piece")])
        self.assertEqual(panel.product_name.tolist(), [ANCHOR])
        self.assertEqual(audit["raw_rejections"], {
            "future_report_date": 1, "same_row_review_missing_at_cutoff": 1,
        })

    def test_rejected_future_invalid_and_copied_rows_never_rekey(self):
        copied_source = raw_row()["source_pdf"]
        rows = [
            raw_row(), raw_row(SECOND, unit="piece", source_pdf=copied_source),
            raw_row(SECOND, unit="liter", price="-3"),
            raw_row(THIRD, unit="piece", price="400"),
        ]
        proofs = [
            cell(), cell(SECOND, unit="piece", source_pdf=copied_source),
            cell(SECOND, unit="liter", price="-3"), cell(THIRD, unit="piece", price="400"),
        ]
        panel, audit = self.prepare(rows, proofs)
        self.assertEqual(panel.unit.tolist(), ["kg"])
        self.assertEqual(panel.observed_price.tolist(), [39.0])
        self.assertEqual(audit["raw_rejections"], {
            "future_report_date": 1, "unusable_raw_observation": 1,
            "unverified_or_copied_raw_source": 1,
        })
        self.assertEqual(audit["observed_prefix_check"]["prefix_observed_rows"], 1)

    def test_explicit_correct_unit_matches_alias_but_cannot_be_overwritten(self):
        panel, _ = self.prepare([raw_row(unit="per kg")], [cell(source_unit="kilogram")])
        self.assertEqual(panel.unit.tolist(), ["kg"])
        panel, audit = self.with_anchor(raw_row(unit="piece"), [cell()])
        self.assertEqual(panel.product_name.tolist(), [ANCHOR])
        self.assertEqual(audit["raw_rejections"], {"reviewed_price_or_explicit_unit_mismatch": 1})

    def test_ambiguous_or_unphysical_unit_is_withheld(self):
        for conflicting in [[cell(), cell(unit="piece")], [cell(), cell()],
                            [cell(source_unit="P/unit")], [cell(unit="unknown")]]:
            with self.subTest(units=[e["unit"] for e in conflicting]):
                panel, audit = self.with_anchor(raw_row(), conflicting)
                self.assertEqual(panel.product_name.tolist(), [ANCHOR])
                expected = "ambiguous_same_row_review" if len(conflicting) > 1 else "same_row_review_missing_at_cutoff"
                self.assertEqual(audit["raw_rejections"], {expected: 1})

    def test_later_conflicting_review_is_excluded_before_ambiguity(self):
        delayed = cell(unit="piece", reviewed_at="2026-12-21T08:00:00+08:00")
        result, audit = self.prepare([raw_row()], [cell(), delayed])
        self.assertEqual(result.unit.tolist(), ["kg"])
        self.assertEqual(audit["review_rejections"], {"review_not_available_by_cutoff": 1})

    def test_at_cutoff_and_naive_reviews_are_not_evidence(self):
        for changes, reason in [
            ({"reviewed_at": "2026-12-20T14:00:00Z"}, "review_not_available_by_cutoff"),
            ({"reviewed_at": "2026-12-20T22:05:00+08:00"}, "review_not_available_by_cutoff"),
            ({"captured_at": "2026-12-19T18:00:00"}, "invalid_review_dates"),
            ({"reviewed_at": "2026-12-19T12:00:00-00:00"}, "invalid_review_dates"),
            ({"captured_at": "2026-12-18T12:00:00+08:00"}, "unverified_review_metadata"),
            ({"reviewed_at": "2026-12-19T15:00:00+08:00"}, "unverified_review_metadata"),
        ]:
            with self.subTest(changes=changes):
                panel, audit = self.with_anchor(raw_row(), [cell(**changes)])
                self.assertEqual(panel.product_name.tolist(), [ANCHOR])
                self.assertEqual(audit["review_rejections"], {reason: 1})

    def test_wrong_origin_source_header_price_and_statistic_do_not_match(self):
        revised = DA + "Daily-Price-Index-December-19-2026-r2.pdf"
        cases = [
            (cell(origin="Imported"), {}, "same_row_review_missing_at_cutoff"),
            (cell(product_variant="Other"), {}, "same_row_review_missing_at_cutoff"),
            (cell(source_pdf=revised), {}, "same_row_source_mismatch"),
            (cell(pdf_report_date=SECOND), {"unverified_review_metadata": 1}, "same_row_review_missing_at_cutoff"),
            (cell(price="39.01"), {}, "reviewed_price_or_explicit_unit_mismatch"),
            (cell(statistic="range_average"), {"unverified_review_metadata": 1}, "same_row_review_missing_at_cutoff"),
            (cell(market=pd.NA), {"unverified_review_metadata": 1}, "same_row_review_missing_at_cutoff"),
            (cell(pdf_sha256="bad-digest"), {"unverified_review_metadata": 1}, "same_row_review_missing_at_cutoff"),
        ]
        for proof, excluded, reason in cases:
            with self.subTest(reason=reason, excluded=excluded):
                panel, audit = self.with_anchor(raw_row(), [proof])
                self.assertEqual(panel.product_name.tolist(), [ANCHOR])
                self.assertEqual(audit["review_rejections"], excluded)
                self.assertEqual(audit["raw_rejections"], {reason: 1})

    def test_registered_dpi_denominators_keep_their_basis_price_and_origin(self):
        examples = [
            ("P / kg", "kilograms", "per kg", "kg"),
            ("PCS", "piece", "P/piece", "piece"),
            ("1 L", "litre", "P / liter", "liter"),
            ("350 ml / bottle", "350ml", "350 mL", "350ml"),
            ("500ml/bottle", "500ml", "500 ml", "500ml"),
            ("1,000 ml/bottle", "1000ml", "1000 mL", "1000ml"),
        ]
        for raw_unit, reviewed, source_unit, expected in examples:
            with self.subTest(unit=expected):
                panel, _ = self.prepare(
                    [raw_row(unit=raw_unit, price="39.50", origin="Imported")],
                    [cell(unit=reviewed, price="39.50", source_unit=source_unit, origin="Imported")],
                )
                self.assertEqual(panel.unit.tolist(), [expected])
                self.assertEqual(panel.observed_price.tolist(), [39.50])
                self.assertEqual(panel.origin.tolist(), ["Imported"])

    def test_generic_raw_heading_can_only_be_resolved_by_the_exact_physical_receipt(self):
        for placeholder in ("P / unit", "(P / UNIT)", "Unit (P/UNIT)",
                            "Retail Price per Unit (P / unit)"):
            with self.subTest(placeholder=placeholder):
                panel, _ = self.prepare([raw_row(unit=placeholder)], [cell()])
                self.assertEqual(panel.unit.tolist(), ["kg"])
                panel, audit = self.with_anchor(raw_row(unit=placeholder), [])
                self.assertEqual(panel.product_name.tolist(), [ANCHOR])
                self.assertEqual(audit["raw_rejections"], {"same_row_review_missing_at_cutoff": 1})

    def test_agreeing_unregistered_receipt_denominators_are_not_physical_proof(self):
        for label in ("P / unit", "price per unit", "ml", "bottle", "bag", "750ml", "1.5L", "g", "kg/piece"):
            with self.subTest(label=label):
                panel, audit = self.with_anchor(raw_row(unit=label), [cell(unit=label)])
                self.assertEqual(panel.product_name.tolist(), [ANCHOR])
                self.assertEqual(audit["review_rejections"], {
                    "invalid_reviewed_observation_or_unit": 1,
                })

    def test_unregistered_explicit_or_different_package_basis_cannot_be_overwritten(self):
        for raw_unit, reviewed in (("bottle", "350ml"), ("750ml", "500ml"),
                                   ("1000ml", "liter")):
            with self.subTest(raw_unit=raw_unit, reviewed=reviewed):
                panel, audit = self.with_anchor(raw_row(unit=raw_unit), [cell(unit=reviewed)])
                self.assertEqual(panel.product_name.tolist(), [ANCHOR])
                self.assertEqual(audit["raw_rejections"], {
                    "reviewed_price_or_explicit_unit_mismatch": 1,
                })

    def test_distinct_reviewed_units_on_same_day_remain_ambiguous(self):
        rows = [raw_row(product=ANCHOR), raw_row(unit="kg"), raw_row(unit="piece", price="19")]
        receipts = [cell(product=ANCHOR), cell(pdf_cell="kg cell"),
                    cell(unit="piece", price="19", pdf_cell="piece cell")]
        panel, audit = self.prepare(rows, receipts)
        self.assertEqual(panel.product_name.tolist(), [ANCHOR])
        self.assertEqual(audit["raw_rejections"], {"ambiguous_same_row_review": 2})

    def test_only_opt_in_canonicalizer_requires_a_registered_unit(self):
        df = pd.DataFrame([raw_row(unit="P / unit")])
        self.assertEqual(self.processor.validate(df).unit.tolist(), ["p / unit"])
        with self.assertRaisesRegex(ValueError, "registered canonical physical units"):
            self.processor.validate(df, _verified_units_only=True)

    def test_legacy_normalize_hook_is_accepted_but_cannot_admit_a_denominator(self):
        raw = pd.DataFrame([raw_row(product=ANCHOR), raw_row(unit="carton")])
        review = pd.DataFrame([cell(product=ANCHOR), cell(unit="carton")])
        def legacy_hook(value):
            raise AssertionError("the legacy unit normalizer must not be called")

        panel, audit = inputs.prepare_verified_price_panel(
            raw, review, CUTOFF, normalize_unit=legacy_hook,
            source_date=lambda _: pd.Timestamp(FIRST),
            canonicalize=lambda rows: self.processor.validate(rows, _verified_units_only=True),
        )
        self.assertEqual(panel.product_name.tolist(), [ANCHOR])
        self.assertEqual(audit["review_rejections"], {"invalid_reviewed_observation_or_unit": 1})

    def test_same_day_proof_conflicting_document_version_blocks(self):
        revised = DA + "Daily-Price-Index-December-19-2026-r2.pdf"
        _, audit = self.with_anchor(raw_row(), [cell(), cell(source_pdf=revised)])
        self.assertEqual(audit["raw_rejections"], {"ambiguous_same_row_review": 1})

    def test_same_pdf_cell_cannot_prove_two_identities(self):
        third_product = "Fixture Tomato"
        collision = "table 2: R9, prevailing"
        panel, audit = self.prepare(
            [raw_row(product=ANCHOR), raw_row(), raw_row(product=third_product)],
            [cell(product=ANCHOR), cell(pdf_cell=collision), cell(product=third_product, pdf_cell=collision)],
        )
        self.assertEqual(panel.product_name.tolist(), [ANCHOR])
        self.assertEqual(audit["review_rejections"], {"reviewed_pdf_cell_reused": 2})

    def test_same_physical_pdf_cell_under_url_aliases_cannot_prove_two_series(self):
        other_product = "Fixture Tomato"
        url = raw_row()["source_pdf"]
        alias = url.replace("www.da.gov.ph", "da.gov.ph")
        shared_cell = "table 2: R9, prevailing"
        panel, audit = self.prepare(
            [raw_row(product=ANCHOR), raw_row(), raw_row(product=other_product, source_pdf=alias)],
            [cell(product=ANCHOR), cell(pdf_cell=shared_cell),
             cell(product=other_product, source_pdf=alias, pdf_cell=shared_cell)],
        )
        self.assertEqual(panel.product_name.tolist(), [ANCHOR])
        self.assertEqual(audit["review_rejections"], {"reviewed_pdf_cell_reused": 2})

    def test_distinct_physical_cells_under_allowed_aliases_are_retained(self):
        other_product = "Fixture Tomato"
        url = raw_row()["source_pdf"]
        alias = url.replace("www.da.gov.ph", "da.gov.ph")
        shared_cell = "table 2: R9, prevailing"
        for difference in ({"pdf_cell": "table 2: R10, prevailing"}, {"pdf_page": "2"},
                           {"pdf_sha256": "b" * 64}):
            with self.subTest(difference=difference):
                second = cell(product=other_product, source_pdf=alias, pdf_cell=shared_cell)
                panel, audit = self.prepare(
                    [raw_row(), raw_row(product=other_product, source_pdf=alias)],
                    [cell(pdf_cell=shared_cell), {**second, **difference}],
                )
                self.assertEqual(panel.product_name.tolist(), [BEAN, other_product])
                self.assertEqual(audit["review_rejections"], {})

    def test_aliases_do_not_weaken_exact_source_match_or_disambiguate_two_receipts(self):
        url = raw_row()["source_pdf"]
        alias = url.replace("www.da.gov.ph", "da.gov.ph")
        for proofs, reason in (([cell(source_pdf=alias)], "same_row_source_mismatch"),
                               ([cell(), cell(source_pdf=alias)], "ambiguous_same_row_review")):
            with self.subTest(reason=reason):
                panel, audit = self.with_anchor(raw_row(), proofs)
                self.assertEqual(panel.product_name.tolist(), [ANCHOR])
                self.assertEqual(audit["raw_rejections"], {reason: 1})

    def test_late_alias_receipt_does_not_quarantine_a_cell_before_its_review(self):
        other_product = "Fixture Tomato"
        url = raw_row()["source_pdf"]
        alias = url.replace("www.da.gov.ph", "da.gov.ph")
        shared_cell = "table 2: R9, prevailing"
        panel, audit = self.prepare(
            [raw_row(), raw_row(product=other_product, source_pdf=alias)],
            [cell(pdf_cell=shared_cell), cell(product=other_product, source_pdf=alias,
                                             pdf_cell=shared_cell, reviewed_at=CUTOFF)],
        )
        self.assertEqual(panel.product_name.tolist(), [BEAN])
        self.assertEqual(audit["review_rejections"], {"review_not_available_by_cutoff": 1})

    def test_duplicate_raw_observed_rows_are_not_collapsed_into_proof(self):
        panel, audit = self.prepare(
            [raw_row(product=ANCHOR), raw_row(), raw_row()],
            [cell(product=ANCHOR), cell()])
        self.assertEqual(panel.product_name.tolist(), [ANCHOR])
        self.assertEqual(audit["raw_rejections"], {"duplicate_canonical_raw_rows": 2})

    def test_missing_evidence_and_malformed_cutoff_do_not_start_preparation(self):
        with self.assertRaisesRegex(ValueError, "reviewed PDF cell fields"):
            self.prepare([raw_row()], [{"unit": "kg"}])
        with self.assertRaisesRegex(ValueError, "timezone|timestamp"):
            self.prepare([raw_row()], [cell()], "2026-12-20T22:00:00")
        with self.assertRaisesRegex(ValueError, "No eligible reviewed price observations"):
            self.prepare([raw_row()], [cell(reviewed_at="2026-12-20T22:00:00+08:00")])

    def test_earlier_unobserved_gap_stays_unobserved_even_with_matching_receipt(self):
        rows = [raw_row(FIRST, is_observed=True), raw_row(SECOND, is_observed=False, price="900"),
                raw_row(THIRD, is_observed=True, price="70")]
        proofs = [cell(FIRST), cell(SECOND, price="900"), cell(THIRD, price="70")]
        panel, audit = self.prepare(rows, proofs, LATER_CUTOFF)
        self.assertEqual(panel.is_observed.tolist(), [True, False, True])
        self.assertTrue(pd.isna(panel.observed_price.iloc[1]))
        self.assertEqual(panel.price_index.tolist(), [39.0, 39.0, 70.0])
        self.assertEqual(audit["raw_rejections"], {"unusable_raw_observation": 1})
        self.assertTrue(pd.isna(panel.reviewed_pdf_sha256.iloc[1]))

    def test_verified_boundary_enforces_prefix_guard_when_later_rows_are_supplied(self):
        with patch.object(inputs, "require_observed_prefix_stability", wraps=inputs.require_observed_prefix_stability) as check:
            self.prepare([raw_row(), raw_row(THIRD, unit="piece")], [cell()])
        self.assertEqual(check.call_count, 1)
        with patch.object(inputs, "require_observed_prefix_stability", side_effect=ValueError("fixture gate blocked")):
            with self.assertRaisesRegex(ValueError, "fixture gate blocked"):
                self.prepare([raw_row(), raw_row(THIRD, unit="piece")], [cell()])

    def test_versioned_path_leaves_legacy_inference_and_domain_rewrites_intact(self):
        rows = pd.DataFrame([raw_row(is_observed=True), raw_row(THIRD, unit="kg", is_observed=False)])
        legacy = self.processor.validate(rows)
        self.assertEqual(legacy.loc[legacy.is_observed, "unit"].tolist(), ["kg"])
        egg = pd.DataFrame([raw_row(product="Chicken Egg", unit="kg")])
        self.assertEqual(self.processor.validate(egg).unit.tolist(), ["piece"])
        reviewed, _ = self.prepare([raw_row(product="Chicken Egg", unit="kg")], [cell(product="Chicken Egg")])
        self.assertEqual(reviewed.unit.tolist(), ["kg"])

    def test_reviewed_source_suffix_and_explicit_manila_cutoff(self):
        pdf = DA + "December-20-2026-DPI-AFC.pdf"
        result, audit = self.prepare([raw_row(SECOND, source_pdf=pdf)], [cell(SECOND, source_pdf=pdf)])
        self.assertEqual(result.observed_price.tolist(), [39.0])
        self.assertEqual(audit["origin_report_date_manila"], SECOND)
        self.assertEqual(audit["available_strictly_before_utc"], "2026-12-20T14:00:00+00:00")


if __name__ == "__main__":
    unittest.main()
