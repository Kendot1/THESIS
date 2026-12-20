"""Offline fixtures for raw DA quarantine. No PDF tools, DB, HTTP calls or model runtime required."""
from contextlib import redirect_stdout
from datetime import date, datetime, timezone
from hashlib import sha256
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
from zipfile import ZipFile

from scraper import stage_da_pdf as stage

DAY = date(2026, 12, 19)
STAMP = datetime(2026, 12, 21, 0, 10, 16, 340206, tzinfo=timezone.utc)
PDF_URL = "https://www.da.gov.ph/wp-content/uploads/2026/12/December-19-2026-DPI.pdf"
INDEX = ('<h2>2026 Daily Price Index</h2>'
         '<a href="/wp-content/uploads/2026/12/December-18-2026-DPI.pdf">Earlier</a>'
         f'<a href="{PDF_URL}">Exact report</a>').encode()
# Signature only. The date, document structure, unit and price cannot be verified from this fixture.
PDF = b"%PDF-1.4\r\n\xff\x00synthetic unreadable table\n"


def main(*options):
    output = io.StringIO()
    with patch("sys.argv", ["stage_da_pdf", "--report-date", DAY.isoformat(), *map(str, options)]), \
            redirect_stdout(output):
        assert stage.main() == 0
    return json.loads(output.getvalue())


class QuarantinePlanTests(unittest.TestCase):
    def test_raw_flag_alone_is_offline_and_never_probes_a_destination(self):
        forbidden = AssertionError("offline plan did work")
        with patch.object(stage, "collect", side_effect=forbidden), \
                patch.object(stage, "quarantine", side_effect=forbidden), \
                patch.object(stage, "_fetch", side_effect=forbidden), \
                patch.object(stage, "_quarantine_target", side_effect=forbidden):
            plan = main("--destination", "//not-a-local-directory/out", "--quarantine-only")
        self.assertEqual(("plan_only", "raw_quarantine_only", 0, 0),
                         (plan["status"], plan["mode"], plan["writes"], plan["network_requests"]))

    def test_default_collection_does_not_switch_to_quarantine_after_a_strict_failure(self):
        forbidden = AssertionError("unexpected fallback")
        with patch.object(stage, "collect", side_effect=ValueError("strict evidence unavailable")), \
                patch.object(stage, "quarantine", side_effect=forbidden), \
                patch("sys.stderr", new_callable=io.StringIO), self.assertRaises(SystemExit) as exc:
            main("--destination", "ignored", "--collect")
        self.assertEqual(1, exc.exception.code)

    def test_windows_paths_are_not_probed_on_unsupported_platform(self):
        with patch.object(stage.os, "name", "nt"), patch.object(stage.os, "open") as opened, \
                patch.object(stage, "_fetch") as fetch, self.assertRaisesRegex(ValueError, "POSIX"):
            stage.quarantine(DAY, "X:/private/test.quarantine.zip")
        opened.assert_not_called()
        fetch.assert_not_called()


