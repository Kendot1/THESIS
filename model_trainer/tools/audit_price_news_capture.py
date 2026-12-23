"""Inventory an existing paired DA raw capture. Never construct a feature or issue a price."""
from __future__ import annotations

import argparse
from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
from html.parser import HTMLParser
import json
from pathlib import Path
import re
import stat
import sys
from urllib.parse import urljoin, urlsplit


MANILA = timezone(timedelta(hours=8))
PRICE = "https://www.da.gov.ph/price-monitoring/"
NEWS = "https://www.da.gov.ph/category/news/"
CAP = "first_four_listing_pages_only_no_30_day_completeness_claim"
HEX = re.compile(r"[0-9a-f]{64}")
STAMP = re.compile(
    r"([0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2})"
    r"(?:\.([0-9]+))?(Z|[+-][0-9]{2}:[0-9]{2})?"
)
MAX_FILE = 16 * 1024 * 1024
MAX_TOTAL = 256 * 1024 * 1024


class Rejected(ValueError):
    """A fixed, safe-to-display reason without source material or local paths."""


def require(ok, reason):
    if not ok:
        raise Rejected(reason)


def stamp(value):
    match = STAMP.fullmatch(value) if isinstance(value, str) else None
    require(match, "invalid_timestamp")
    clock, fraction, offset = match.groups()
    require(offset is not None, "timestamp_requires_offset")
    if offset == "Z":
        offset = "+00:00"
    require(int(offset[1:3]) < 24 and int(offset[4:]) < 60, "invalid_timestamp")
    # Never round a later observation down to a cutoff. Digits after the sixth
    # are exactly representable when, and only when, they are all zero.
    fraction = fraction or ""
    require(not fraction[6:].strip("0"), "timestamp_precision_unsupported")
    canonical = clock + ("." + fraction[:6].ljust(6, "0") if fraction else "") + offset
    try:
        return datetime.fromisoformat(canonical)
    except ValueError:
        raise Rejected("invalid_timestamp") from None


