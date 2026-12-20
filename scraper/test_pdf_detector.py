"""Offline fixtures for DA report discovery, not source-availability proof."""
from datetime import date
import unittest

from scraper.pdf_detector import extract_daily_index_links


def pdf(year, month_number, filename):
    return f"/wp-content/uploads/{year}/{month_number:02d}/{filename}.pdf"


def link(path, title="Report"):
    return f'<a href="{path}">{title}</a>'


def heading(label):
    return f"<h3>{label}</h3>"


class DailyIndexListingTests(unittest.TestCase):
    def test_inclusive_december_to_january_keeps_both_index_sections(self):
        dec = pdf(2026, 12, "December-20-2026-DPI-AFC")
        dec_end = pdf(2026, 12, "Daily-Price-Index-December-31-2026")
        jan = pdf(2027, 1, "Daily-Price-Index-January-1-2027")
        page = (
            heading("2027 Daily Price Index") + link(jan)
            + heading("2026 <span>Daily</span> Price Index") + link(dec_end) + link(dec)
            + heading("Daily Retail Price Range")
            + link(pdf(2026, 12, "Price-Monitoring-December-19-2026"))
        )
        result = extract_daily_index_links(page, date(2026, 12, 20), date(2027, 1, 1))
        self.assertEqual(result, ["https://www.da.gov.ph" + p for p in (dec, dec_end, jan)])

    def test_missing_requested_year_fails_instead_of_returning_partial_evidence(self):
        page = heading("2027 Daily Price Index") + link(pdf(2027, 1, "Daily-Price-Index-January-1-2027"))
        with self.assertRaisesRegex(RuntimeError, "2026 Daily Price Index"):
            extract_daily_index_links(page, date(2026, 12, 31), date(2027, 1, 1))

    def test_retail_weekly_and_cigarette_sections_cannot_supply_daily_gaps(self):
        page = (
            heading("2026 Weekly Average Prices") + link(pdf(2026, 12, "Foo-December-18-2026"))
            + heading("2026 Daily Price Index") + link(pdf(2026, 12, "December-20-2026-DPI-AFC"))
            + heading("2026 Daily Cigarette Price Monitoring")
            + link(pdf(2026, 12, "Foo-December-19-2026"))
            + heading("Daily Retail Price Range")
            + link(pdf(2026, 12, "Price-Monitoring-December-18-2026"))
        )
        result = extract_daily_index_links(page, date(2026, 12, 18), date(2026, 12, 20))
        self.assertEqual(result, ["https://www.da.gov.ph" + pdf(2026, 12, "December-20-2026-DPI-AFC")])

    def test_revision_preference_and_single_year_order_are_unchanged(self):
        first = pdf(2026, 12, "December-20-2026-DPI-AFC")
        older = pdf(2026, 12, "Daily-Price-Index-December-20-2026")
        other = pdf(2026, 12, "Daily-Price-Index-December-18-2026")
        page = heading("2026 Daily Price Index") + link(first) + link(older) + link(other)
        result = extract_daily_index_links(page, date(2026, 12, 18), date(2026, 12, 20))
        self.assertEqual(result, ["https://www.da.gov.ph" + p for p in (other, first)])

    def test_wrong_year_section_and_untrusted_urls_do_not_count(self):
        right = pdf(2027, 1, "Daily-Price-Index-January-1-2027")
        year_mismatch = pdf(2027, 1, "Daily-Price-Index-January-2-2027")
        other_host = "https://example.invalid" + year_mismatch
        non_https = "http://www.da.gov.ph" + year_mismatch
        bad = "https://[not-a-host]/wp-content/uploads/2027/01/January-2-2027.pdf"
        page = (
            heading("2026 Daily Price Index") + link(year_mismatch)
            + heading("2027 Daily Price Index") + link(right) + link(other_host)
            + link(non_https) + link(bad)
        )
        self.assertEqual(
            extract_daily_index_links(page, date(2026, 12, 31), date(2027, 1, 2)),
            ["https://www.da.gov.ph" + right],
        )

    def test_anchor_date_text_cannot_rescue_undated_pdf(self):
        page = heading("2026 Daily Price Index") + link(pdf(2026, 12, "undated"), "December 19, 2026")
        self.assertEqual(extract_daily_index_links(page, date(2026, 12, 19), date(2026, 12, 19)), [])

    def test_reversed_window_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "end date"):
            extract_daily_index_links("", date(2027, 1, 1), date(2026, 12, 31))


if __name__ == "__main__":
    unittest.main()
