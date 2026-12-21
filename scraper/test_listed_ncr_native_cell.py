"""Invented PDFs and numbers only: exercise the public listing-to-one-cell review API."""
from contextlib import ExitStack
import copy
from datetime import date
from hashlib import sha256
import json
from unittest import TestCase, main
from unittest.mock import patch

import pdfplumber

from scraper.listed_ncr_native_cell import inspect_listed_ncr_cell
from scraper.quarantined_ncr_dpi import inspect_listed_ncr_dpi_header
from scraper.reviewed_ncr_native_cell import ObservationHold, inspect_reviewed_ncr_cell
from scraper.test_reviewed_ncr_native_cell import CLAUSE, page, pdf


DAY = date(2024, 2, 8)
URL = "https://www.da.gov.ph/wp-content/uploads/2024/02/Daily-Price-Index-February-8-2024.pdf"
INDEX = "https://www.da.gov.ph/price-monitoring/"
HTML = ("<h2>Daily Price Index</h2><h3>2024 Daily Price Index</h3>"
        f'<a href="{URL}">February 8, 2024</a>').encode()
TITLE = ("Department of Agriculture", "DAILY PRICE INDEX", "National Capital Region (NCR)",
         "(Thursday, February 8, 2024)", "Prevailing Retail Price of Agri-fishery Commodities in Selected Wet Markets")
RICE, PORK = "local_well_milled_rice", "local_fresh_chilled_pork_belly"
MAPPINGS = {
    RICE: ("LOCAL COMMERCIAL RICE", "Well Milled", "1-19% bran streak", 4, 5),
    PORK: ("PORK", "Belly (Liempo), Local", "Fresh or Chilled", 6, 8),
}
DEFAULT_ROWS = ["IMPORTED COMMERCIAL RICE", ("Well Milled", "1-19% bran streak", "80.01"),
                "LOCAL COMMERCIAL RICE", ("Well Milled", "1-19% bran streak", "29.13"),
                "PORK", ("Belly (Liempo), Imported", "Frozen", "899.02"),
                ("Belly (Liempo), Local", "Fresh or Chilled", "307.42")]
NOTES = ("c) Price per Unit", CLAUSE, "Cooking oil: Peso per Liter", "Eggs: Peso per Piece",
         "Salt and sugar: Peso per Kilogram", "d) Covered market", "1. Invented market")


def hash_(body):
    return sha256(body).hexdigest()


def document(*, rows=None, footer=NOTES, add_page=False, title=TITLE, wrong_roles=False):
    frames = [page([("Synthetic heading", "", "")], title=title),
              page(DEFAULT_ROWS if rows is None else rows, **({"columns": ("COMMODITY", "SPECIFICATION",
                                                     "AVERAGE RETAIL PRICE")} if wrong_roles else {})),
              page([("Synthetic notes", "", "")], footer=footer)]
    if add_page:
        frames.append(page([("Extra fixture", "", "")]))
    # Reuse only the existing synthetic PDF writer, not its source or receipt.
    with patch("scraper.test_reviewed_ncr_native_cell.page", side_effect=frames):
        return pdf(extra_page=add_page)


def packet(raw, chosen=RICE, *, html=HTML, section_row=None, row_ordinal=None):
    cap = {"url": URL, "printed_date": DAY.isoformat(), "sha256": hash_(raw)}
    index = {"url": INDEX, "sha256": hash_(html), "bytes": len(html), "listed_pdf_url": URL, "download_url": URL}
    section, commodity, spec, group_number, position = MAPPINGS[chosen]
    row = {"source": cap, "page": 2, "table": 1, "section_row": group_number if section_row is None else section_row,
           "row": position if row_ordinal is None else row_ordinal,
           "section": section, "commodity": commodity, "specification": spec}
    header = inspect_listed_ncr_dpi_header(raw, requested=DAY, listing_url=INDEX, listing_content=html,
        expected_listing_sha256=hash_(html), listed_pdf_url=URL, download_url=URL, expected_sha256=hash_(raw))
    return {"schema": "foodcast-listed-ncr-native-cell-review/v1", "source": cap, "listing": index,
            "header": header, "row": row, "identity": {"source_native_id": chosen, "region": "NCR",
            "statistic": "ncr_prevailing_retail", "category": section.casefold(), "product": commodity,
            "variant": spec, "origin": "Local", "unit": "PHP/kg"},
            "unit": {"source": cap, "applies_to": copy.deepcopy(row), "basis": "reviewed_final_note_applies_to_this_row",
                     "note_page": 3, "note_text": CLAUSE, "unit": "PHP/kg", "exceptions_reviewed": True}}


