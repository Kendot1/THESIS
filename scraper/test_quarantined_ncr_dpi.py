"""Generated PDF fixtures only. No external source, receipt, commodity row or filesystem fixture."""
from datetime import date
from hashlib import sha256
import unittest
from unittest.mock import patch

from scraper.quarantined_ncr_dpi import HeaderCheckError, inspect_quarantined_ncr_dpi


DAY = date(2026, 12, 20)
URL = "https://www.da.gov.ph/wp-content/uploads/2026/12/December-20-2026-DPI-AFC.pdf"
TITLE = ("DAILY PRICE INDEX", "National Capital Region (NCR)", "(Sunday, December 20, 2026)")
CAPTION = "Prevailing Retail Price of Agri-fishery Commodities in Selected Wet Markets"
ROLE = (("COMMODITY",), ("SPECIFICATION",), ("PREVAILING RETAIL", "PRICE PER UNIT", "(P/UNIT)"))


def fixture(*, title=TITLE, captions=(CAPTION,), extra=(), role=ROLE, shift=0, wide=False, grid=True,
            twin=False, footer=(), later_roles=False, clipboard=False):
    # Generated ordinary vector text and line grid. Never copy an original PDF, price or row.
    height = 792
    xs = [72 + shift, 262 + shift, 436 + shift, 557 + shift]
    top = 184 + shift
    ys = [top, top + 50, top + 100]
    if wide:
        xs.append(592 + shift)
    content = []

    def line(x0, y0, x1, y1):
        content.append(f"{x0} {height-y0} m {x1} {height-y1} l S")

    def label(x, y, value):
        value = value.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        content.append(f"BT /F1 8 Tf 1 0 0 1 {x} {height-y} Tm ({value}) Tj ET")

    if grid:
        for x in xs:
            line(x, ys[0], x, ys[-1])
        for y in ys:
            line(xs[0], y, xs[-1], y)
    if twin:
        for x in (570, 590, 610):
            line(x, ys[0], x, ys[-1])
        for y in ys:
            line(570, y, 610, y)
    for i, text in enumerate((*title, *captions, *extra)):
        label(73 + shift, 22 + 14*i + shift, text)
    for i, col in enumerate(role):
        for j, text in enumerate(col):
            label(xs[i]+4, top+11+j*12, text)
    if later_roles:
        for i, col in enumerate(ROLE):
            for j, text in enumerate(col):
                label(xs[i]+4, top+61+j*12, text)
    if clipboard:
        label(73, top-14, "PREVAILING RETAIL PRICE PER UNIT (P/UNIT)")
    for i, text in enumerate(footer):
        label(73, ys[-1]+30+i*14, text)
    stream = ("\n".join(content) + "\n").encode("ascii")
    objects = [b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
               b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 640 792] /Contents 5 0 R "
               b"/Resources << /Font << /F1 4 0 R >> >> >>",
               b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
               b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"endstream"]
    raw = bytearray(b"%PDF-1.4\n")
    offsets = []
    for i, obj in enumerate(objects, 1):
        offsets.append(len(raw))
        raw.extend(f"{i} 0 obj\n".encode() + obj + b"\nendobj\n")
    xref = len(raw)
    raw.extend(b"xref\n0 6\n0000000000 65535 f \n")
    for offset in offsets:
        raw.extend(f"{offset:010d} 00000 n \n".encode())
    raw.extend(f"trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode())
    return bytes(raw)


def inspect(opts=None, requested=DAY, url=URL, expected=None):
    content = fixture(**(opts or {}))
    return inspect_quarantined_ncr_dpi(content, requested, url, expected or sha256(content).hexdigest())


class EvidenceTests(unittest.TestCase):
    def test_original_translated_and_wrapped_headers_are_not_receipts(self):
        for opts in ({}, {"shift":19}, {"captions":("Prevailing Retail Price of Agri-fishery",
                                                    "Commodities in Selected Wet Markets")}):
            with self.subTest(opts=opts), \
                    patch("pdfplumber.page.Page.extract_text", side_effect=AssertionError("no page flatten")), \
                    patch("pdfplumber.page.Page.extract_tables", side_effect=AssertionError("no data rows")), \
                    patch("pdfplumber.table.Table.extract", side_effect=AssertionError("no table rows")):
                result = inspect(opts)
                self.assertEqual("quarantined_header_verified_only", result["status"])
                self.assertEqual(DAY.isoformat(), result["printed_date"])
                self.assertEqual(sha256(fixture(**opts)).hexdigest(), result["source_sha256"])
                self.assertEqual(3, len(result["header_cell_boxes"]))
                self.assertTrue(all(result[k] is False for k in
                                    ("prices_parsed", "approved_for_ingestion", "approved_for_training")))
                self.assertIsNone(result["physical_unit"])
                self.assertIsNone(result["published_at"])

    def test_bad_title_or_date_fails_its_own_gate(self):
        for title, extra, gate in (
            (("Price Monitoring", *TITLE[1:]), (), "one_exact_ncr_dpi_title"),
            ((TITLE[0], "CALABARZON", TITLE[2]), (), "one_exact_ncr_dpi_title"),
            ((TITLE[0], "Other", TITLE[1], TITLE[2]), (), "three_adjacent_title_lines"),
            (TITLE, TITLE, "one_exact_ncr_dpi_title"),
            ((*TITLE[:2], "December 20, 2026"), (), "parenthesized_weekday_date"),
            ((*TITLE[:2], "(Monday, December 20, 2026)"), (), "printed_weekday_agrees"),
            ((*TITLE[:2], "(Saturday, December 19, 2026)"), (), "printed_requested_date_agree"),
            ((*TITLE[:2], "(Sunday, February 30, 2026)"), (), "valid_printed_calendar_date"),
            (TITLE, ("(Saturday, December 19, 2026)",), "one_unambiguous_printed_date"),
            (TITLE, ("Other date: 2026-12-19",), "one_unambiguous_printed_date"),
            (TITLE, ("Date of Monitoring: invalid",), "explicit_monitoring_field_not_this_layout"),
            (TITLE, ("Previous Date of Monitoring: December 20, 2026",), "explicit_monitoring_field_not_this_layout"),
        ):
            with self.subTest(title=title, extra=extra), self.assertRaisesRegex(HeaderCheckError, "^"+gate+"$"):
                inspect({"title":title, "extra":extra})

    def test_caption_is_complete_unique_and_above_first_table(self):
        for caption, footer in (
            ((), (CAPTION,)), ((CAPTION.replace("Prevailing", "Average"),), ()),
            ((CAPTION.replace("Wet Markets", "Supermarkets"),), ()),
            ((CAPTION + " in Other Markets",), ()), ((CAPTION, CAPTION), ()),
            (("Weekly Market Review: "+CAPTION,), ()),
            (("Prevailing Retail Price", "Other section", "of Agri-fishery Commodities in Selected Wet Markets"), ()),
            ((CAPTION, CAPTION.replace("Prevailing", "Average")), ()),
        ):
            with self.subTest(caption=caption), self.assertRaisesRegex(HeaderCheckError, "^one_exact_retail_market_caption$"):
                inspect({"captions":caption, "footer":footer})

    def test_wrong_cell_statistic_or_geometry_cannot_substitute(self):
        for options, gate in (
            ({"role":(ROLE[1], ROLE[0], ROLE[2])}, "native_header_role_1"),
            ({"role":(ROLE[0], ROLE[1], ROLE[2][:2]), "clipboard":True}, "native_header_role_3"),
            ({"role":(ROLE[0], ("SPECIFICATION","(P/UNIT)"), ROLE[2][:2])}, "native_header_role_2"),
            ({"role":(ROLE[0], ROLE[1], ("AVERAGE RETAIL","PRICE PER UNIT","(P/UNIT)"))}, "native_header_role_3"),
            ({"role":(ROLE[0], ROLE[1], ("PREVAILING RETAIL","PRICE PER KILOGRAM","(P/KG)"))}, "native_header_role_3"),
            ({"role":(ROLE[0], ROLE[1], ("PREVAILING RETAIL","PRICE PER UNIT","(P/UNIT) OTHER"))}, "native_header_role_3"),
            ({"role":(("NOT HEADER",),("NOT HEADER",),("NOT HEADER",)), "later_roles":True}, "native_header_role_1"),
            ({"wide":True}, "three_native_cells"), ({"grid":False}, "native_first_table"),
            ({"twin":True}, "unambiguous_first_table"),
        ):
            with self.subTest(options=options), self.assertRaisesRegex(HeaderCheckError, "^"+gate+"$"):
                inspect(options)

    def test_digest_and_canonical_official_family_are_checked_before_open(self):
        for kw, gate in (
            ({"expected":"0"*64}, "capture_sha256"), ({"expected":"bad"}, "capture_sha256"),
            ({"requested":date(2026,12,19)}, "official_filename_requested_date"),
            ({"url":URL.replace("/2026/12/", "/2026/11/")}, "official_filename_requested_date"),
            ({"url":URL.replace("-AFC", "")}, "official_filename_requested_date"),
            ({"url":URL + "?date=2026-12-20"}, "official_filename_requested_date"),
            ({"url":URL.replace("www.da.gov.ph", "mirror.invalid")}, "official_filename_requested_date"),
        ):
            with self.subTest(kw=kw), patch("pdfplumber.open", side_effect=AssertionError("invalid inputs parsed")), \
                    self.assertRaisesRegex(HeaderCheckError, "^"+gate+"$"):
                inspect(**kw)


if __name__ == "__main__":
    unittest.main()
