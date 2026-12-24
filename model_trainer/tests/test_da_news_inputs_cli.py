"""Offline end-to-end tests of the candidate review command, using synthetic receipts only."""
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve()
spec = importlib.util.spec_from_file_location("paired_fixture", HERE.with_name("test_capture_audit_cli.py"))
fx = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fx)
TOOL = HERE.parents[1] / "tools" / "review_da_news_inputs.py"
GOOD = "https://www.da.gov.ph/farmers-and-price-monitoring-in-markets/"
INDEX = fx.PRICE
REQUEST = "foodcast.da_news_source_candidates.v1"


class AdmissionTests(unittest.TestCase):
    def capture(self, urls, redirects=None, canonical=None, runid="review-1"):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        root = Path(t.name)
        f = fx.Fixture(root)
        original = f.manifest["news"]["articles"][0]
        old = "news/article-001-" + original["source_sha256"] + ".html"
        del f.files[old]
        (root / old).unlink()
        f.manifest["run_id"] = runid
        f.edit_file("started.json", run_id=runid)
        for n in (1, 2):
            key = f"listing-{n:02d}"
            name = f"news/{key}.receipt.json"
            old = "news/" + json.loads((root / name).read_bytes())["file"]
            del f.files[old]
            (root / old).unlink()
            html = "".join(f'<article><h1><a href="{u}">Synthetic</a></h1></article>' for u in urls).encode()
            f.receipt("news", key, "html", fx.NEWS if n == 1 else fx.NEWS+"page/2/", html, "10")
            f.manifest["news"]["listing_pages"][n-1]["links"] = len(urls)
        rows = []
        for n, url in enumerate(urls, 1):
            key = f"article-{n:03d}"
            identity = (canonical or {}).get(n, url)
            text = "synthetic text, not authentic news " + str(n)
            raw = (f'<link rel="canonical" href="{identity}"><meta property="article:published_time" '
                   f'content="{fx.PUB}"><article>{text}</article>').encode()
            f.receipt("news", key, "html", url, raw, "25")
            hops = (redirects or {}).get(n)
            if hops:
                f.edit_file(f"news/{key}.receipt.json", redirects=hops, final_url=hops[-1])
            row = {**original, "receipt": key+".receipt.json", "article": key+".article.json", "article_id": identity,
                   "canonical_url": identity, "source_sha256": fx.hexdigest(raw),
                   "body_sha256": fx.hexdigest(text.encode())}
            f.write("news/"+row["article"], fx.encoded({**{k:v for k,v in row.items() if k != "article"},
                                                       "body": text}))
            rows.append(row)
        f.manifest["news"]["articles"] = rows
        f.save()
        pin = fx.hexdigest((root / "manifest.json").read_bytes())
        records = [{"manifest_sha256": pin, "receipt": "news/"+r["receipt"], "canonical_url": r["canonical_url"],
                    "raw_html_sha256": r["source_sha256"], "saved_extracted_body_sha256": r["body_sha256"]}
                   for r in rows]
        return (root, pin), records

    def run_tool(self, captures, candidates, cutoff=fx.AS_OF, data=None):
        raw = data if data is not None else fx.encoded({"schema": REQUEST, "candidates": candidates})
        args = [sys.executable, "-IB", str(TOOL), "--as-of", cutoff]
        for root, pin in captures:
            args.extend(("--capture", str(root), pin))
        p = subprocess.run(args, input=raw, capture_output=True, check=False)
        self.assertEqual(p.stderr, b"")
        for root, _ in captures:
            self.assertNotIn(str(root).encode(), p.stdout)
        return p.returncode, json.loads(p.stdout), p.stdout

    def rejected(self, captures, candidates, reason=None, **kwargs):
        code, report, raw = self.run_tool(captures, candidates, **kwargs)
        self.assertEqual(code, 1)
        self.assertEqual(set(report), {"schema", "status", "reason", "issue_eligible"})
        self.assertEqual(report["status"], "rejected")
        self.assertFalse(report["issue_eligible"])
        self.assertNotIn(b'"observations"', raw)
        if reason:
            self.assertEqual(report["reason"], reason)

    def test_valid_price_related_article_is_not_the_index_and_does_not_create_features(self):
        cap, rows = self.capture([GOOD, fx.ARTICLE])
        files = lambda: {p: p.read_bytes() for p in cap[0].rglob("*") if p.is_file()}
        before = files()
        code, report, raw = self.run_tool([cap], rows)
        self.assertEqual(code, 0)
        self.assertEqual(report["status"], "source_observations_matched")
        self.assertEqual([r["canonical_url"] for r in report["observations"]], [GOOD, fx.ARTICLE])
        for candidate, observed in zip(rows, report["observations"]):
            self.assertTrue(candidate.items() <= observed.items())
            self.assertEqual(observed["observed_at"], fx.T+"25+08:00")
            self.assertEqual(observed["ingested_at"], fx.T+"31+08:00")
            self.assertEqual(observed["publisher_published_at"], fx.PUB)
            self.assertIsNone(observed["publisher_modified_at"])
        self.assertEqual(report["feature_availability"], "not_established")
        self.assertEqual(report["archive_coverage"], "unknown")
        self.assertFalse(report["issue_eligible"])
        for v in (b"synthetic text", b'"features"', b'"predictions"', b'"title"', b'"body"', b'counts_7d'):
            self.assertNotIn(v, raw)
        self.assertEqual(raw, self.run_tool([cap], rows[::-1])[2])
        self.assertEqual(before, files())

    def test_fully_bound_price_index_rejects_an_entire_mixed_batch_in_either_order(self):
        cap, rows = self.capture([GOOD, INDEX])
        # Not a bad pin or an unobserved URL: the broader historical inventory legitimately records both.
        summary = fx.audit.audit(cap[0], fx.AS_OF, cap[1])
        self.assertEqual(summary["inventory"]["article_versions_downloaded"], 2)
        self.assertEqual(self.run_tool([cap], rows[:1])[0], 0)
        for batch in (rows[1:], rows, rows[::-1]):
            self.rejected([cap], batch, "not_article_route")

    def test_same_index_without_slash_on_official_alias_still_rejects(self):
        cap, rows = self.capture(["https://da.gov.ph/price-monitoring"])
        self.rejected([cap], rows, "not_article_route")

    def test_known_index_does_not_become_news_with_case_or_encoded_spelling(self):
        for path in ("Price-Monitoring/", "%70rice-monitoring/", "category/news/page/2/", "wp-content/uploads/image.jpg"):
            with self.subTest(path=path):
                cap, rows = self.capture(["https://da.gov.ph/"+path])
                self.rejected([cap], rows, "not_article_route")

    def test_intermediate_page_fails_even_if_final_article_is_valid(self):
        cap, rows = self.capture([GOOD], {1: [INDEX, GOOD]})
        self.rejected([cap], rows, "not_article_route")
        cap, rows = self.capture([GOOD], {1: [fx.ARTICLE, GOOD]})
        self.rejected([cap], rows, "article_route_mismatch")

    def test_known_host_lookalikes_and_content_from_other_hosts_fail(self):
        for hop in ("https://da.gov.ph.example.invalid/mismatched/", "https://other.invalid/"):
            cap, rows = self.capture([GOOD], {1: [hop, GOOD]})
            self.rejected([cap], rows, "source_url_mismatch")

    def test_official_hostname_and_single_trailing_slash_route_preserves_exact_observations(self):
        end = GOOD.replace("www.", "").rstrip("/")
        cap, rows = self.capture([GOOD], {1: [end]}, {1: end})
        code, r, _ = self.run_tool([cap], rows)
        self.assertEqual(code, 0)
        self.assertEqual(r["observations"][0]["requested_url"], GOOD)
        self.assertEqual(r["observations"][0]["final_url"], end)

    def test_receipt_and_digests_must_match_one_exact_observation(self):
        cap, rows = self.capture([GOOD, fx.ARTICLE])
        for k, v in (("raw_html_sha256", rows[1]["raw_html_sha256"]),
                     ("saved_extracted_body_sha256", rows[1]["saved_extracted_body_sha256"]),
                     ("canonical_url", fx.ARTICLE), ("receipt", "news/article-099.receipt.json"),
                     ("manifest_sha256", "0"*64)):
            with self.subTest(key=k):
                changed = dict(rows[0], **{k:v})
                self.rejected([cap], [rows[1], changed], "candidate_evidence_mismatch")

    def test_data_cannot_be_proposed_prior_to_capture_completion(self):
        cap, rows = self.capture([GOOD])
        self.rejected([cap], rows, "capture_not_available_at_cutoff", cutoff=fx.T+"54.999999+08:00")
        self.assertEqual(self.run_tool([cap], rows, cutoff="2026-01-14T17:00:55Z")[0], 0)

    def test_duplicate_inputs_tampering_and_untrusted_source_labels_fail_closed(self):
        cap, rows = self.capture([GOOD])
        self.rejected([cap], rows+rows, "duplicate_candidate_receipt")
        self.rejected([cap], [dict(rows[0], publisher="Department of Agriculture")], "invalid_candidate_record")
        self.rejected([cap], [dict(rows[0], canonical_url="https://other.invalid/test")], "unsupported_article_url")
        self.rejected([cap], [dict(rows[0], canonical_url=GOOD+"?tracking=1")], "unsupported_article_url")
        self.rejected([cap], [], "invalid_candidate_batch")
        self.rejected([(cap[0], "f"*64)], rows, "manifest_digest_mismatch")
        self.rejected([cap], rows, "duplicate_json_key", data=b'{"schema":1,"schema":2}')
        self.rejected([cap], rows, "candidate_batch_too_large", data=b" "*(1024*1024+1))
        next((cap[0]/"news").glob("article-001-*.html")).write_bytes(b"changed source")
        self.rejected([cap], rows, "file_digest_or_reference_mismatch")

    def test_canonical_alone_does_not_admit_another_requested_article_route(self):
        cap, rows = self.capture([GOOD], canonical={1: fx.ARTICLE})
        self.rejected([cap], rows, "article_route_mismatch")

    def test_multiple_runs_with_same_canonical_retain_separate_receipts(self):
        a, rows1 = self.capture([GOOD], runid="a")
        b, rows2 = self.capture([GOOD], runid="b")
        code, r, _ = self.run_tool([a, b], rows1+rows2)
        self.assertEqual(code, 0)
        self.assertEqual({x["manifest_sha256"] for x in r["observations"]}, {a[1], b[1]})
        self.rejected([a, a], rows1, "duplicate_manifest")


if __name__ == "__main__":
    unittest.main()
