"""Synthetic offline tests for paired raw capture inventory; service URLs are inert strings."""
import hashlib
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

TOOL = Path(__file__).resolve().parents[1] / "tools" / "audit_price_news_capture.py"
spec = importlib.util.spec_from_file_location("capture_audit", TOOL)
audit = importlib.util.module_from_spec(spec)
spec.loader.exec_module(audit)

T = "2026-01-15T01:00:"
DEAD = T + "55+08:00"
AS_OF = "2026-01-15T01:40:00+08:00"
PRICE = "https://www.da.gov.ph/price-monitoring/"
NEWS = "https://www.da.gov.ph/category/news/"
ARTICLE = "https://www.da.gov.ph/fixture-article/"
PDF = "https://www.da.gov.ph/wp-content/uploads/2026/01/Price-Monitoring-January-14-2026.pdf"
PUB = "2026-01-12T08:00:00+08:00"


def encoded(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True).encode("utf-8")


def hexdigest(data):
    return hashlib.sha256(data).hexdigest()


class Fixture:
    def __init__(self, base):
        self.base = base
        for d in ("news", "da"):
            (base / d).mkdir()
        self.files = {}
        common = dict(run_id="synthetic-local-capture", started_at=T + "00+08:00",
                      planned_issue_cutoff="2026-01-15T02:00:00+08:00", issued_at=None,
                      manila_date="2026-01-15")
        self.write("started.json", encoded({**common, "collector_sha256": "f" * 64}))
        listing = ('<article><h2>Daily Retail Price Range</h2><a href="' + PDF +
                   '">January 14, 2026</a></article>').encode()
        self.receipt("da", "listing", "html", PRICE, listing, "05")
        pdf = b"%PDF-FIXTURE-not-a-real-official-document"
        self.receipt("da", "report-001", "pdf", PDF, pdf, "20")
        cells = dict(pdf_sha256=hexdigest(pdf), pages=[{"page":1, "text":"example", "tables":[[["label","value"]]]}], model_row_status="unavailable",
                     parsed_at=T+"35+08:00")
        self.write("da/report-001.cells.json", encoded(cells))
        report = dict(receipt="report-001.receipt.json", cells="report-001.cells.json", page_count=1, raw_table_lines=1,
                      raw_status="captured", listing_report_date="2026-01-14", model_status="unavailable",
                      feature_ready_at=None)
        pages = []
        for n in range(1, 5):
            key = f"listing-{n:02d}"
            url = NEWS if n == 1 else NEWS + f"page/{n}/"
            html = ('<article><h1><a href="' + ARTICLE + '">Test</a></h1></article>').encode() if n < 3 else b"<main></main>"
            self.receipt("news", key, "html", url, html, "10")
            pages.append(dict(receipt=key+".receipt.json", status="captured", links=int(n < 3)))
        text = "Synthetic article text; not model evidence"
        html = (f'<link rel="canonical" href="{ARTICLE}"><meta property="article:published_time" content="{PUB}">'
                f'<article>{text}</article>').encode()
        self.receipt("news", "article-001", "html", ARTICLE, html, "25")
        side = dict(receipt="article-001.receipt.json", discovery_receipt="listing-01.receipt.json",
                    raw_status="captured", model_status="unavailable", feature_ready_at=None, canonical_url=ARTICLE,
                    article_id=ARTICLE, source_sha256=hexdigest(html), body_sha256=hexdigest(text.encode()),
                    observed_at=T+"25+08:00", ingested_at=T+"31+08:00", published_at=PUB, modified_at=None,
                    publisher_metadata={"article:published_time": PUB})
        self.write("news/article-001.article.json", encoded({**side, "body": text}))
        self.manifest = {**common, "scope": "local_raw_source_capture_only", "completed_at": DEAD,
                         "forecast_issue_id": None, "capture_slot": "scheduled", "late": False,
                         "file_sha256": self.files,
                         "da": dict(status="unavailable", listing_status="captured", listing_error=None,
                                    requested_report_dates=["2026-01-14"], listing_retail_links_detected=1, model_rows_available=0, reports=[report]),
                         "news": dict(status="unavailable", listing_pages=pages, model_events_available=0,
                                      coverage_limit=audit.CAP, articles=[{**side, "article": "article-001.article.json"}])}
        self.save()

    def write(self, name, data):
        (self.base / name).write_bytes(data)
        self.files[name] = hexdigest(data)

    def receipt(self, folder, key, suffix, url, data, second):
        h = hexdigest(data)
        fname = f"{key}-{h}.{suffix}"
        self.write(f"{folder}/{fname}", data)
        when = T + second + "+08:00"
        self.write(f"{folder}/{key}.receipt.json", encoded(dict(
            sha256=h, file=fname, bytes=len(data), requested_url=url, final_url=url, redirects=[],
            http_status=200, status="captured", request_started_at=when, observed_at=when, finished_at=when)))

    def save(self):
        (self.base/"manifest.json").write_bytes(encoded(self.manifest))

    def edit_file(self, name, **changes):
        obj = json.loads((self.base / name).read_bytes())
        self.write(name, encoded({**obj, **changes}))
        self.save()


class AuditTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.fx = Fixture(self.base)

    def run_cli(self, *args):
        proc = subprocess.run([sys.executable, "-IB", str(TOOL), "--capture", str(self.base),
                              "--as-of", AS_OF, *args], capture_output=True, text=True, check=False)
        self.assertEqual(proc.stderr, "")
        self.assertNotIn(str(self.base), proc.stdout)
        return proc.returncode, json.loads(proc.stdout)

    def rejected(self, reason):
        code, result = self.run_cli()
        self.assertEqual(code, 1)
        self.assertEqual(result, {"audit_status":"rejected","reason":reason,"issue_eligible":False})

    def test_cli_success_is_only_a_local_inventory(self):
        before = {p: p.read_bytes() for p in self.base.rglob("*") if p.is_file()}
        code, r = self.run_cli("--expected-manifest-sha256", hexdigest(before[self.base/"manifest.json"]))
        self.assertEqual(code, 0)
        self.assertFalse(r["issue_eligible"])
        self.assertEqual(r["inventory"]["article_versions_downloaded"], 1)  # appears on two pages
        self.assertEqual(r["inventory"]["report_dates_as_listed"], ["2026-01-14"])
        self.assertEqual(r["inventory"]["referenced_files"], len(self.fx.files))
        self.assertTrue(r["inventory"]["publisher_timestamps_partial"])
        self.assertEqual(r["source_authenticity"], "not_established")
        self.assertEqual(before, {p: p.read_bytes() for p in self.base.rglob("*") if p.is_file()})
        for forbidden in ("predictions", "features", "counts_7d", "actuals", "body", "title"):
            self.assertNotIn(forbidden, json.dumps(r))

    def test_manifest_and_payload_digest_tampering(self):
        self.assertEqual(self.run_cli("--expected-manifest-sha256", "0"*64)[1]["reason"], "manifest_digest_mismatch")
        pdf = next((self.base/"da").glob("*.pdf"))
        pdf.write_bytes(b"tampered")
        self.rejected("file_digest_or_reference_mismatch")

    def test_future_naive_and_other_day_are_not_an_as_of(self):
        for cutoff in (T+"54+08:00", "2026-01-16T01:40:00+08:00", "2026-01-15T01:40:00"):
            with self.subTest(cutoff=cutoff):
                self.assertEqual(self.run_cli("--as-of", cutoff)[0], 1)

    def test_cutoff_compares_exact_instants_across_offsets_and_fraction_spellings(self):
        self.fx.manifest["completed_at"] = T + "55.1+08:00"
        self.fx.save()
        for cutoff in (T + "55.100+08:00", "2026-01-14T17:00:55.100000000Z",
                       "2026-01-14T12:00:55.100000-05:00"):
            with self.subTest(cutoff=cutoff):
                code, result = self.run_cli("--as-of", cutoff)
                self.assertEqual(code, 0)
                self.assertFalse(result["issue_eligible"])
                self.assertEqual(result["capture_completed_at"], T + "55.100000+08:00")
        code, result = self.run_cli("--as-of", "2026-01-14T17:00:55.099999Z")
        self.assertEqual((code, result["reason"]), (1, "capture_not_available_at_cutoff"))

    def test_later_completion_is_never_truncated_to_cutoff(self):
        self.fx.manifest["completed_at"] = T + "55.0000009+08:00"
        self.fx.save()
        code, result = self.run_cli("--as-of", T + "55.0000000+08:00")
        self.assertEqual((code, result), (1, {"audit_status": "rejected",
                         "reason": "timestamp_precision_unsupported", "issue_eligible": False}))

    def test_invalid_offsets_or_unrepresentable_cutoff_fail_closed(self):
        for cutoff, reason in (
            ("2026-01-15T01:40:00+07:60", "invalid_timestamp"),
            ("2026-01-15T01:40:00-00:60", "invalid_timestamp"),
            ("2026-01-15T01:40:00+24:00", "invalid_timestamp"),
            ("2026-01-15T01:40:00+08:00:01", "invalid_timestamp"),
            ("2026-01-15T01:40:00.1234560000001Z", "timestamp_precision_unsupported"),
            ("2026-01-15T01:40:00", "timestamp_requires_offset"),
        ):
            with self.subTest(cutoff=cutoff):
                code, row = self.run_cli("--as-of", cutoff)
                self.assertEqual((code, row["reason"], row["issue_eligible"]), (1, reason, False))

    def test_rehashed_sidecar_timestamps_cannot_round_into_the_capture(self):
        self.fx.edit_file("da/report-001.cells.json", parsed_at=T + "55.000000001+08:00")
        self.rejected("timestamp_precision_unsupported")
        self.fx.edit_file("da/report-001.cells.json", parsed_at=T + "55.000000000+08:00")
        code, result = self.run_cli()
        self.assertEqual((code, result["issue_eligible"]), (0, False))

    def test_receipt_at_or_after_feature_cutoff(self):
        self.fx.edit_file("da/report-001.cells.json", parsed_at="2026-01-15T02:10:00+08:00")
        self.rejected("report_parse_binding_mismatch")

    def test_future_news_time_is_not_fixed_by_rehashing_sidecars(self):
        name = "news/article-001.article.json"
        future = "2026-01-16T00:10:00+08:00"
        row = self.fx.manifest["news"]["articles"][0]
        html = f'<link rel="canonical" href="{ARTICLE}"><meta property="article:published_time" content="{future}">'.encode()
        old = json.loads((self.base/"news/article-001.receipt.json").read_bytes())["file"]
        del self.fx.files["news/"+old]
        (self.base/"news"/old).unlink()
        self.fx.receipt("news", "article-001", "html", ARTICLE, html, "25")
        row.update(published_at=future, publisher_metadata={"article:published_time":future}, source_sha256=hexdigest(html))
        self.fx.edit_file(name, **{k:v for k,v in row.items() if k!="article"})
        self.rejected("article_timestamp_after_capture_or_mismatched")

    def test_inventory_cannot_assert_prices_ready(self):
        self.fx.manifest["da"]["model_rows_available"] = 1
        self.fx.save()
        self.rejected("unsupported_model_or_coverage_claim")

    def test_unknown_or_external_reference_rejected(self):
        r = self.fx.manifest["da"]["reports"][0]
        r["receipt"] = "../private.json"
        self.fx.save()
        self.rejected("incomplete_price_record")
        r["receipt"] = "report-001.receipt.json"
        self.fx.files["../private.json"] = "a"*64
        self.fx.save()
        self.rejected("unreferenced_inventory_entry")

    def test_pending_price_or_news_cannot_hide(self):
        self.fx.manifest["news"]["articles"].clear()
        self.fx.save()
        self.rejected("unreconciled_listed_articles")

    def test_news_listing_pagination_collapsed_to_first_page_is_rejected(self):
        # Each requested URL got a successful response but redirected to the same
        # page and returned the same article, as an archive can do past its last page.
        first = json.loads((self.base / "news/listing-01.receipt.json").read_bytes())
        html = (self.base / "news" / first["file"]).read_bytes()
        for n in range(2, 5):
            key = f"listing-{n:02d}"
            name = f"news/{key}.receipt.json"
            old = json.loads((self.base / name).read_bytes())
            del self.fx.files["news/" + old["file"]]
            self.fx.receipt("news", key, "html", NEWS + f"page/{n}/", html, "10")
            self.fx.manifest["news"]["listing_pages"][n-1]["links"] = 1
            self.fx.edit_file(name, redirects=[NEWS], final_url=NEWS)
        self.rejected("news_listing_page_identity_mismatch")

    def test_each_final_news_page_must_match_its_requested_position(self):
        # Still four *distinct* final URLs, but the two middle pages were swapped.
        for key, page in (("listing-02", 3), ("listing-03", 2)):
            dest = NEWS + f"page/{page}/"
            self.fx.edit_file(f"news/{key}.receipt.json", redirects=[dest], final_url=dest)
        self.rejected("news_listing_page_identity_mismatch")

    def test_unverified_news_listing_routes_are_not_assumed_equivalent(self):
        for dest in (NEWS + "page/20/", NEWS + "page/2/?paged=3",
                     NEWS + "page/2/#page-3", NEWS.replace("news/", "notices/") + "page/2/"):
            with self.subTest(dest=dest):
                self.fx.edit_file("news/listing-02.receipt.json", redirects=[dest], final_url=dest)
                self.rejected("news_listing_page_identity_mismatch")

    def test_same_page_redirect_accepts_official_host_and_slash_and_resolves_relative_links(self):
        # Page one and two may list the same article. The root-relative URL is on
        # the official host that *returned* the listing, not the original www host.
        html = b'<article><h1><a href="/fixture-article/">Test</a></h1></article>'
        for n in (1, 2):
            key = f"listing-{n:02d}"
            name = f"news/{key}.receipt.json"
            old = json.loads((self.base / name).read_bytes())
            del self.fx.files["news/" + old["file"]]
            requested = NEWS if n == 1 else NEWS + f"page/{n}/"
            dest = requested.replace("www.da.gov.ph", "da.gov.ph").removesuffix("/")
            self.fx.receipt("news", key, "html", requested, html, "10")
            self.fx.edit_file(name, redirects=[dest], final_url=dest)
        self.fx.edit_file("news/article-001.receipt.json",
                          requested_url=ARTICLE.replace("www.da.gov.ph", "da.gov.ph"),
                          redirects=[ARTICLE], final_url=ARTICLE)
        code, result = self.run_cli()
        self.assertEqual(code, 0)
        self.assertFalse(result["issue_eligible"])
        self.assertEqual(result["inventory"]["listing_pages_captured"], 4)
        self.assertEqual(result["inventory"]["article_versions_downloaded"], 1)
        self.assertEqual(result["archive_coverage"], "unknown_four_pages_only")

    def test_called_local_chronology_needs_discovery_first(self):
        self.fx.edit_file("news/article-001.receipt.json", request_started_at=T+"04+08:00")
        self.rejected("article_before_discovery")

    def test_cross_file_substitution(self):
        self.fx.edit_file("da/report-001.cells.json", pdf_sha256="e"*64)
        self.rejected("report_parse_binding_mismatch")

    def test_news_identity_has_to_match_captured_html(self):
        row = self.fx.manifest["news"]["articles"][0]
        row.update(canonical_url=NEWS, article_id=NEWS)
        self.fx.edit_file("news/article-001.article.json", canonical_url=NEWS, article_id=NEWS)
        self.rejected("article_source_metadata_mismatch")

    def test_missing_coverage_cannot_be_claimed(self):
        self.fx.manifest["news"]["coverage_limit"] = "complete"
        self.fx.save()
        self.rejected("unsupported_model_or_coverage_claim")

    def test_self_consistent_missing_newest_report_is_still_rejected(self):
        missing = PDF.replace("14-", "15-")
        listing = (f'<article><h2>Daily Retail Price Range</h2><a href="{PDF}">January 14, 2026</a>'
                   f'<a href="{missing}">January 15, 2026</a></article>').encode()
        old = json.loads((self.base/"da/listing.receipt.json").read_bytes())["file"]
        del self.fx.files["da/"+old]
        self.fx.receipt("da", "listing", "html", PRICE, listing, "05")
        self.fx.manifest["da"]["listing_retail_links_detected"] = 2
        self.fx.save()
        self.rejected("price_listing_date_selection_mismatch")

    def test_rehashed_sidecar_missing_page_or_table_row(self):
        self.fx.edit_file("da/report-001.cells.json", pages=[])
        self.rejected("price_page_inventory_mismatch")
        self.fx.edit_file("da/report-001.cells.json", pages=[{"page":1,"text":"","tables":[]}])
        self.rejected("price_table_inventory_mismatch")

    def test_price_scope_ends_at_next_peer_or_higher_heading(self):
        for next_heading in ("h1", "h2"):
            with self.subTest(next_heading=next_heading):
                other = PDF.replace("14-", "15-")
                html = (f'<article><h2>Daily Retail Price Range</h2><h3>January</h3>'
                        f'<a href="{PDF}">January 14, 2026</a><{next_heading}>Other Reports</{next_heading}>'
                        f'<a href="{other}">January 15, 2026</a></article>').encode()
                selected, pairs, count = audit.report_listing(html, audit.day("2026-01-15"))
                self.assertEqual([d.isoformat() for d in selected], ["2026-01-14"])
                self.assertEqual({u for _, u in pairs}, {PDF})
                self.assertEqual(count, 1)

    def test_actual_layout_with_peer_years_stops_at_unrelated_section(self):
        extra = PDF.replace("14-", "15-")
        html = (f'<article><h3>Daily Retail Price Range</h3><h3>2026</h3><a href="{PDF}">January 14, 2026</a>'
                f'<h3>2025</h3><h3>Monthly Wholesale</h3><h3>2026</h3>'
                f'<a href="{extra}">January 15, 2026</a></article>').encode()
        dates, pairs, count = audit.report_listing(html, audit.day("2026-01-15"))
        self.assertEqual((dates, pairs, count), ([audit.day("2026-01-14")], {(audit.day("2026-01-14"), PDF)}, 1))
        with self.assertRaisesRegex(audit.Rejected, "selected_report_year_heading_mismatch"):
            audit.report_listing(html.replace(b"<h3>2026</h3>", b"<h3>2025</h3>", 1), audit.day("2026-01-15"))

    def test_older_archived_table_anchors(self):
        another = PDF.replace("14-", "13-")
        raw = (f'<article><h3>Daily Retail Price Range</h3><h3>2026</h3><table><tr>'
               f'<td><a href="{PDF}">January 14, 2026<?a></td>'
               f'<td><a href="{another}">January 13, 2026<a></a></td></tr></table></article>').encode()
        dates, pairs, count = audit.report_listing(raw, audit.day("2026-01-15"))
        self.assertEqual([d.isoformat() for d in dates], ["2026-01-14", "2026-01-13"])
        self.assertEqual({u for _, u in pairs}, {PDF, another})
        self.assertEqual(count, 2)

    def test_null_run_id_cannot_validate_itself(self):
        self.fx.manifest["run_id"] = None
        self.fx.edit_file("started.json", run_id=None)
        self.rejected("start_receipt_mismatch")

    def test_unsupported_schema_and_missing_run(self):
        self.fx.manifest["schema_version"] = "new-unknown"
        self.fx.save()
        self.rejected("unsupported_capture_format")
        (self.base/"manifest.json").unlink()
        self.rejected("missing_or_invalid_capture_record")


if __name__ == "__main__":
    unittest.main()
