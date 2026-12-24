"""Match proposed DA news observations against pinned local evidence; never build a model input."""
from __future__ import annotations

import argparse
import importlib.util
import json
from pathlib import Path
import re
import sys
from urllib.parse import unquote, urlsplit


def _sibling(name):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


versions = _sibling("audit_news_versions")
audit = versions._base  # Use the exact same reader, instant rules and rejection type.
SCHEMA = "foodcast.da_news_source_review.v1"
REQUEST_SCHEMA = "foodcast.da_news_source_candidates.v1"
MAX_INPUT = 1024 * 1024
MAX_CANDIDATES = 1024
KEYS = {"manifest_sha256", "receipt", "canonical_url", "raw_html_sha256", "saved_extracted_body_sha256"}
RECEIPT = re.compile(r"news/article-[0-9]{3}\.receipt\.json")
PRICE_INDEX = urlsplit(audit.PRICE).path.rstrip("/").casefold()


def article_path(url):
    """Only a route comparison. Do not rewrite the stored URL or treat it as a release-ready article."""
    versions.safe_article_url(url)
    parts = urlsplit(url)
    path = parts.path
    # No guessing about path aliases. Keep normal encoded UTF-8 article slugs, but exclude
    # ambiguous separators, dot segments and double escapes. Decode for classification only.
    decoded = unquote(path, errors="strict")
    direct = path.rstrip("/")
    audit.require("\\" not in decoded and "%" not in decoded and "?" not in decoded
                  and "#" not in decoded and not any(ord(c) < 32 or ord(c) == 127 for c in decoded)
                  and "//" not in decoded and not {".", ".."}.intersection(decoded.split("/"))
                  and decoded.count("/") == path.count("/"), "unsupported_article_url")
    classified = decoded.rstrip("/").casefold()
    first = classified.split("/")[1] if classified else ""
    # The price-monitoring directory *is* authoritative for prices, but is not a news article.
    # This equality must not exclude ordinary article slugs about price monitoring.
    audit.require(classified and classified != PRICE_INDEX and first not in
                  {"category", "tag", "author", "page", "feed", "wp-admin", "wp-json", "wp-content"},
                  "not_article_route")
    return direct


def inspect(request, captures, as_of):
    audit.require(set(request) == {"schema", "candidates"} and request["schema"] == REQUEST_SCHEMA
                  and isinstance(request["candidates"], list)
                  and 1 <= len(request["candidates"]) <= MAX_CANDIDATES,
                  "invalid_candidate_batch")
    # Validate all capture/source bytes + joins at the supplied cutoff; no candidate text,
    # guessed publisher label, or standalone digest can stand in for this chain.
    report = versions.ledger(captures, as_of)
    proof = {(r["manifest_sha256"], r["receipt"]): r
             for entry in report["articles"] for r in entry["observations"]}
    paths = {pin: path for path, pin in captures}
    packages = {}
    matched = {}
    for c in request["candidates"]:
        audit.require(isinstance(c, dict) and set(c) == KEYS and all(isinstance(v, str) for v in c.values())
                      and RECEIPT.fullmatch(c["receipt"])
                      and all(audit.HEX.fullmatch(c[k]) for k in
                              ("manifest_sha256", "raw_html_sha256", "saved_extracted_body_sha256")),
                      "invalid_candidate_record")
        claimed_path = article_path(c["canonical_url"])
        key = (c["manifest_sha256"], c["receipt"])
        audit.require(key not in matched, "duplicate_candidate_receipt")
        r = proof.get(key)
        audit.require(r is not None and all(c[k] == r[k] for k in KEYS), "candidate_evidence_mismatch")
        pin, name = key
        if pin not in packages:
            packages[pin] = audit.Package(paths[pin], pin)
        rec = audit.decode(packages[pin].read(name))
        # Full audit has verified all hops are official, including their exact final landing.
        # Re-read this same pinned receipt and check article route through every hop.
        for url in [rec["requested_url"], *rec["redirects"], rec["final_url"]]:
            audit.require(article_path(url) == claimed_path, "article_route_mismatch")
        matched[key] = r
    return {"schema": SCHEMA, "status": "source_observations_matched",
            "as_of_utc": report["as_of_utc"], "observations": [matched[k] for k in sorted(matched)],
            "source_authenticity": "not_established_by_local_files", "archive_coverage": "unknown",
            "feature_availability": "not_established", "issue_eligible": False}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--capture", nargs=2, action="append", required=True,
                        metavar=("LOCAL_RUN", "MANIFEST_SHA256"))
    parser.add_argument("--as-of", required=True, metavar="OFFSET_TIMESTAMP")
    args = parser.parse_args(argv)
    try:
        raw = sys.stdin.buffer.read(MAX_INPUT + 1)
        audit.require(len(raw) <= MAX_INPUT, "candidate_batch_too_large")
        request = audit.decode(raw)
        result = inspect(request, args.capture, args.as_of)
    except (OSError, ValueError, KeyError, TypeError, AttributeError, IndexError, RecursionError, OverflowError) as exc:
        reason = str(exc) if isinstance(exc, audit.Rejected) else "invalid_candidate_or_capture"
        print(json.dumps({"schema": SCHEMA, "status": "rejected", "reason": reason, "issue_eligible": False},
                         sort_keys=True))
        return 1
    print(json.dumps(result, ensure_ascii=True, sort_keys=True, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
