"""Offline, invented index HTML and vector header fixtures. Nothing downloads or becomes a price."""
from datetime import date, datetime
from hashlib import sha256
from unittest import TestCase, main
from unittest.mock import patch

from scraper.quarantine_index import select_quarantine_index_link
from scraper.quarantined_ncr_dpi import (
    HeaderCheckError, inspect_listed_ncr_dpi_header, inspect_quarantined_ncr_dpi,
)
from scraper.test_quarantined_ncr_dpi import CAPTION, ROLE, fixture


MON = date(2026, 12, 21)
INDEX = "https://www.da.gov.ph/price-monitoring/"
UPLOAD = "https://www.da.gov.ph/wp-content/uploads/2026/12/"
NEW = UPLOAD + "Daily-Price-Index-December-21-2026.pdf"
AFC = UPLOAD + "December-21-2026-DPI-AFC.pdf"
RANGE = UPLOAD + "Price-Monitoring-December-21-2026.pdf"
AUTH = "Department of Agriculture"
TITLE = (AUTH, "DAILY PRICE INDEX", "National Capital Region (NCR)", "(Monday, December 21, 2026)")
PARENT = "<h2>Daily Price Index</h2>"
YEAR = "<h3>2026 Daily Price Index</h3>"
LABEL = "December 21, 2026"


def href(url=NEW, label=LABEL, attrs=""):
    return f'<a href="{url}" {attrs}>{label}</a>'


def listing(rows=None, *, parent=PARENT, year=YEAR):
    return (parent + year + (rows if rows is not None else href())).encode("utf-8")


def digest(buf):
    return sha256(buf).hexdigest()


def inputs(*, html=None, source=NEW, opts=None, **overrides):
    native = fixture(**{"title": TITLE, **(opts or {})})
    index = listing(href(source)) if html is None else html
    args = dict(content=native, requested=MON, listing_url=INDEX, listing_content=index,
                expected_listing_sha256=digest(index), listed_pdf_url=source, download_url=source,
                expected_sha256=digest(native))
    args.update(overrides)
    return args


