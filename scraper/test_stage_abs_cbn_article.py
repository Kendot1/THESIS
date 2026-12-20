"""Offline fixtures only: no publisher request, database or forecast."""
import io
import json
import os
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, patch
from zipfile import ZipFile

from scraper import stage_abs_cbn_article as stage

URL = "https://www.abs-cbn.com/news/business/2026/12/19/synthetic-fixture-1301"
META = '<meta property="article:published_time" content="2026-12-19T13:01:00+08:00">'
DATE = "2026-12-21T00:20:00+00:00"


def markup(canonical=URL, extra=META):
    return (f'<!DOCTYPE html><html><head><link rel="canonical" href="{canonical}">{extra}</head>'
            '<body><p>Fixture price: ₱42</p></body></html>').encode()


posix_capture = unittest.skipUnless(os.name == "posix", "Explicit collection is supported only on POSIX")


class Cases(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.output = Path(self.tmp.name, "capture.zip")
        # This guard applies to every test; the network fixture below injects an in-memory response.
        net = patch("socket.socket.connect", side_effect=AssertionError("Network is disabled in these tests"))
        net.start()
        self.addCleanup(net.stop)

    def get(self, body, **headers):
        response = MagicMock()
        response.status = 200
        meta = {"Content-Type": "text/html; charset=utf-8", **headers}
        response.getheader.side_effect = lambda key, default=None: meta.get(key, default)
        response.read1.side_effect = io.BytesIO(body).read1
        owner = patch.object(stage, "HTTPSConnection")
        conn_type = owner.start()
        self.addCleanup(owner.stop)
        conn = conn_type.return_value
        conn.getresponse.return_value = response
        return conn_type, conn, response

    def test_public_cli_defaults_to_no_network_or_writes(self):
        with patch.object(stage, "_get", side_effect=AssertionError), redirect_stdout(io.StringIO()) as out:
            self.assertEqual(0, stage.main(["--url", URL, "--output", str(self.output)]))
        self.assertEqual("plan_only", json.loads(out.getvalue())["status"])
        self.assertFalse(self.output.exists())

    def test_exact_permalink_only(self):
        for value in [URL.replace("https:", "http:"), URL.replace("www.", "other."),
                      URL.replace("www.", "name@www."), URL.replace(".com/", ".com:443/"),
                      URL.replace("/19/", "/41/"), URL+"?", URL+"#foo", URL+"?utm=1",
                      URL.replace("/news/", "/lifestyle/"), URL.replace("/news/", "/../news/"),
                      URL+"%2F", URL+"\n", URL.replace(".com/", ".com.example/")]:
            with self.subTest(value=value), self.assertRaises(ValueError):
                stage.article_path(value)

    @posix_capture
    def test_cli_captures_exact_bytes_once_and_exposes_no_review_claim(self):
        body = markup()
        conn_type, conn, _ = self.get(body, **{"Content-Length": str(len(body))})
        with patch.object(stage, "datetime", wraps=datetime) as clk, redirect_stdout(io.StringIO()):
            clk.now.return_value = datetime.fromisoformat(DATE)
            self.assertEqual(0, stage.main(["--collect", "--url", URL, "--output", str(self.output)]))
            clk.now.assert_called_once_with(timezone.utc)
        conn_type.assert_called_once_with("www.abs-cbn.com", timeout=stage.SOCKET_SECONDS)
        args, kwargs = conn.request.call_args
        self.assertEqual(("GET", stage.article_path(URL)), args)
        self.assertEqual({"Accept", "Accept-Encoding", "User-Agent"}, set(kwargs["headers"]))
        conn.close.assert_called_once()
        with ZipFile(self.output) as z:
            self.assertEqual({"publisher-body.bin", "receipt.json"}, set(z.namelist()))
            self.assertEqual(body, z.read("publisher-body.bin"))
            receipt = json.loads(z.read("receipt.json"))
        self.assertEqual((len(body), sha256(body).hexdigest(), DATE),
                         (receipt["source_bytes"], receipt["source_content_sha256"], receipt["captured_at"]))
        self.assertEqual(URL, receipt["canonical_url"])
        self.assertEqual("2026-12-19T13:01:00+08:00", receipt["publication_hints_unreviewed"]["published_at"])
        self.assertIs(receipt["availability_verified"], False)
        self.assertIsNone(receipt["reviewed_at"])
        self.assertEqual([], receipt["mapped_series"])
        if os.name == "posix":
            self.assertEqual(0, self.output.stat().st_mode & 0o077)

    def test_all_redirects_declined_without_a_followup_request(self):
        _, conn, resp = self.get(b"", Location=URL)
        resp.status = 302
        with self.assertRaisesRegex(ValueError, "redirects"):
            stage._get(URL)
        self.assertEqual(1, conn.request.call_count)
        conn.close.assert_called_once()
        self.assertFalse(self.output.exists())

    def test_resource_limits_and_framing(self):
        for body, headers in [(b"12345", {}), (b"", {}), (b"1", {"Content-Length": "4"}),
                              (b"12345", {"Content-Length": "5"}),
                              (b"1", {"Content-Length": "1,1"}), (b"1", {"Content-Encoding": "gzip"}),
                              (b"x", {"Content-Type": "application/json"}),
                              (b"x", {"Transfer-Encoding": "chunked", "Content-Length": "1"})]:
            with self.subTest(headers=headers), patch.object(stage, "MAX_BYTES", 4):
                self.get(body, **headers)
                with self.assertRaises(ValueError):
                    stage._get(URL)
                self.assertFalse(self.output.exists())

    def test_read_deadline(self):
        _, conn, _ = self.get(markup())
        with patch.object(stage.time, "monotonic", side_effect=[1, 1 + stage.BODY_SECONDS]), self.assertRaises(TimeoutError):
            stage._get(URL)
        conn.close.assert_called_once()
        self.assertFalse(self.output.exists())

    @posix_capture
    def test_identity_must_be_unique_and_match_exact_url(self):
        for body in [markup(URL+"-other"), markup(extra=f'<link rel="canonical" href="{URL}">'),
                     b"<html><body>Login or verification</body></html>",
                     markup().replace(b'<head>', b'<body>').replace(b'</head>', b'</body>')]:
            with self.subTest(body=body), patch.object(stage, "_get", return_value=(body, DATE)):
                with self.assertRaisesRegex(ValueError, "canonical|head"):
                    stage.capture(URL, self.output)
                self.assertFalse(self.output.exists())

    @posix_capture
    def test_mismatched_metadata_is_quarantined_for_review(self):
        conflict = META + '<script type="application/ld+json">{"datePublished":"2026-12-20T01:00:00Z"}</script>'
        with patch.object(stage, "_get", return_value=(markup(extra=conflict), DATE)):
            receipt = stage.capture(URL, self.output)
        hints = receipt["publication_hints_unreviewed"]
        self.assertTrue(hints["publication_conflict"])
        self.assertIsNone(hints["published_at"])
        self.assertFalse(receipt["availability_verified"])

    @posix_capture
    def test_url_date_is_never_substituted_for_publisher_metadata(self):
        with patch.object(stage, "_get", return_value=(markup(extra=""), DATE)):
            hints = stage.capture(URL, self.output)["publication_hints_unreviewed"]
        self.assertEqual("unknown", hints["publication_precision"])
        self.assertIsNone(hints["published_date"])

    @posix_capture
    def test_refuses_existing_output_before_contact(self):
        self.output.write_bytes(b"keep")
        with patch.object(stage, "_get", side_effect=AssertionError), redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            stage.main(["--collect", "--url", URL, "--output", str(self.output)])
        self.assertEqual(b"keep", self.output.read_bytes())

    @posix_capture
    def test_refuses_git_worktree_output_before_contact(self):
        (self.output.parent / ".git").mkdir()
        with patch.object(stage, "_get", side_effect=AssertionError), self.assertRaisesRegex(ValueError, "Git worktrees"):
            stage.capture(URL, self.output)
        self.assertFalse(self.output.exists())

    @posix_capture
    def test_refuses_linked_parent_before_contact(self):
        parent = self.output.parent / "alias"
        try:
            parent.symlink_to(self.output.parent, target_is_directory=True)
        except OSError as err:
            self.skipTest(f"Directory symlink unavailable: {err}")
        with patch.object(stage, "_get", side_effect=AssertionError), self.assertRaisesRegex(ValueError, "Linked"):
            stage.capture(URL, parent/"article.zip")
        self.assertFalse((self.output.parent/"article.zip").exists())


    def test_windows_collection_stops_before_constructing_or_probing_any_path(self):
        # A drive letter can be backed by a network mapping. All explicit collection
        # on Windows stops before lstat, resolve, drive queries, path conversion or GET.
        class Uninspectable:
            def __fspath__(self):
                raise AssertionError("attempted path inspection")
        with patch.object(stage.os, "name", "nt"), patch.object(stage, "Path", side_effect=AssertionError), \
                patch.object(stage, "_get", side_effect=AssertionError):
            for dest in [Uninspectable(), r"X:\local-or-mapped\foo.zip", r"\\srv\share\foo.zip",
                         r"\\?\UNC\srv\share\foo.zip", r"\\.\C:\foo.zip", r"C:\foo.zip:bar"]:
                with self.subTest(dest=dest), self.assertRaisesRegex(ValueError, "only on POSIX"):
                    stage.capture(URL, dest)

    def test_windows_offline_plan_remains_usable_without_probing_paths(self):
        with patch.object(stage.os, "name", "nt"), patch.object(stage, "_new_output", side_effect=AssertionError), \
                patch.object(stage, "_get", side_effect=AssertionError), redirect_stdout(io.StringIO()) as output:
            self.assertEqual(0, stage.main(["--url", URL, "--output", r"\\example.invalid\share\foo.zip"]))
        self.assertEqual((0, 0), tuple(json.loads(output.getvalue())[k] for k in ("network_requests", "writes")))

    @posix_capture
    def test_windows_and_network_path_syntax_refused_before_filesystem(self):
        with patch.object(stage, "Path", side_effect=AssertionError), patch.object(stage, "_get", side_effect=AssertionError):
            for dest in ["//example.invalid/share/out.zip", "test.zip:ads", r"C:\folder\foo.zip",
                         r"\\?\GLOBALROOT\folder\foo.zip", r"\\.\device\foo.zip", r"\\example.invalid\share\foo.zip"]:
                with self.subTest(dest=dest), self.assertRaisesRegex(ValueError, "local POSIX path"):
                    stage.capture(URL, dest)

    @posix_capture
    def test_invalid_head_reopen_placement_and_incomplete_markup_refused(self):
        link = f'<link rel="canonical" href="{URL}">'
        for html in [f"<html><body><head>{link}</head></body></html>",
                     f"<html><head></head><body></body><head>{link}</head></html>",
                     f"<html><head></head><body><template><head>{link}</head></template></body></html>",
                     f"<html><head><div></div>{link}</head><body></body></html>",
                     f"<html><head>{link}<body></body></html>",
                     f"<html><head>nonwhite{link}</head><body></body></html>",
                     f"<html><head><template/>{link}</head><body></body></html>",
                     f"<html><head>{link}</head><body>",
                     f"<html><head>{link}</head></html>",
                     f"<html><head>{link}</head><body></body></html><html></html>"]:
            with self.subTest(html=html), patch.object(stage, "_get", return_value=(html.encode(), DATE)), \
                    self.assertRaisesRegex(ValueError, "head"):
                stage.capture(URL, self.output)
            self.assertFalse(self.output.exists())

    @posix_capture
    def test_inert_and_body_canonicals_never_authorize_an_article(self):
        link = f'<link rel="canonical" href="{URL}">'
        for hidden in [f"<template>{link}</template>", f"<noscript>{link}</noscript>",
                       f"<script>{link}</script>", f"<style>{link}</style>", f"<!--{link}-->"]:
            html = f"<html><head>{hidden}</head><body>{link}</body></html>".encode()
            with self.subTest(hidden=hidden), patch.object(stage, "_get", return_value=(html, DATE)), \
                    self.assertRaisesRegex(ValueError, "canonical"):
                stage.capture(URL, self.output)
            self.assertFalse(self.output.exists())

    @posix_capture
    def test_valid_canonical_ignores_inert_duplicates_and_inert_time_hints(self):
        inert = f'<link rel="canonical" href="{URL}-bad">{META}'
        extra = f"<template>{inert}</template><noscript>{inert}</noscript>"
        with patch.object(stage, "_get", return_value=(markup(extra=extra), DATE)):
            result = stage.capture(URL, self.output)
        self.assertEqual(URL, result["canonical_url"])
        self.assertEqual("unknown", result["publication_hints_unreviewed"]["publication_precision"])

    @posix_capture
    def test_date_only_conflict_across_sources_fails_closed_without_changing_legacy(self):
        other = '<script type="application/ld+json">{"datePublished":"2026-12-20"}</script>'
        extra = '<meta property="article:published_time" content="2026-12-19">' + other
        with patch.object(stage, "_get", return_value=(markup(extra=extra), DATE)):
            result = stage.capture(URL, self.output)
        hints = result["publication_hints_unreviewed"]
        self.assertTrue(hints["publication_conflict"])
        self.assertIsNone(hints["published_at"])
        self.assertIsNone(hints["published_date"])
        self.assertFalse(result["availability_verified"])
        self.assertEqual("2026-12-19", stage.publication_metadata(None, extra, None)["published_date"])

    @posix_capture
    def test_duplicate_json_fields_and_disagreeing_exact_date_hints(self):
        for extra in ['<script type="application/ld+json">'
                      '{"datePublished":"2026-12-19","datePublished":"2026-12-20"}</script>',
                      META + '<meta property="article:published_time" content="2026-12-20">']:
            head = stage._Head()
            head.feed(markup(extra=extra).decode()); head.close()
            hints = stage._publisher_hints(head.stamps)
            self.assertEqual((None, None, True), (hints["published_at"], hints["published_date"],
                                                  hints["publication_conflict"]))

    def test_unknown_source_local_offset_never_becomes_a_known_publication_hint(self):
        for raw, kind in [("2026-12-19T13:01:00-00:00", "meta"),
                          ("Fri, 19 Dec 2025 13:01:00 -0000", "json")]:
            marker = (f'<meta property="article:published_time" content="{raw}">' if kind == "meta" else
                      '<script type="application/ld+json">' + json.dumps({"datePublished": raw}) + '</script>')
            for extra in [marker, META + marker]:
                with self.subTest(raw=raw, extra=extra):
                    head = stage._Head()
                    html = markup(extra=extra).decode()
                    head.feed(html); head.close()
                    self.assertIn(raw, html)
                    hints = stage._publisher_hints(head.stamps)
                    self.assertEqual(("unknown", None, None), (hints["publication_precision"],
                                                               hints["published_at"], hints["published_date"]))

    def test_known_utc_and_actual_negative_offsets_are_not_quarantined(self):
        for suffix in ("Z", "+00:00", "-00:01", "-08:00"):
            raw = "2026-12-19T13:01:00" + suffix
            with self.subTest(suffix=suffix):
                hints = stage._publisher_hints([("json_ld_date_published", raw)])
                self.assertEqual("timestamp", hints["publication_precision"])
                self.assertEqual(datetime.fromisoformat(raw.replace("Z", "+00:00")),
                                 datetime.fromisoformat(hints["published_at"]))

    def test_consistent_coarse_and_offset_metadata_keeps_precision(self):
        hints = stage._publisher_hints([("article_published_meta", "2026-12-19T17:01:00+00:00"),
                                        ("json_ld_date_published", "2026-12-20")])
        self.assertEqual("timestamp", hints["publication_precision"])
        self.assertNotIn("publication_conflict", hints)


if __name__ == "__main__":
    unittest.main()
