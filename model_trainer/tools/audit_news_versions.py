"""Collect provenance of observed DA article versions without constructing model inputs."""
from __future__ import annotations

import argparse
from collections import defaultdict
from datetime import timezone
import importlib.util
import json
from pathlib import Path
from urllib.parse import urlsplit

# -I excludes the script directory from sys.path: load the adjacent reviewed audit explicitly.
_spec = importlib.util.spec_from_file_location("paired_capture_audit", Path(__file__).with_name("audit_price_news_capture.py"))
_base = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_base)

MAX_RUNS = 8
SCHEMA = "foodcast.archive_article_version_evidence.v1"
STAMP_FIELDS = ("publisher_published_at", "publisher_modified_at")


def instant(value):
    return _base.stamp(value).astimezone(timezone.utc).isoformat(timespec="microseconds")


def safe_article_url(url):
    # The ledger is shareable evidence metadata, not a channel for signed URLs, titles or arbitrary markup.
    _base.require(_base.official(url) and len(url) <= 2048 and not any(ord(c) < 33 or ord(c) == 127 for c in url),
                  "unsupported_article_url")
    parts = urlsplit(url)
    _base.require(parts.path.startswith("/") and not parts.query and not parts.fragment, "unsupported_article_url")
    return url


def evidence_for(capture, expected, as_of):
    _base.require(isinstance(expected, str) and _base.HEX.fullmatch(expected), "manifest_digest_required")
    # Keep the exact pinned manifest from which fields below are read. The full audit independently
    # rereads that same pinned manifest, verifies every referenced byte and all joins, including raw
    # canonical/time tags and the stored extraction's UTF-8 body hash, before any records are returned.
    package = _base.Package(capture, expected)
    m = package.manifest
    end = m["completed_at"]
    _base.require(_base.stamp(end) <= as_of, "capture_not_available_at_cutoff")
    _base.audit(capture, end, expected)  # the paired-format audit uses the capture's own Manila day
    _base.require(_base.day(m["manila_date"]) == _base.stamp(end).astimezone(_base.MANILA).date(),
                  "capture_day_mismatch")
    cap = {"run_id": m["run_id"], "manifest_sha256": expected, "completed_at": end,
           "capture_slot_reported": m["capture_slot"], "late_reported": m["late"],
           "observations": len(m["news"]["articles"])}
    rows = []
    for a in m["news"]["articles"]:
        name = "news/" + a["receipt"]
        r = _base.decode(package.read(name))  # verifies this exact receipt against the already-audited manifest
        obs = {"run_id": m["run_id"], "manifest_sha256": expected, "receipt": name,
               "requested_url": safe_article_url(r["requested_url"]), "final_url": safe_article_url(r["final_url"]),
               "canonical_url": safe_article_url(a["canonical_url"]), "raw_html_sha256": a["source_sha256"],
               "saved_extracted_body_sha256": a["body_sha256"], "publisher_published_at": a["published_at"],
               "publisher_modified_at": a["modified_at"], "observed_at": a["observed_at"],
               "ingested_at": a["ingested_at"]}
        rows.append(obs)
    return cap, rows


def describe(identity, rows, aliases):
    rows.sort(key=lambda row: (instant(row["observed_at"]), row["manifest_sha256"], row["receipt"]))
    raw_bodies, body_raws, observed = defaultdict(set), defaultdict(set), defaultdict(set)
    fields = {name: set() for name in STAMP_FIELDS}
    missing = set()
    flags = set()
    for row in rows:
        raw, body = row["raw_html_sha256"], row["saved_extracted_body_sha256"]
        raw_bodies[raw].add(body)
        body_raws[body].add(raw)
        key = instant(row["observed_at"])
        observed[key].add((raw, body))
        for name in STAMP_FIELDS:
            value = row[name]
            if value is None:
                missing.add(name)
            else:
                fields[name].add(instant(value))
        if row["publisher_modified_at"] and row["publisher_published_at"]:
            if instant(row["publisher_modified_at"]) != instant(row["publisher_published_at"]):
                flags.add("publisher_reports_modification_after_publication")
        if any(len(aliases[url]) > 1 for url in {row["requested_url"], row["final_url"]}):
            flags.add("observed_url_associated_with_multiple_exact_canonicals")
    if len(raw_bodies) > 1:
        flags.add("multiple_raw_html_hashes")
    if len(body_raws) > 1:
        flags.add("multiple_saved_body_hashes")
    if any(len(rs) > 1 for rs in body_raws.values()):
        flags.add("same_saved_body_across_different_raw_html")
    if any(len(bs) > 1 for bs in raw_bodies.values()):
        flags.add("different_saved_bodies_for_identical_raw_html")
    if any(len(items) > 1 for items in observed.values()):
        flags.add("same_observation_instant_different_raw_or_extraction")
    if len(fields["publisher_published_at"]) > 1:
        flags.add("conflicting_publication_instants")
    if len(fields["publisher_modified_at"]) > 1:
        flags.add("multiple_reported_modification_instants")
    flags.update(name + "_missing" for name in missing)
    return {"canonical_url": identity, "first_observed_within_inputs_utc": min(observed),
            "last_observed_within_inputs_utc": max(observed), "observations": rows,
            "distinct_raw_html_hashes": len(raw_bodies), "distinct_saved_body_hashes": len(body_raws),
            "review_flags": sorted(flags)}


def ledger(captures, as_of):
    cutoff = _base.stamp(as_of)
    _base.require(1 <= len(captures) <= MAX_RUNS, "capture_count_out_of_bounds")
    by_id = defaultdict(list)
    routes = defaultdict(set)
    sources, digests, run_ids = [], set(), set()
    for path, pin in captures:
        _base.require(pin not in digests, "duplicate_manifest")
        cap, observations = evidence_for(path, pin, cutoff)
        _base.require(cap["run_id"] not in run_ids, "duplicate_run_id")
        digests.add(pin)
        run_ids.add(cap["run_id"])
        sources.append(cap)
        for row in observations:
            identity = row["canonical_url"]
            by_id[identity].append(row)
            for url in {row["requested_url"], row["final_url"]}:
                routes[url].add(identity)
    articles = [describe(identity, by_id[identity], routes) for identity in sorted(by_id)]
    return {"schema": SCHEMA, "status": "observed_versions_only", "as_of_utc": instant(as_of),
            "captures": sorted(sources, key=lambda s: (instant(s["completed_at"]), s["run_id"])),
            "inventory": {"input_observations": sum(len(x) for x in by_id.values()), "exact_canonical_identities": len(by_id),
                          "identities_observed_multiple_times": sum(len(x) > 1 for x in by_id.values())},
            "articles": articles, "tied_observations": "serialization_order_is_not_evidence_of_revision_order",
            "archive_coverage": "unknown", "revision_history": "not_established",
            "feature_availability": "not_established", "issue_eligible": False}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--capture", nargs=2, action="append", required=True, metavar=("LOCAL_RUN", "MANIFEST_SHA256"))
    parser.add_argument("--as-of", required=True, metavar="OFFSET_TIMESTAMP")
    args = parser.parse_args(argv)
    try:
        result = ledger(args.capture, args.as_of)
    except (OSError, ValueError, KeyError, TypeError, AttributeError, IndexError, RecursionError, OverflowError) as exc:
        reason = str(exc) if isinstance(exc, _base.Rejected) else "missing_or_invalid_capture_record"
        print(json.dumps({"schema": SCHEMA, "status": "rejected", "reason": reason, "issue_eligible": False}, sort_keys=True))
        return 1
    print(json.dumps(result, ensure_ascii=True, sort_keys=True, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
