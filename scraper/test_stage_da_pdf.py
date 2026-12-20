"""Synthetic-only coverage for exact-date, no-write-by-default DA PDF staging."""
from contextlib import redirect_stdout
from datetime import date
from hashlib import sha256
import io
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from scraper import parser
from scraper import stage_da_pdf as stage
from scraper.pdf_detector import DA_PRICE_MONITORING_PAGE

DAY = date(2026, 12, 19)
PDF_URL = "https://www.da.gov.ph/wp-content/uploads/2026/12/December-19-2026-DPI.pdf"
PDF = b"%PDF-1.7\nsynthetic marker, verified by date fixture only\n"
LISTING = ('<h2>2026 Daily Price Index</h2>'
           '<a href="/wp-content/uploads/2026/12/December-18-2026-DPI.pdf">Earlier report</a>'
           f'<a href="{PDF_URL}">Exact requested report</a>').encode()


class Response:
    def __init__(self, body=b"", *, status=200, **headers):
        self.status = status
        self.body = io.BytesIO(body)
        self.headers = {key.replace("_", "-"): val for key, val in headers.items()}

    def getheader(self, key, default=None):
        return self.headers.get(key, default)

    def read1(self, size):
        return self.body.read(size)


class StageDailyTests(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory(prefix="offline-da-collection-fixture-")
        self.addCleanup(root.cleanup)
        self.root = Path(root.name).resolve(strict=True)
        self.destination = self.root / "new-receipt"

    def fake_sources(self, *, listing=LISTING):
        def fetch(url, *, listing=False):
            if listing:
                self.assertEqual(DA_PRICE_MONITORING_PAGE, url)
                return html, DA_PRICE_MONITORING_PAGE
            self.assertEqual(PDF_URL, url)
            return PDF, PDF_URL

        html = listing
        return Mock(side_effect=fetch)

    def test_explicit_plan_has_no_fetch_or_file_writes(self):
        output = io.StringIO()
        with patch("sys.argv", ["stage_da_pdf", "--report-date", DAY.isoformat(),
                                "--destination", str(self.destination)]), \
                patch.object(stage, "collect", side_effect=AssertionError("plan must not collect")), \
                redirect_stdout(output):
            self.assertEqual(0, stage.main())
        self.assertEqual("plan_only", json.loads(output.getvalue())["status"])
        self.assertFalse(self.destination.exists())

    def test_stage_preserves_exact_index_pdf_and_metadata_only(self):
        fetch = self.fake_sources()
        inspector = Mock(return_value=(DAY, 2))
        result = stage.collect(DAY, self.destination, fetch=fetch, inspect_pdf=inspector)
        inspector.assert_called_once_with(PDF, DAY)
        self.assertEqual(2, fetch.call_count)
        self.assertEqual(PDF, (self.destination / "source.pdf").read_bytes())
        self.assertEqual(LISTING, (self.destination / "source-index.html").read_bytes())
        self.assertEqual(result, json.loads((self.destination / "receipt.json").read_bytes()))
        self.assertEqual(sha256(PDF).hexdigest(), result["files"]["source.pdf"]["sha256"])
        self.assertEqual(DAY.isoformat(), result["printed_report_date"])
        self.assertEqual("page_1_date_of_monitoring", result["printed_report_date_basis"])
        self.assertIsNone(result["published_at"])
        self.assertFalse(result["approved_for_ingestion"])
        self.assertFalse(result["parsed_prices"])
        self.assertEqual({"source.pdf", "source-index.html", "receipt.json"},
                         {item.name for item in self.destination.iterdir()})

    def test_no_exact_date_cannot_substitute_earlier_report(self):
        fetch = self.fake_sources(listing=LISTING.split(f'<a href="{PDF_URL}"'.encode())[0])
        with self.assertRaisesRegex(ValueError, "no older date was substituted"):
            stage.collect(DAY, self.destination, fetch=fetch)
        self.assertEqual(1, fetch.call_count)
        self.assertFalse(self.destination.exists())

    def test_query_only_date_and_wrong_printed_date_fail_before_writes(self):
        listing = LISTING.replace(PDF_URL.encode(), PDF_URL.replace("December-19-2026-DPI.pdf",
                                                                    "undated.pdf?x=December-19-2026").encode())
        fetch = self.fake_sources(listing=listing)
        with self.assertRaisesRegex(ValueError, "plain official DA HTTPS"):
            stage.collect(DAY, self.destination, fetch=fetch)
        self.assertEqual(1, fetch.call_count)
        with self.assertRaisesRegex(ValueError, "PDF evidence does not match"):
            stage.collect(DAY, self.destination, fetch=self.fake_sources(),
                          inspect_pdf=lambda *_: (date(2026, 12, 18), 1))
        self.assertFalse(self.destination.exists())

    def test_existing_destination_fails_before_any_download(self):
        self.destination.mkdir()
        original = self.destination / "original.txt"
        original.write_bytes(b"keep")
        fetch = self.fake_sources()
        with self.assertRaisesRegex(ValueError, "already exists"):
            stage.collect(DAY, self.destination, fetch=fetch)
        fetch.assert_not_called()
        self.assertEqual(b"keep", original.read_bytes())

    def connection(self, response):
        obj = Mock()
        obj.getresponse.return_value = response
        return obj

    def test_redirect_outside_da_or_to_other_pdf_never_makes_request(self):
        for target in ("https://example.invalid/another.pdf",
                       PDF_URL.replace("December-19", "December-20"), PDF_URL + "?x=1"):
            with self.subTest(target=target):
                initial = self.connection(Response(status=302, Location=target))
                network = Mock(return_value=initial)
                with self.assertRaises(ValueError):
                    stage._fetch(PDF_URL, listing=False, connection_factory=network)
                network.assert_called_once_with("www.da.gov.ph", timeout=12)
                initial.close.assert_called_once()

    def test_same_path_da_host_redirect_is_validated_and_not_credentialed(self):
        canonical = PDF_URL.replace("www.da.gov.ph", "da.gov.ph")
        first = self.connection(Response(status=301, Location=canonical))
        second = self.connection(Response(PDF, Content_Type="application/pdf", Content_Length=str(len(PDF))))
        network = Mock(side_effect=[first, second])
        self.assertEqual((PDF, canonical), stage._fetch(PDF_URL, listing=False, connection_factory=network))
        self.assertEqual(["www.da.gov.ph", "da.gov.ph"], [x.args[0] for x in network.call_args_list])
        for con in (first, second):
            self.assertEqual("GET", con.request.call_args.args[0])
            self.assertNotIn("Authorization", con.request.call_args.kwargs["headers"])
            self.assertNotIn("Cookie", con.request.call_args.kwargs["headers"])
            con.close.assert_called_once()

    def test_transport_rejects_non_pdf_wrong_length_and_excess_bytes(self):
        for response in (Response(PDF, Content_Type="text/html"),
                         Response(PDF, Content_Type="application/pdf", Content_Length="2"),
                         Response(PDF, Content_Type="application/pdf")):
            with patch.object(stage, "PDF_LIMIT", 2), self.assertRaises(ValueError):
                stage._fetch(PDF_URL, listing=False, connection_factory=Mock(return_value=self.connection(response)))

    def test_reused_pdf_verification_reads_dates_and_never_parses_price_cells(self):
        text = "Daily Price Index\nDate of Monitoring: December 19 2026\nPrevailing Retail Price Per Unit (P/Unit)"
        other = text.replace("December 19", "December 18")
        for header in (text, other):
            reader = Mock()
            reader.__enter__ = Mock(return_value=SimpleNamespace(pages=[SimpleNamespace(extract_text=lambda: header)]))
            reader.__exit__ = Mock(return_value=False)
            with patch.object(parser.pdfplumber, "open", return_value=reader), \
                    patch.object(parser, "parse_daily_tables", side_effect=AssertionError("no price parsing")):
                if header == text:
                    self.assertEqual((DAY, 1), stage._read_provenance(PDF, DAY))
                else:
                    with self.assertRaisesRegex(RuntimeError, "does not match"):
                        stage._read_provenance(PDF, DAY)


    def first_page_reader(self, text, second_page=None):
        pages = [SimpleNamespace(extract_text=lambda value=text: value)]
        if second_page is not None:
            pages.append(SimpleNamespace(extract_text=lambda: second_page))
        reader = Mock()
        reader.__enter__ = Mock(return_value=SimpleNamespace(pages=pages))
        reader.__exit__ = Mock(return_value=False)
        return reader

    def test_stage_rejects_missing_or_malformed_monitoring_even_with_matching_unrelated_date(self):
        tail = "Prevailing Retail Price Per Unit (P/Unit)\nPublished: December 19, 2026"
        for line in ("", "Date of Monitoring", "Date of Monitoring:", "Date of Monitoring: unknown",
                     "Date of Monitoring: February 30, 2026", "Date of Monitoring: December 19, 2026 draft",
                     "Date of Monitoring: December 19, 2026 and December 20, 2026",
                     "Date of Monitoring: December 19, 2026 (Friday)",
                     "Date of Monitoring: December 19, 2026\nDate of Monitoring: December 20, 2026",
                     "Previous Date of Monitoring: December 19, 2026"):
            with self.subTest(line=line):
                reader = self.first_page_reader(f"Daily Price Index\n{line}\n{tail}",
                                                second_page="Date of Monitoring: December 19, 2026")
                with patch.object(parser.pdfplumber, "open", return_value=reader), \
                        self.assertRaisesRegex(RuntimeError, "Date of Monitoring"):
                    stage.collect(DAY, self.destination, fetch=self.fake_sources())
                self.assertFalse(self.destination.exists())

    def test_stage_uses_exact_monitoring_field_not_the_unrelated_date(self):
        title = "Daily Price Index\nDate of Monitoring: %s\nPrevailing Retail Price Per Unit (P/Unit)"
        unrelated = "\nPublished: December 19, 2026"
        for value in ("December 19, 2026", "Saturday, December 19, 2026", "19 December 2026 (Saturday)"):
            with self.subTest(value=value), \
                    patch.object(parser.pdfplumber, "open", return_value=self.first_page_reader(title % value + unrelated)):
                self.assertEqual((DAY, 1), stage._read_provenance(PDF, DAY))
        older = title % "December 18, 2026" + unrelated
        with patch.object(parser.pdfplumber, "open", return_value=self.first_page_reader(older)), \
                self.assertRaisesRegex(RuntimeError, "does not match"):
            stage.collect(DAY, self.destination, fetch=self.fake_sources())
        self.assertFalse(self.destination.exists())

    def test_legacy_deterministic_parser_keeps_its_unstructured_date_fallback(self):
        page = "Daily Price Index\nPublication: December 19, 2026\nPrevailing Retail Price Per Unit (P/Unit)"
        reader = self.first_page_reader(page)
        rows = [{"fixture_only": True}]
        with patch.object(parser.pdfplumber, "open", return_value=reader), \
                patch("scraper.pdf_detector.fetch_official", return_value=SimpleNamespace(content=PDF, url=PDF_URL)), \
                patch.object(parser, "parse_daily_tables", return_value=(rows, {})) as parse_cells:
            self.assertEqual(rows, parser.parse_pdf(PDF_URL, deterministic=True))
        self.assertEqual(DAY, parse_cells.call_args.args[1])


if __name__ == "__main__":
    unittest.main()