class ListedHeaderTests(TestCase):
    def reject_before_open(self, args, gate):
        with patch("pdfplumber.open", side_effect=AssertionError("PDF decoder must not run")), \
                self.assertRaisesRegex(HeaderCheckError, "^" + gate + "$"):
            inspect_listed_ncr_dpi_header(**args)

    def test_two_witnessed_names_use_a_single_page_and_emit_only_evidence(self):
        import pdfplumber
        for url, family in ((NEW, "daily_price_index_dated"), (AFC, "dated_dpi_afc")):
            for host in ("www.da.gov.ph", "da.gov.ph"):
                url2 = url.replace("www.da.gov.ph", host)
                in_ = inputs(source=url2, listing_url=INDEX.replace("www.da.gov.ph", host))
                with self.subTest(url=url2), patch("http.client.HTTPSConnection.connect",
                        side_effect=AssertionError("no network")), patch("pdfplumber.open",
                        wraps=pdfplumber.open) as opened, patch("pdfplumber.page.Page.extract_text",
                        side_effect=AssertionError("no whole page text")), patch("pdfplumber.table.Table.extract",
                        side_effect=AssertionError("no table body")):
                    h = inspect_listed_ncr_dpi_header(**in_)
                    self.assertEqual(1, opened.call_count)
                    self.assertEqual([1], opened.call_args.kwargs["pages"])
                    self.assertEqual(("listed_quarantined_header_verified_only", family, url2, url2, url2),
                                     (h["status"], h["source_family"], h["listed_pdf_url"],
                                      h["download_url"], h["source_url"]))
                    self.assertEqual(MON.isoformat(), h["printed_date"])
                    self.assertEqual((in_["expected_sha256"], in_["expected_listing_sha256"],
                                      len(in_["listing_content"])), (h["source_sha256"],
                                      h["listing_sha256"], h["listing_bytes"]))
                    self.assertEqual((1, 1, 1), (h["page"], h["table"], h["header_row"]))
                    self.assertEqual(3, len(h["header_cell_boxes"]))
                    for field in ("prices_parsed", "approved_for_ingestion", "approved_for_training"):
                        self.assertIs(h[field], False)
                    self.assertIsNone(h["published_at"])
                    self.assertIsNone(h["physical_unit"])
                    self.assertNotIn("rows", h)
                    self.assertNotIn("price", h)

    def test_new_day_and_prior_day_must_agree_in_all_three_places(self):
        sun = date(2026, 12, 20)
        for url in (NEW, AFC):
            url0 = url.replace("21-2026", "20-2026")
            header = (*TITLE[:3], "(Sunday, December 20, 2026)")
            for good in (True, False):
                a = inputs(source=url0, requested=sun, html=listing(href(url0, "December 20, 2026")),
                           opts={"title": header if good else TITLE})
                with self.subTest(url=url0, good=good):
                    if good:
                        self.assertEqual(sun.isoformat(), inspect_listed_ncr_dpi_header(**a)["printed_date"])
                    else:
                        with self.assertRaisesRegex(HeaderCheckError, "^printed_requested_date_agree$"):
                            inspect_listed_ncr_dpi_header(**a)

    def test_parent_category_visible_year_and_own_link_text_are_required(self):
        wrong = "<h2>Daily Retail Price Range</h2>"
        for html in (
            listing(parent=""), listing(parent=wrong), listing(parent=PARENT + wrong),
            listing(parent="<template>" + PARENT + "</template>"),
            listing(parent='<h2 style="display:none">Daily Price Index</h2>'),
            listing(parent='<h2>Daily <span hidden>Price</span> Index</h2>'),
            listing(parent=PARENT + "<h3>Daily Retail Price Range</h3>", year="<h4>2026 Daily Price Index</h4>"),
            listing(year="<h2>2026 Daily Price Index</h2>"),
            listing(year="<h3>2025 Daily Price Index</h3>"), listing(year=YEAR + YEAR),
            listing(year="<h3 hidden>2026 Daily Price Index</h3>"),
            listing(year="<h3>2026 Daily Retail Price Range</h3>"),
            listing(href(NEW, "December 20, 2026")), listing(href(NEW, "<span hidden>" + LABEL + "</span>")),
            listing("<template>" + href() + "</template>"), listing(href(attrs='aria-hidden="true"')),
            listing(href(url=RANGE)), listing(href(NEW) + href(AFC)),
            listing(href() + href(RANGE, "Corrected " + LABEL)),
            listing(href() + "<h4>Revised daily reports</h4>" + href(AFC)),
            listing(href() + "<template><h4>Help</h4></template>" + href(AFC)),
            listing(href() + "<h2>Daily Retail Price Range</h2>" + YEAR + href()),
            listing(href() + "<a href='" + NEW + "' hidden>" + LABEL + "</a>"),
        ):
            with self.subTest(html=html):
                self.reject_before_open(inputs(html=html), "visible_unique_official_index_row")

    def test_nested_visible_label_duplicate_same_link_and_separate_family_are_ok(self):
        rows = (href(NEW, "<b>December</b> 21, 2026") + href() +
                "<h2>Daily Retail Price Range</h2><h3>2026</h3>" + href(RANGE))
        for html in (listing(rows), listing(rows, parent="<h1>Market information</h1>" + PARENT)):
            with self.subTest(html=html):
                self.assertEqual(NEW, inspect_listed_ncr_dpi_header(**inputs(html=html))["source_url"])

    def test_untrusted_url_or_mismatched_listing_never_opens_pdf(self):
        for url in (RANGE, NEW.replace("Daily-Price-Index", "Noche-Buena-Price-Guide"),
                    NEW.replace("Daily-Price-Index", "Daily-Cigarette-Price-Monitoring"),
                    NEW.replace("/12/", "/11/"), NEW.replace("21-2026", "20-2026"),
                    NEW.replace("Daily-Price-Index", "daily-price-index"), AFC.replace("-AFC", ""),
                    NEW.replace("www.da.gov.ph", "example.test"), NEW.replace("https://", "http://"),
                    NEW.replace("www.da.gov.ph", "www.da.gov.ph:443"), NEW + "?copy=1", NEW + "#page=1",
                    NEW.replace("Index-", "Index%2D"), NEW + "\n", None, []):
            with self.subTest(url=url):
                self.reject_before_open(inputs(listed_pdf_url=url, download_url=url),
                                        "listed_final_url_agree" if type(url) is not str
                                        else "official_header_family_requested_date")
        for url in (AFC, RANGE, NEW + "?v=2", NEW.replace("www.da.gov.ph", "da.gov.ph"), None):
            with self.subTest(redirect=url):
                self.reject_before_open(inputs(download_url=url), "listed_final_url_agree")
        self.reject_before_open(inputs(html=listing(href(AFC))), "visible_row_matches_capture_url")

    def test_root_relative_urls_bind_to_the_actual_host_without_a_document_base(self):
        path = "/wp-content/uploads/2026/12/Daily-Price-Index-December-21-2026.pdf"
        for host in ("www.da.gov.ph", "da.gov.ph"):
            url = "https://" + host + path
            with self.subTest(host=host):
                h = inspect_listed_ncr_dpi_header(**inputs(source=url, html=listing(href(path)),
                    listing_url="https://" + host + "/price-monitoring/"))
                self.assertEqual(url, h["source_url"])
        self.reject_before_open(inputs(html=listing(href(path)), listing_url=INDEX.replace("www.", "")),
                                "visible_row_matches_capture_url")
        for spelling in (".." + path, "/not-the-index/.." + path, "//www.da.gov.ph" + path):
            with self.subTest(spelling=spelling):
                self.reject_before_open(inputs(html=listing(href(spelling))), "visible_unique_official_index_row")
        for whole in (b'<base href="https://example.test/">' + listing(href(path)),
                      listing(href(path)) + b'<base href="https://www.da.gov.ph/">'):
            with self.subTest(base=whole):
                self.reject_before_open(inputs(html=whole), "visible_unique_official_index_row")

    def test_listing_origin_date_and_fingerprints_are_pinned(self):
        for index in (INDEX.replace("https:", "http:"), INDEX.replace("www.da.gov.ph", "example.test"),
                      INDEX + "more", INDEX + "#report", INDEX + "?report=1", None, []):
            with self.subTest(index=index):
                self.reject_before_open(inputs(listing_url=index), "official_index_url")
        for day in ("2026-12-21", datetime(2026, 12, 21), None):
            with self.subTest(day=day):
                self.reject_before_open(inputs(requested=day), "requested_calendar_date")
        for index in (b"", bytearray(b"abc"), b"x" * (4 * 1024 * 1024 + 1)):
            with self.subTest(index_type=type(index).__name__, length=len(index)):
                self.reject_before_open(inputs(listing_content=index), "index_byte_budget")
        for sha in ("0" * 64, "wrong", digest(listing()).upper(), None):
            with self.subTest(sha=sha):
                self.reject_before_open(inputs(expected_listing_sha256=sha), "index_capture_sha256")
        for key in ("expected_sha256", "expected_listing_sha256"):
            self.reject_before_open(inputs(**{key: "0" * 64}),
                                    "capture_sha256" if key == "expected_sha256" else "index_capture_sha256")
        for buf in (b"\xff\xfe", b"<![BAD]>"):
            with self.subTest(buf=buf):
                self.reject_before_open(inputs(html=buf), "visible_unique_official_index_row")
        self.reject_before_open(inputs(content=b"%PDF-altered"), "capture_sha256")
        self.reject_before_open(inputs(content=b"not-pdf", expected_sha256=digest(b"not-pdf")), "pdf_signature")

    def test_printed_agency_date_family_and_native_statistic_still_apply(self):
        for opts, gate in (
            ({"title": TITLE[1:]}, "agency_above_index_title"),
            ({"title": (AUTH, AUTH, *TITLE[1:])}, "agency_above_index_title"),
            ({"title": (AUTH, "Other agency", *TITLE[1:])}, "agency_above_index_title"),
            ({"title": (AUTH, "DAILY RETAIL PRICE RANGE", *TITLE[2:])}, "one_exact_ncr_dpi_title"),
            ({"title": (AUTH, TITLE[1], "CALABARZON", TITLE[3])}, "one_exact_ncr_dpi_title"),
            ({"extra": ("Daily Retail Price Range",)}, "single_index_report_family"),
            ({"extra": ("Daily Cigarette Price Monitoring",)}, "single_index_report_family"),
            ({"title": (*TITLE[:3], "(Sunday, December 21, 2026)")}, "printed_weekday_agrees"),
            ({"extra": ("2026-12-19",)}, "one_unambiguous_printed_date"),
            ({"captions": (), "footer": (CAPTION,)}, "one_exact_retail_market_caption"),
            ({"role": (ROLE[0], ROLE[1], ("AVERAGE RETAIL", "PRICE PER UNIT", "(P/UNIT)"))}, "native_header_role_3"),
            ({"role": (ROLE[1], ROLE[0], ROLE[2])}, "native_header_role_1"),
            ({"role": (ROLE[0], ROLE[1], ROLE[2][:2]), "clipboard": True}, "native_header_role_3"),
            ({"wide": True}, "three_native_cells"),
        ):
            with self.subTest(opts=opts), self.assertRaisesRegex(HeaderCheckError, "^" + gate + "$"):
                inspect_listed_ncr_dpi_header(**inputs(opts=opts))

    def test_one_printed_date_even_when_an_extra_report_date_is_abbreviated(self):
        for stamp in (
            "Dec. 20, 2026", "Dec 20, 2026", "December 20th, 2026", "20 Dec 2026", "20 Dec. 2026",
            "Sunday, 20 Dec 2026", "Sun. 20th Dec. 2026", "Dec. 20 2026", "20-Dec-2026",
            "Dec.20,2026", "DEC 20,2026", "Sept. 1, 2026", "1 Sep 2026", "May 7th, 2026",
            "Sunday, 20 December 2026", "2026-12-20", "20/12/2026",
            "Dec. 21, 2026",  # repeated same-day reference also violates the one-date rule
        ):
            for family in (NEW, AFC):
                with self.subTest(stamp=stamp, family=family), self.assertRaisesRegex(
                        HeaderCheckError, "^one_unambiguous_printed_date$"):
                    inspect_listed_ncr_dpi_header(**inputs(source=family, opts={"extra": ("Report date: " + stamp,)}))
        for opts in (
            {"extra": ("Edition 20 / 2026",)}, {"extra": ("Dec edition 20 of 2026",)},
            {"extra": ("Reference 20261220",)}, {"footer": ("Report date: Dec. 20, 2026",)},
        ):
            with self.subTest(control=opts):
                self.assertEqual(MON.isoformat(), inspect_listed_ncr_dpi_header(**inputs(opts=opts))["printed_date"])
        for title_day in ("(Monday, Dec. 21, 2026)", "(Monday, 21 Dec 2026)"):
            with self.subTest(primary=title_day), self.assertRaisesRegex(HeaderCheckError, "^parenthesized_weekday_date$"):
                inspect_listed_ncr_dpi_header(**inputs(opts={"title": (*TITLE[:3], title_day)}))
        # This new rule is specifically for the listing-bound API.
        a = inputs(source=AFC, opts={"extra": ("Report date: Dec. 20, 2026",)})
        self.assertEqual("quarantined_header_verified_only", inspect_quarantined_ncr_dpi(
            a["content"], MON, AFC, a["expected_sha256"])["status"])

    def test_select_and_datalist_options_do_not_satisfy_a_directory_link(self):
        for outer in ("select", "datalist", "optgroup", "option", "textarea"):
            for inner in (href(), "<option>" + href() + "</option>"):
                html = listing(f"<{outer}>{inner}</{outer}>")
                with self.subTest(outer=outer, inner=inner):
                    self.reject_before_open(inputs(html=html), "visible_unique_official_index_row")
                    if outer != "textarea":  # stdlib textarea tokenization may already suppress markup
                        self.assertEqual(NEW, select_quarantine_index_link(html.decode(), MON))
        for outer in ("select", "datalist"):
            nested = f"<{outer}><option>" + href(AFC) + f"</option></{outer}>"
            self.reject_before_open(inputs(html=listing(href() + nested)), "visible_unique_official_index_row")
            good = listing(f"<{outer}><option>Choose a year</option></{outer}>" + href())
            self.assertEqual(NEW, inspect_listed_ncr_dpi_header(**inputs(html=good))["source_url"])

    def test_original_afc_only_and_raw_quarantine_behaviors_are_unchanged(self):
        a = inputs()
        with patch("pdfplumber.open", side_effect=AssertionError("old API remained AFC only")), \
                self.assertRaisesRegex(HeaderCheckError, "^official_filename_requested_date$"):
            inspect_quarantined_ncr_dpi(a["content"], MON, NEW, a["expected_sha256"])
        a = inputs(source=AFC, opts={"title": TITLE[1:]})
        h = inspect_quarantined_ncr_dpi(a["content"], MON, AFC, a["expected_sha256"])
        self.assertEqual("quarantined_header_verified_only", h["status"])
        self.assertNotIn("listing_sha256", h)
        # Legacy captures with a unique year heading remain inert raw-only. They
        # cannot be reused by the new header review without the visible parent.
        no_parent = listing(parent="")
        self.assertEqual(NEW, select_quarantine_index_link(no_parent.decode(), MON))
        self.reject_before_open(inputs(html=no_parent), "visible_unique_official_index_row")


if __name__ == "__main__":
    main()