def day(value):
    require(isinstance(value, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", value), "invalid_calendar_date")
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise Rejected("invalid_calendar_date") from None


def digest(data):
    return sha256(data).hexdigest()


def decode(data):
    def unique(items):
        result = {}
        for key, value in items:
            require(key not in result, "duplicate_json_key")
            result[key] = value
        return result

    obj = json.loads(data.decode("utf-8"), object_pairs_hook=unique)
    require(isinstance(obj, dict), "invalid_record")
    return obj


def official(url):
    return isinstance(url, str) and urlsplit(url).scheme == "https" and urlsplit(url).netloc.lower() in {
        "www.da.gov.ph", "da.gov.ph"
    }


def regular_path(path, directory=False):
    info = path.lstat()
    require(not stat.S_ISLNK(info.st_mode) and not getattr(info, "st_file_attributes", 0) & 0x400,
            "linked_path_not_allowed")
    require((stat.S_ISDIR if directory else stat.S_ISREG)(info.st_mode), "invalid_package_path")


class Package:
    """Only fixed-format, referenced files are opened; unreferenced manifest entries fail closed."""
    def __init__(self, root, expected):
        text = str(root)
        require(not text.startswith(("//", "\\\\")), "network_path_not_allowed")
        root = Path(root).absolute()
        for parent in reversed((root, *root.parents)):
            regular_path(parent, directory=True)
        self.root = root
        self.seen = set()
        self.total = 0
        self.dead = None
        self.start = None
        raw = self.read("manifest.json")
        if expected is not None:
            require(isinstance(expected, str) and HEX.fullmatch(expected) and digest(raw) == expected,
                    "manifest_digest_mismatch")
        self.manifest = decode(raw)
        self.files = self.manifest["file_sha256"]
        require(isinstance(self.files, dict) and 1 <= len(self.files) <= 512
                and all(isinstance(h, str) and HEX.fullmatch(h) for h in self.files.values()),
                "invalid_file_inventory")

    def read(self, name):
        require(name in ("manifest.json", "started.json") or re.fullmatch(
            r"(?:da/(?:listing|report-[0-9]{3})|news/(?:listing-[0-9]{2}|article-[0-9]{3}))"
            r"(?:\.(?:receipt|cells|article)\.json|-[a-f0-9]{64}\.(?:html|pdf))", name),
            "unexpected_package_path")
        require(name not in self.seen, "duplicate_file_reference")
        p = self.root / name
        regular_path(p.parent, directory=True)
        regular_path(p)
        require(p.stat().st_size <= MAX_FILE and self.total + p.stat().st_size <= MAX_TOTAL,
                "audit_size_limit")
        with p.open("rb") as f:
            raw = f.read(MAX_FILE + 1)
        self.total += len(raw)
        require(len(raw) <= MAX_FILE and self.total <= MAX_TOTAL, "audit_size_limit")
        if name != "manifest.json":
            require(self.files.get(name) == digest(raw), "file_digest_or_reference_mismatch")
        self.seen.add(name)
        return raw

    def observe(self, folder, key, suffix, requested=None):
        r = decode(self.read(f"{folder}/{key}.receipt.json"))
        require(r["status"] == "captured" and type(r["http_status"]) is int
                and 200 <= r["http_status"] < 300, "incomplete_raw_receipt")
        require(isinstance(r["redirects"], list) and len(r["redirects"]) <= 4
                and all(official(x) for x in [r["requested_url"], *r["redirects"], r["final_url"]])
                and (r["redirects"] or [r["requested_url"]])[-1] == r["final_url"]
                and (requested is None or r["requested_url"] == requested), "source_url_mismatch")
        a, b, c = (stamp(r[k]) for k in ("request_started_at", "observed_at", "finished_at"))
        require(self.start <= a <= b <= c <= self.dead, "receipt_outside_capture")
        h = r["sha256"]
        require(isinstance(h, str) and HEX.fullmatch(h) and r["file"] == f"{key}-{h}.{suffix}",
                "receipt_payload_reference_mismatch")
        raw = self.read(f"{folder}/{r['file']}")
        require(digest(raw) == h and type(r["bytes"]) is int and len(raw) == r["bytes"] > 0,
                "receipt_payload_mismatch")
        return r, raw


class Listing(HTMLParser):
    """Read only observed links, never navigate them."""
    def __init__(self, raw, base, news):
        super().__init__(convert_charrefs=True)
        self.base, self.news = base, news
        self.article = self.heading = 0
        self.current = None
        self.retail_heading = None
        self.retail_sections = 0
        self.retail_active = False
        self.retail_level = 0
        self.boundary = False
        self.group_year = None
        self.link_years = []
        self.links = []
        self.feed(raw.decode("utf-8"))
        self.close()

    def handle_starttag(self, tag, attrs):
        if tag == "article":
            self.article += 1
        if tag == "h1":
            self.heading += 1
        if not self.news and self.article and tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
            self.boundary = self.retail_active and int(tag[1]) <= self.retail_level
            if self.boundary:
                self.retail_active = False
                self.group_year = None
            self.retail_heading = []
        if tag == "a":
            self.finish_link()
            href = dict(attrs).get("href")
            if href and self.article and (self.heading if self.news else self.retail_active):
                url = urljoin(self.base, href)
                if official(url):
                    self.current = (url, [])

    def handle_data(self, data):
        if self.retail_heading is not None:
            self.retail_heading.append(data)
        if self.current:
            self.current[1].append(data)

    def finish_link(self):
        if self.current:
            self.links.append((self.current[0], " ".join(" ".join(self.current[1]).split())))
            self.link_years.append(self.group_year)
            self.current = None

    def handle_endtag(self, tag):
        # Older archive tables sometimes omit </a> or introduce an empty nested anchor.
        if tag in ("a", "td", "th", "tr", "h1", "article"):
            self.finish_link()
        if tag in ("h1", "h2", "h3", "h4", "h5", "h6") and self.retail_heading is not None:
            label = "".join(self.retail_heading).strip()
            if tag in ("h2", "h3", "h4") and label == "Daily Retail Price Range":
                self.retail_sections += 1
                self.retail_level = int(tag[1])
                self.retail_active = True
                self.group_year = None
            elif self.boundary and int(tag[1]) == self.retail_level and re.fullmatch(r"(?:19|20)[0-9]{2}", label):
                # This archive places each year at the SAME heading level as its section title.
                self.retail_active = True
                self.group_year = int(label)
            self.boundary = False
            self.retail_heading = None
        if tag == "h1":
            self.heading = max(0, self.heading - 1)
        if tag == "article":
            self.article = max(0, self.article - 1)
            if not self.article:
                self.retail_active = False


MONTHS = "January February March April May June July August September October November December".split()
REPORT_URL = re.compile(r"/wp-content/uploads/(?:[^/]+/)*Price-Monitoring-[^/]+\.pdf", re.I)


def report_listing(raw, cutoff_day):
    page = Listing(raw, PRICE, False)
    require(page.retail_sections == 1, "missing_or_ambiguous_retail_section")
    pairs, wrong_years = set(), set()
    for (url, label), group in zip(page.links, page.link_years):
        match = re.fullmatch(r"([A-Za-z]+) (\d{1,2}), (\d{4})", label)
        if not REPORT_URL.fullmatch(urlsplit(url).path) or not match or match[1] not in MONTHS:
            continue
        try:
            d = date(int(match[3]), MONTHS.index(match[1]) + 1, int(match[2]))
        except ValueError:
            continue
        pairs.add((d, url))
        if group is not None and group != d.year:
            wrong_years.add(d)
    selected = sorted({d for d, _ in pairs if d <= cutoff_day}, reverse=True)[:7]
    require(not wrong_years.intersection(selected), "selected_report_year_heading_mismatch")
    return selected, {(d, url) for d, url in pairs if d in selected}, len(pairs)


def verify_cells(cells, row):
    pages = cells["pages"]
    require(isinstance(pages, list) and 0 < len(pages) <= 10000 and type(row["page_count"]) is int
            and row["page_count"] == len(pages), "price_page_inventory_mismatch")
    lines = 0
    for index, page in enumerate(pages, 1):
        require(isinstance(page, dict) and type(page["page"]) is int and page["page"] == index
                and (page["text"] is None or isinstance(page["text"], str))
                and isinstance(page["tables"], list), "invalid_price_page_structure")
        for table in page["tables"]:
            require(isinstance(table, list), "invalid_price_page_structure")
            for cells_row in table:
                require(isinstance(cells_row, list) and all(c is None or isinstance(c, str) for c in cells_row),
                        "invalid_price_page_structure")
                lines += any(c and c.strip() for c in cells_row)
    require(type(row["raw_table_lines"]) is int and lines == row["raw_table_lines"], "price_table_inventory_mismatch")


class ArticleMeta(HTMLParser):
    def __init__(self, raw):
        super().__init__(convert_charrefs=True)
        self.canonical = []
        self.times = {}
        self.feed(raw.decode("utf-8"))
        self.close()

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "link" and "canonical" in (a.get("rel") or "").lower().split():
            self.canonical.append(a.get("href"))
        if tag == "meta" and a.get("property") in ("article:published_time", "article:modified_time"):
            require(a["property"] not in self.times, "ambiguous_publisher_timestamp")
            self.times[a["property"]] = a.get("content")


def audit(capture, as_of, expected=None):
    cutoff = stamp(as_of)
    p = Package(capture, expected)
    m = p.manifest
    require("schema_version" not in m and m["scope"] == "local_raw_source_capture_only"
            and m["issued_at"] is None and m["forecast_issue_id"] is None, "unsupported_capture_format")
    p.start, p.dead = stamp(m["started_at"]), stamp(m["completed_at"])
    local_day = day(m["manila_date"])
    require(p.start <= p.dead <= cutoff and cutoff.astimezone(MANILA).date() == local_day
            and p.start.astimezone(MANILA).date() == local_day, "capture_not_available_at_cutoff")
    started = decode(p.read("started.json"))
    require(isinstance(m["run_id"], str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", m["run_id"])
            and all(started[k] == m[k] for k in ("run_id", "started_at", "manila_date", "planned_issue_cutoff", "issued_at"))
            and isinstance(started["collector_sha256"], str) and HEX.fullmatch(started["collector_sha256"]),
            "start_receipt_mismatch")
    slot = m["capture_slot"]
    if slot == "scheduled":
        planned = stamp(m["planned_issue_cutoff"])
        require(planned.astimezone(MANILA).date() == local_day and planned >= p.start
                and type(m["late"]) is bool and m["late"] == (p.dead > planned), "invalid_slot_receipt")
    else:
        require(slot == "off_schedule_bootstrap" and m["planned_issue_cutoff"] is None
                and m["late"] is None, "invalid_slot_receipt")

    da, news = m["da"], m["news"]
    require(da["status"] == news["status"] == "unavailable" and type(da["model_rows_available"]) is int
            and da["model_rows_available"] == 0 and type(news["model_events_available"]) is int
            and news["model_events_available"] == 0 and news["coverage_limit"] == CAP,
            "unsupported_model_or_coverage_claim")
    require(da["listing_status"] == "captured" and da["listing_error"] is None,
            "incomplete_price_listing")
    listing_receipt, raw = p.observe("da", "listing", "html", PRICE)
    price_discovered = stamp(listing_receipt["finished_at"])
    selected, expected_reports, link_count = report_listing(raw, local_day)
    dates = [day(d) for d in da["requested_report_dates"]]
    require(selected and dates == selected, "price_listing_date_selection_mismatch")
    require(type(da["listing_retail_links_detected"]) is int and da["listing_retail_links_detected"] == link_count,
            "price_listing_link_total_mismatch")
    report_pairs = set()
    report_urls = set()
    for n, r in enumerate(da["reports"], 1):
        key = f"report-{n:03d}"
        d = day(r["listing_report_date"])
        require(r["raw_status"] == "captured" and r["receipt"] == key + ".receipt.json"
                and r["cells"] == key + ".cells.json" and d in dates, "incomplete_price_record")
        receipt, pdf = p.observe("da", key, "pdf")
        require(price_discovered <= stamp(receipt["request_started_at"]), "report_before_discovery")
        url = receipt["requested_url"]
        require(url not in report_urls and (d, url) in expected_reports and pdf.startswith(b"%PDF-"),
                "report_listing_binding_mismatch")
        report_urls.add(url)
        report_pairs.add((d, url))
        cells = decode(p.read("da/" + r["cells"]))
        require(cells["pdf_sha256"] == receipt["sha256"] and stamp(receipt["finished_at"]) <= stamp(cells["parsed_at"]) <= p.dead,
                "report_parse_binding_mismatch")
        verify_cells(cells, r)
        require(r["model_status"] == cells["model_row_status"] == "unavailable" and r["feature_ready_at"] is None,
                "unsupported_price_readiness_claim")
    require(report_pairs == expected_reports, "unreconciled_listed_reports")

    first, first_at = {}, {}
    pages = news["listing_pages"]
    require(len(pages) == 4, "incomplete_news_listing")
    for n, row in enumerate(pages, 1):
        key = f"listing-{n:02d}"
        url = NEWS if n == 1 else NEWS + f"page/{n}/"
        require(row["receipt"] == key + ".receipt.json" and row["status"] == "captured", "incomplete_news_listing")
        listing_receipt, raw = p.observe("news", key, "html", url)
        # observe() has checked the whole redirect chain stays on an official DA host.
        # Four requests are not four page positions if pagination folds back to page one.
        final_url = listing_receipt["final_url"]
        landed, requested_path = urlsplit(final_url), urlsplit(url).path
        require(not landed.query and not landed.fragment
                and landed.path in (requested_path, requested_path.removesuffix("/")),
                "news_listing_page_identity_mismatch")
        first_at[row["receipt"]] = stamp(listing_receipt["finished_at"])
        links = Listing(raw, final_url, True).links
        require(type(row["links"]) is int and len(links) == row["links"], "news_listing_binding_mismatch")
        for link, _ in links:
            first.setdefault(link, row["receipt"])
    seen_urls, identities = set(), set()
    metadata_partial = False
    for n, row in enumerate(news["articles"], 1):
        key = f"article-{n:03d}"
        require(row["receipt"] == key + ".receipt.json" and row["article"] == key + ".article.json"
                and row["raw_status"] == "captured", "incomplete_article_record")
        r, html = p.observe("news", key, "html")
        url = r["requested_url"]
        require(url not in seen_urls and first.get(url) == row["discovery_receipt"],
                "article_discovery_mismatch")
        require(first_at[row["discovery_receipt"]] <= stamp(r["request_started_at"]), "article_before_discovery")
        seen_urls.add(url)
        side = decode(p.read("news/" + row["article"]))
        body = side.pop("body")
        require(side == {k: v for k, v in row.items() if k != "article"} and isinstance(body, str)
                and bool(body) and digest(body.encode("utf-8")) == row["body_sha256"]
                and row["source_sha256"] == r["sha256"], "article_record_binding_mismatch")
        require(row["model_status"] == "unavailable" and row["feature_ready_at"] is None,
                "unsupported_news_readiness_claim")
        identity = row["canonical_url"]
        require(official(identity) and identity == row["article_id"] and identity not in identities,
                "ambiguous_article_identity")
        tags = ArticleMeta(html)
        require(tags.canonical == [identity] and tags.times == row["publisher_metadata"], "article_source_metadata_mismatch")
        identities.add(identity)
        observed = stamp(row["observed_at"])
        require(observed == stamp(r["observed_at"]) and stamp(r["finished_at"]) <= stamp(row["ingested_at"]) <= p.dead,
                "article_capture_time_mismatch")
        times = []
        for field in ("published", "modified"):
            source = row["publisher_metadata"].get("article:" + field + "_time")
            value = row[field + "_at"]
            if value is None:
                metadata_partial = True
                require(source is None, "unresolved_article_timestamp")
            else:
                t = stamp(value)
                require(source is not None and t == stamp(source) and t <= observed, "article_timestamp_after_capture_or_mismatched")
                times.append(t)
        require(len(times) < 2 or times[0] <= times[1], "article_revision_before_publication")
    require(seen_urls == set(first), "unreconciled_listed_articles")
    require(p.seen - {"manifest.json"} == set(p.files), "unreferenced_inventory_entry")
    return {
        "adapter": "paired_da_raw_capture_v1", "audit_status": "local_inventory_consistent",
        "as_of": cutoff.isoformat(), "capture_completed_at": p.dead.isoformat(),
        "capture_slot_reported": slot, "capture_late_reported": m["late"],
        "inventory": {"report_files": len(report_urls), "report_dates_as_listed": [d.isoformat() for d in dates],
                      "article_versions_downloaded": len(identities), "listing_pages_captured": len(pages),
                      "publisher_timestamps_partial": metadata_partial, "referenced_files": len(p.files)},
        "source_authenticity": "not_established", "price_cell_mapping_and_review": "not_established",
        "archive_coverage": "unknown_four_pages_only", "revision_history_and_feature_ready_time": "not_established",
        "independent_issue_commitment_and_time": "not_established", "issue_eligible": False,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--capture", required=True, metavar="LOCAL_RUN_DIRECTORY")
    parser.add_argument("--as-of", required=True, metavar="ISO_TIME_WITH_OFFSET")
    parser.add_argument("--expected-manifest-sha256", help="optional previously recorded digest; not source authentication")
    args = parser.parse_args(argv)
    try:
        result = audit(args.capture, args.as_of, args.expected_manifest_sha256)
    except (OSError, ValueError, KeyError, TypeError, AttributeError, IndexError, RecursionError, OverflowError) as exc:
        reason = str(exc) if isinstance(exc, Rejected) else "missing_or_invalid_capture_record"
        print(json.dumps({"audit_status": "rejected", "reason": reason, "issue_eligible": False}), file=sys.stdout)
        return 1
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