@unittest.skipUnless(os.name == "posix" and hasattr(os, "O_NOFOLLOW"), "private POSIX capture only")
class RawQuarantineTests(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory(prefix="foodcast-offline-quarantine-")
        self.addCleanup(root.cleanup)
        self.root = Path(root.name).resolve(strict=True)
        self.target = self.root / "evidence.quarantine.zip"

    def sources(self, index=INDEX, pdf=PDF, final=PDF_URL):
        return Mock(side_effect=[(index, stage.DA_PRICE_MONITORING_PAGE), (pdf, final)])

    def test_explicit_entrypoint_preserves_bytes_source_and_completion_time_not_prices(self):
        final = PDF_URL.replace("www.da.gov.ph", "da.gov.ph")
        fetch = self.sources(final=final)
        with patch.object(stage, "_fetch", fetch), patch.object(stage, "datetime") as clock, \
                patch.object(stage, "collect", side_effect=AssertionError("no strict staging")), \
                patch.object(stage, "_read_provenance", side_effect=AssertionError("no PDF parser")):
            def after_download(tz):
                self.assertEqual(2, fetch.call_count)
                self.assertIs(tz, timezone.utc)
                return STAMP
            clock.now.side_effect = after_download
            result = main("--destination", self.target, "--quarantine-only", "--collect")
            clock.now.assert_called_once_with(timezone.utc)
        self.assertEqual([((stage.DA_PRICE_MONITORING_PAGE,), {"listing": True}),
                          ((PDF_URL,), {"listing": False})], fetch.call_args_list)
        with ZipFile(self.target) as archive:
            self.assertEqual({"source-index.bin", "source-pdf.bin", "QUARANTINE.json"}, set(archive.namelist()))
            self.assertIsNone(archive.testzip())
            self.assertEqual(result, json.loads(archive.read("QUARANTINE.json")))
            for name, original in (("source-index.bin", INDEX), ("source-pdf.bin", PDF)):
                self.assertEqual(original, archive.read(name))
                self.assertEqual({"bytes": len(original), "sha256": sha256(original).hexdigest()},
                                 result["files"][name])
        self.assertEqual(0, self.target.stat().st_mode & 0o077)
        self.assertEqual(("da-dpi-raw-quarantine-v1", "quarantined_unverified",
                          "listing_filename_only", DAY.isoformat(), STAMP.isoformat()),
                         tuple(result[k] for k in ("format", "status", "date_evidence", "requested_report_date",
                                                    "retrieved_at_utc")))
        self.assertEqual([stage.DA_PRICE_MONITORING_PAGE, PDF_URL, final],
                         [result[k] for k in ("listing_url", "listed_pdf_url", "download_url")])
        for key in ("published_at", "printed_report_date"):
            self.assertIsNone(result[key])
        for key in ("approved_for_ingestion", "checked_cells_or_units", "parsed_prices"):
            self.assertIs(result[key], False)
        self.assertEqual([self.target], list(self.root.iterdir()))

    def test_wrong_date_or_other_report_section_does_not_fall_back(self):
        for index in (INDEX.replace(b"December-19", b"December-18"),
                      INDEX.replace(b"Daily Price Index", b"Weekly Price Monitoring")):
            with self.subTest(index=index):
                fetch = self.sources(index=index)
                with self.assertRaises((ValueError, RuntimeError)):
                    stage.quarantine(DAY, self.target, fetch=fetch)
                self.assertEqual(1, fetch.call_count)
                self.assertFalse(self.target.exists())

    def test_wrong_download_path_host_and_nonpdf_content_leave_no_file(self):
        for fetch in (self.sources(final=PDF_URL.replace("December-19", "December-18")),
                      self.sources(final="https://example.invalid/same.pdf"),
                      self.sources(pdf=b"<html>not a PDF</html>")):
            with self.subTest(fetch=fetch), self.assertRaises(ValueError):
                stage.quarantine(DAY, self.target, fetch=fetch)
            self.assertFalse(self.target.exists())

    def test_untrusted_destination_is_refused_before_fetch(self):
        repo = self.root / "checkout"
        repo.mkdir(mode=0o700)
        (repo / ".git").write_text("worktree marker")
        public = self.root / "shared"
        public.mkdir()
        public.chmod(0o755)
        alias = self.root / "alias"
        alias.symlink_to(self.root, target_is_directory=True)
        self.target.symlink_to(self.root / "missing")
        fetch = Mock(side_effect=AssertionError("must fail before fetch"))
        cases = (repo / "x.quarantine.zip", public / "x.quarantine.zip", alias / "x.quarantine.zip",
                 self.target, self.root / "staging.zip", self.root / ".." / "x.quarantine.zip",
                 "//host/share/x.quarantine.zip", "X:/x.quarantine.zip", "relative.quarantine.zip")
        for path in cases:
            with self.subTest(path=path), self.assertRaises((ValueError, OSError)):
                stage.quarantine(DAY, path, fetch=fetch)
        fetch.assert_not_called()
        self.assertTrue(self.target.is_symlink())

    def test_file_created_during_fetch_is_not_replaced(self):
        def race(url, *, listing):
            if listing:
                return INDEX, stage.DA_PRICE_MONITORING_PAGE
            self.target.write_bytes(b"retain")
            return PDF, PDF_URL
        with self.assertRaises(FileExistsError):
            stage.quarantine(DAY, self.target, fetch=race)
        self.assertEqual(b"retain", self.target.read_bytes())


if __name__ == "__main__":
    unittest.main()