def args(raw, p, chosen=RICE, *, html=HTML, **overrides):
    review = p if type(p) is bytes else json.dumps(p).encode()
    return {"content": raw, "report_date": DAY, "requested_identity": chosen, "listing_url": INDEX,
            "listing_content": html, "expected_listing_sha256": hash_(html), "listed_pdf_url": URL,
            "download_url": URL, "expected_source_sha256": hash_(raw), "review_bytes": review,
            "expected_review_sha256": hash_(review), **overrides}


class ListedNativeCellTests(TestCase):
    def test_one_synthetic_cell_only_from_either_native_identity(self):
        import scraper.reviewed_ncr_native_cell as shared
        for chosen, expected in ((RICE, "29.13"), (PORK, "307.42")):
            raw = document()
            p = packet(raw, chosen)
            with self.subTest(chosen=chosen), ExitStack() as st:
                st.enter_context(patch("http.client.HTTPSConnection.connect", side_effect=AssertionError("no network")))
                st.enter_context(patch("pdfplumber.table.Table.extract", side_effect=AssertionError("no full tables")))
                st.enter_context(patch("pdfplumber.page.Page.extract_text", side_effect=AssertionError("no full page")))
                opened = st.enter_context(patch("pdfplumber.open", wraps=pdfplumber.open))
                words = st.enter_context(patch.object(shared, "_cell_words", wraps=shared._cell_words))
                out = inspect_listed_ncr_cell(**args(raw, p, chosen))
                self.assertEqual([c.kwargs["pages"] for c in opened.call_args_list], [[1], [2, 3, 4]])
                self.assertEqual(1, sum(call.kwargs.get("cap") == 32 for call in words.call_args_list))
                self.assertEqual((expected, "PHP/kg", p["identity"], p["listing"], p["source"]),
                                 (out["reported_price"], out["unit"], out["source_native_identity"],
                                  out["listing"], out["source"]))
                self.assertEqual("listed_native_observation_review_only", out["status"])
                self.assertIsNone(out["published_at"])
                self.assertIsNone(out["eligible_at_forecast_origin"])
                self.assertFalse(out["approved_for_ingestion"])
                self.assertFalse(out["approved_for_training"])

    def test_independent_capture_and_review_pins_before_any_pdf(self):
        raw = document()
        p = packet(raw)
        for change in ({"expected_source_sha256": "0"*64}, {"expected_listing_sha256": "0"*64},
                       {"expected_review_sha256": "0"*64}, {"listing_content": HTML+b" "},
                       {"content": raw+b" "}, {"review_bytes": b"{}"}, {"report_date": DAY.isoformat()},
                       {"requested_identity": "local_white_corn"}, {"requested_identity": PORK},
                       {"download_url": URL+"#page=2"}, {"listing_url": INDEX+"?project=unknown"}):
            with self.subTest(change=list(change)), patch("pdfplumber.open", side_effect=AssertionError("late rejection")), \
                    self.assertRaises(ObservationHold):
                inspect_listed_ncr_cell(**args(raw, p, **change))

    def test_changed_pinned_header_and_identity_before_any_pdf(self):
        raw = document()
        good = packet(raw)
        for group, key, value in (
            ("source", "sha256", "a"*64), ("listing", "sha256", "a"*64), ("listing", "bytes", True),
            ("header", "status", "quarantined_header_verified_only"), ("header", "listing_bytes", True),
            ("header", "source_sha256", "0"*64), ("header", "approved_for_ingestion", True),
            ("header", "physical_unit", "kg"), ("identity", "origin", "Imported"),
            ("identity", "category", "imported commercial rice"), ("identity", "region", "Unknown"),
            ("identity", "unit", "PHP/piece"), ("identity", "variant", "Well polished"),
            ("identity", "statistic", "market_minimum"), ("identity", "product", "Rice"),
            ("unit", "exceptions_reviewed", False), ("unit", "unit", "PHP/liter"),
            ("unit", "note_text", "Each commodity: Peso per Kilogram"), ("row", "source", {}),
        ):
            p = copy.deepcopy(good)
            p[group][key] = value
            with self.subTest(group=group, key=key), patch("pdfplumber.open", side_effect=AssertionError("late rejection")), \
                    self.assertRaises(ObservationHold):
                inspect_listed_ncr_cell(**args(raw, p))

    def test_changed_native_geometry_in_unmodified_review_is_not_enough(self):
        raw = document()
        p = packet(raw)
        p["header"]["header_cell_boxes"][0][0] += 3
        with patch("scraper.listed_ncr_native_cell._read_native_amount", side_effect=AssertionError("row decoded")), \
                self.assertRaisesRegex(ObservationHold, "^listed_header_receipt$"):
            inspect_listed_ncr_cell(**args(raw, p))

    def test_native_product_must_match_its_section_condition_and_exact_location(self):
        for chosen, idx, alt in ((RICE, 2, "IMPORTED COMMERCIAL RICE"),
                                 (RICE, 3, ("Well Milled", "19% bran streak", "29.13")),
                                 (RICE, 3, ("Special", "1-19% bran streak", "29.13")),
                                 (PORK, 4, "BEEF"), (PORK, 6, ("Belly (Liempo), Imported", "Fresh or Chilled", "91.00")),
                                 (PORK, 6, ("Belly (Liempo), Local", "Frozen", "34.18"))):
            rows = list(DEFAULT_ROWS)
            rows[idx] = alt
            raw = document(rows=rows)
            with self.subTest(chosen=chosen, alt=alt), self.assertRaises(ObservationHold):
                inspect_listed_ncr_cell(**args(raw, packet(raw, chosen), chosen))
        for rows in (DEFAULT_ROWS + ["local commercial rice", ("Different", "Spec", "19.13")],
                     DEFAULT_ROWS[:4] + [DEFAULT_ROWS[3]] + DEFAULT_ROWS[4:],
                     DEFAULT_ROWS[:3] + ["NEW SECTION"] + DEFAULT_ROWS[3:]):
            raw = document(rows=rows)
            with self.subTest(rows=rows), self.assertRaises(ObservationHold):
                inspect_listed_ncr_cell(**args(raw, packet(raw)))
        # A genuinely shifted row is usable only when the review names its new ordinal.
        rows = DEFAULT_ROWS[:3] + [("Harmless other product", "Fixture", "11.01")] + DEFAULT_ROWS[3:]
        raw = document(rows=rows)
        with self.assertRaises(ObservationHold):
            inspect_listed_ncr_cell(**args(raw, packet(raw)))
        self.assertEqual("29.13", inspect_listed_ncr_cell(**args(raw, packet(raw, row_ordinal=6)))["reported_price"])

    def test_split_native_section_cannot_extend_local_or_pork_origin(self):
        for chosen, at, section_row, target, controls in (
            (RICE, 3, 4, 6, (("IMPORTED COMMERCIAL RICE", "", ""), ("", "IMPORTED COMMERCIAL RICE", ""),
                             ("IMPORTED COMMERCIAL", "RICE", ""), ("IMPORTED", "COMMERCIAL RICE", ""))),
            (PORK, 6, 6, 9, (("IMPORTED", "PORK", ""), ("POULTRY PRODUCTS", "", ""),
                              ("", "BEEF MEAT PRODUCTS", ""), ("POULTRY", "PRODUCTS", ""))),
        ):
            for split in (*controls, ("", "", "Category heading"), ("New section", "Unknown band", ""),
                          ("IMPORTED COMMERCIAL", "RICE", "Printed in third cell")):
                rows = DEFAULT_ROWS[:at] + [split] + DEFAULT_ROWS[at:]
                raw = document(rows=rows)
                r = packet(raw, chosen, section_row=section_row, row_ordinal=target)
                with self.subTest(chosen=chosen, split=split), self.assertRaisesRegex(
                        ObservationHold, "^ambiguous_split_section_or_missing_identity$"):
                    inspect_listed_ncr_cell(**args(raw, r, chosen))
        # A malformed divider preceding a later unambiguous full-width Local
        # band is not part of that band's proof. The verified location shifts.
        raw = document(rows=[("IMPORTED COMMERCIAL", "RICE", "")] + DEFAULT_ROWS)
        self.assertEqual("29.13", inspect_listed_ncr_cell(**args(
            raw, packet(raw, RICE, section_row=5, row_ordinal=6)))["reported_price"])
        # Unrelated, properly shaped data rows may contain a different price;
        # only glyph positions (never amounts) are consulted for neighbors.
        rows = DEFAULT_ROWS[:3] + [("Ordinary other cultivar", "Different specification", "8.75")] + DEFAULT_ROWS[3:]
        raw = document(rows=rows)
        self.assertEqual("29.13", inspect_listed_ncr_cell(**args(raw, packet(raw, row_ordinal=6)))["reported_price"])

    def test_wrong_report_or_incomplete_prerequisites_do_not_substitute(self):
        raw = document()
        normal = packet(raw)
        wrong_url = URL.replace("Daily-Price-Index-February-8-2024", "February-8-2024-DPI-AFC")
        for wrong in (wrong_url, URL.replace("Daily-Price-Index", "Price-Monitoring")):
            with self.subTest(wrong=wrong), self.assertRaisesRegex(ObservationHold, "^listed_native_source_family$"):
                inspect_listed_ncr_cell(**args(raw, normal, listed_pdf_url=wrong, download_url=wrong))
        for key in ("listing", "source", "header", "identity", "row", "unit"):
            bad = {k:v for k,v in normal.items() if k != key}
            with self.subTest(key=key), patch("pdfplumber.open", side_effect=AssertionError("late rejection")), \
                    self.assertRaises(ObservationHold):
                inspect_listed_ncr_cell(**args(raw, bad))
        for body in (b'{"schema":"a","schema":"b"}', b'{"amount":NaN}', b'null'):
            with self.subTest(body=body), self.assertRaises(ObservationHold):
                inspect_listed_ncr_cell(**args(raw, body))
        old_layout_packet = {k:v for k,v in normal.items() if k not in ("listing", "identity")}
        old_layout_packet["schema"] = "foodcast-ncr-native-row-review/v1"
        buf=json.dumps(old_layout_packet).encode()
        with self.assertRaises(ObservationHold):
            inspect_reviewed_ncr_cell(raw, report_date=DAY, source_url=URL, expected_source_sha256=hash_(raw),
                                      review_bytes=buf, expected_review_sha256=hash_(buf))

    def test_source_index_category_and_visibility_precede_any_numeric_cell(self):
        raw = document()
        for bad_html in (HTML.replace(b"<a ", b"<a hidden "), HTML.replace(b"<h2>Daily Price Index",
                                b"<h2>Daily Retail Price Range"), HTML.replace(b"February 8, 2024<", b"February 9, 2024<")):
            p = packet(raw)
            p["listing"].update(bytes=len(bad_html), sha256=hash_(bad_html))
            p["header"].update(listing_bytes=len(bad_html), listing_sha256=hash_(bad_html))
            with self.subTest(index=bad_html), patch("pdfplumber.open", side_effect=AssertionError("late rejection")), \
                    self.assertRaisesRegex(ObservationHold, "^listed_source_header$"):
                inspect_listed_ncr_cell(**args(raw, p, html=bad_html))

    def test_all_unit_clauses_and_only_one_valid_amount(self):
        for notes in (NOTES[:2], NOTES[:2]+NOTES[3:], NOTES[:4]+NOTES[5:], NOTES[1:],
                      NOTES[:5]+(CLAUSE,)+NOTES[5:],
                      NOTES[:5]+("Ginger: Peso per Piece",)+NOTES[5:],
                      NOTES[:5]+("q) Other unknown unit section",)+NOTES[5:]):
            raw = document(footer=notes)
            with self.subTest(notes=notes), self.assertRaises(ObservationHold):
                inspect_listed_ncr_cell(**args(raw, packet(raw)))
        for raw in (document(add_page=True), document(wrong_roles=True)):
            with self.subTest(size=len(raw)), self.assertRaises(ObservationHold):
                inspect_listed_ncr_cell(**args(raw, packet(raw)))
        for printed in ("", "0.00", "1.1", "1.00 2.00", "33.00/kg", "N/A", "01.50"):
            rows=list(DEFAULT_ROWS); rows[3]=(rows[3][0],rows[3][1],printed)
            raw=document(rows=rows)
            with self.subTest(printed=printed), self.assertRaises(ObservationHold):
                inspect_listed_ncr_cell(**args(raw, packet(raw)))


if __name__ == "__main__":
    main()
