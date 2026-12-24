"""Offline cross-capture evidence tests; no URLs are navigated."""
import hashlib
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SIBLING = Path(__file__).resolve().with_name("test_capture_audit_cli.py")
spec = importlib.util.spec_from_file_location("capture_fixture", SIBLING)
base = importlib.util.module_from_spec(spec)
spec.loader.exec_module(base)
TOOL = SIBLING.parents[1] / "tools" / "audit_news_versions.py"
PUBLISHED = "2026-01-12T08:00:00+08:00"
MODIFIED = "2026-01-13T08:00:00+08:00"
CUTOFF = "2026-01-16T23:10:00+08:00"


class LedgerTests(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.root = Path(t.name)

    def fixture(self, name, *, run=None, source_mark="a", saved_body="extracted words", pub=PUBLISHED,
                mod=MODIFIED, canonical=base.ARTICLE, second="25"):
        path = self.root / name
        path.mkdir()
        f = base.Fixture(path)
        f.manifest["run_id"] = run or name
        f.edit_file("started.json", run_id=run or name)
        row = f.manifest["news"]["articles"][0]
        old = "news/article-001-" + row["source_sha256"] + ".html"
        del f.files[old]
        (path / old).unlink()
        metadata = {}
        tags = []
        for k, v in (("published", pub), ("modified", mod)):
            if v is not None:
                metadata["article:" + k + "_time"] = v
                tags.append(f'<meta property="article:{k}_time" content="{v}">')
        html = (f'<link rel="canonical" href="{canonical}">' + "".join(tags) +
                f'<article>stable HTML text</article><!--{source_mark}-->').encode()
        f.receipt("news", "article-001", "html", base.ARTICLE, html, second)
        row.update(source_sha256=base.hexdigest(html), body_sha256=base.hexdigest(saved_body.encode()),
                   canonical_url=canonical, article_id=canonical, publisher_metadata=metadata,
                   published_at=pub, modified_at=mod, observed_at=base.T + second + "+08:00",
                   ingested_at=base.T + "40+08:00")
        f.write("news/article-001.article.json", base.encoded({**{k: v for k, v in row.items() if k != "article"},
                                                            "body": saved_body}))
        f.save()
        return path, base.hexdigest((path / "manifest.json").read_bytes())

    def cli(self, *items, cutoff=CUTOFF):
        args = [sys.executable, "-IB", str(TOOL), "--as-of", cutoff]
        for path, sha in items:
            args.extend(("--capture", str(path), sha))
        p = subprocess.run(args, capture_output=True, text=True)
        self.assertEqual(p.stderr, "")
        self.assertNotIn(str(self.root), p.stdout)
        return p.returncode, json.loads(p.stdout), p.stdout

    def test_stable_saved_body_never_merges_raw_observations_or_sets_availability(self):
        a = self.fixture("aaa", second="24")
        b = self.fixture("bbb", source_mark="b", second="26")
        before = {p: hashlib.sha256(p.read_bytes()).digest() for p in self.root.rglob("*") if p.is_file()}
        rc, o, out = self.cli(a, b)
        self.assertEqual(rc, 0)
        self.assertEqual(out, self.cli(b, a)[2])
        self.assertEqual(o["inventory"], {"input_observations": 2, "exact_canonical_identities": 1,
                                          "identities_observed_multiple_times": 1})
        article, = o["articles"]
        self.assertEqual([x["run_id"] for x in article["observations"]], ["aaa", "bbb"])
        self.assertEqual((article["distinct_raw_html_hashes"], article["distinct_saved_body_hashes"]), (2, 1))
        self.assertIn("same_saved_body_across_different_raw_html", article["review_flags"])
        self.assertIn("publisher_reports_modification_after_publication", article["review_flags"])
        self.assertTrue(article["first_observed_within_inputs_utc"].endswith("17:00:24.000000+00:00"))
        self.assertTrue(article["last_observed_within_inputs_utc"].endswith("17:00:26.000000+00:00"))
        for row in article["observations"]:
            self.assertIn(row["manifest_sha256"], [a[1], b[1]])
            self.assertEqual(row["publisher_published_at"], PUBLISHED)
            self.assertEqual(row["receipt"], "news/article-001.receipt.json")
        self.assertFalse(o["issue_eligible"])
        self.assertEqual((o["revision_history"], o["archive_coverage"], o["feature_availability"]),
                         ("not_established", "unknown", "not_established"))
        for key in ('"features"', '"predictions"', '"body"', '"title"', 'counts_7d', 'extracted words'):
            self.assertNotIn(key, out)
        self.assertEqual(before, {p: hashlib.sha256(p.read_bytes()).digest() for p in self.root.rglob("*") if p.is_file()})

    def test_equal_source_different_extraction_and_tied_times_are_explicit(self):
        a = self.fixture("aa")
        b = self.fixture("bb", saved_body="different saved extraction")
        _, o, _ = self.cli(a, b)
        art, = o["articles"]
        self.assertEqual((art["distinct_raw_html_hashes"], art["distinct_saved_body_hashes"]), (1, 2))
        flags = set(art["review_flags"])
        self.assertIn("different_saved_bodies_for_identical_raw_html", flags)
        self.assertIn("same_observation_instant_different_raw_or_extraction", flags)
        self.assertNotIn("multiple_raw_html_hashes", flags)
        self.assertEqual(art["first_observed_within_inputs_utc"], art["last_observed_within_inputs_utc"])

    def test_preserve_even_identical_reobservations_and_normalize_instant_only_for_comparison(self):
        a = self.fixture("a")
        b = self.fixture("b")
        c = self.fixture("c", pub="2026-01-12T00:00:00Z", mod="2026-01-13T00:00:00+00:00")
        _, o, _ = self.cli(a, b, c)
        art, = o["articles"]
        self.assertEqual(len(art["observations"]), 3)
        self.assertNotIn("conflicting_publication_instants", art["review_flags"])
        self.assertNotIn("multiple_reported_modification_instants", art["review_flags"])
        self.assertTrue(any(x["publisher_published_at"].endswith("Z") for x in art["observations"]))

    def test_missing_conflicting_and_changing_publisher_claims_are_not_ready_times(self):
        a = self.fixture("a", pub=None, mod=None)
        b = self.fixture("b")
        c = self.fixture("c", pub="2026-01-11T08:00:00+08:00", mod="2026-01-14T08:00:00+08:00")
        _, o, _ = self.cli(a, b, c)
        art, = o["articles"]
        self.assertTrue({"publisher_published_at_missing", "publisher_modified_at_missing", "conflicting_publication_instants",
                         "multiple_reported_modification_instants"}.issubset(art["review_flags"]))
        self.assertTrue(any(x["publisher_published_at"] is None for x in art["observations"]))
        self.assertFalse(o["issue_eligible"])

    def test_shared_requested_url_different_canonical_is_flagged_not_collapsed(self):
        a = self.fixture("a")
        b = self.fixture("b", canonical="https://da.gov.ph/old-or-new/")
        _, o, _ = self.cli(a, b)
        self.assertEqual(o["inventory"]["exact_canonical_identities"], 2)
        self.assertTrue(all("observed_url_associated_with_multiple_exact_canonicals" in a["review_flags"]
                            for a in o["articles"]))

    def test_bad_or_future_inputs_never_generate_partial_output(self):
        a = self.fixture("a")
        b = self.fixture("b", run="a", source_mark="x")
        badsha = (b[0], "0" * 64)
        corrupt = self.fixture("corrupt")
        next((corrupt[0] / "news").glob("article-001-*.html")).write_bytes(b"changed")
        signed = self.fixture("query", canonical=base.ARTICLE+"?nonpublic=test")
        for items, cutoff, reason in [([a, a], CUTOFF, "duplicate_manifest"), ([a, b], CUTOFF, "duplicate_run_id"),
                                      ([a, badsha], CUTOFF, "manifest_digest_mismatch"),
                                      ([a, corrupt], CUTOFF, "file_digest_or_reference_mismatch"),
                                      ([a], base.T+"54.999999+08:00", "capture_not_available_at_cutoff"),
                                      ([a, signed], CUTOFF, "unsupported_article_url"),
                                      ([a] * 9, CUTOFF, "capture_count_out_of_bounds")]:
            with self.subTest(reason=reason):
                rc, o, out = self.cli(*items, cutoff=cutoff)
                self.assertEqual(rc, 1)
                self.assertEqual(o["status"], "rejected")
                self.assertEqual(o["reason"], reason)
                self.assertFalse(o["issue_eligible"])
                self.assertNotIn("articles", o)
                self.assertNotIn("nonpublic", out)


if __name__ == "__main__":
    unittest.main()
