"""Only reviewed, origin-known news context for offline weekly development.

This is not an ingestion path or a model. No source or review file is fetched,
interpreted as a text instruction, or independently authenticated here.
"""

from collections import Counter, defaultdict
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
import hashlib
import json
import re
from urllib.parse import urlsplit, urlunsplit

POLICY = "reviewed_weekly_news_previous_7_manila_days_v1"
SERIES_FIELDS = ("product_category", "product_name", "product_variant", "origin", "unit")
MANILA = timezone(timedelta(hours=8), "Asia/Manila")
UTC = timezone.utc
LOOKBACK = 7
_UNKNOWN_LABELS = {"", "unknown", "unspecified", "none", "null", "n/a", "nan", "-"}
_PUBLICATION_SOURCES = {
    "crawler_metadata", "article_published_meta", "json_ld_date_published",
    "publisher_visible_published",
}
_SHA256 = re.compile(r"[a-f0-9]{64}")
_CLOCK = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}"
    r"(?:\.[0-9]{1,6})?(?:Z|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])"
)


class _InvalidReceipt(ValueError):
    pass


@dataclass(frozen=True)
class _Article:
    url: str
    body_sha256: str
    review_sha256: str
    day: date
    publication_precision: str
    publication_source: str
    publication_floor: datetime
    captured_at: datetime
    reviewed_at: datetime
    available_at: datetime
    scope: tuple

    @property
    def signature(self):
        return self.body_sha256, self.day, self.publication_floor, self.scope

    @property
    def review_binding(self):
        return (self.signature, self.url, self.publication_precision, self.publication_source,
                self.captured_at, self.reviewed_at)


def _instant(value):
    if isinstance(value, str):
        if not _CLOCK.fullmatch(value) or value.endswith("-00:00"):
            raise ValueError("An exact timestamp with a known UTC offset is required")
        value = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise ValueError("An exact timestamp with a known UTC offset is required")
    return value.astimezone(UTC)


def _publisher_day(value):
    if isinstance(value, str):
        parsed = date.fromisoformat(value)
        if parsed.isoformat() == value:
            return parsed
    if type(value) is date:
        return value
    raise _InvalidReceipt("unknown_or_conflicting_publication")


def _series(value):
    if (not isinstance(value, (tuple, list)) or len(value) != len(SERIES_FIELDS)
            or not all(isinstance(item, str) and 0 < len(item) <= 128
                       and item.isprintable() and item.strip() == item
                       and "|" not in item and item.casefold() not in _UNKNOWN_LABELS for item in value)):
        raise ValueError("Expected an exact five-field canonical series key")
    return tuple(value)


def _scope(value):
    if not isinstance(value, (list, tuple)) or not value:
        raise ValueError("Expected a nonempty explicit series scope")
    keys = tuple(sorted(_series(key) for key in value))
    if len(keys) != len(set(keys)):
        raise ValueError("Duplicate keys in declared news scope")
    return keys


def _canonical_url(value):
    if (not isinstance(value, str) or len(value) > 2048 or not value.isprintable()
            or any(ch.isspace() for ch in value) or "?" in value or "#" in value):
        raise _InvalidReceipt("invalid_reviewed_article_url")
    link = urlsplit(value)
    host = link.hostname or ""
    if (link.scheme != "https" or link.netloc.lower() != host
            or (host != "abs-cbn.com" and not host.endswith(".abs-cbn.com"))
            or not link.path or link.path == "/"):
        raise _InvalidReceipt("invalid_reviewed_article_url")
    return urlunsplit(("https", host, link.path, "", ""))


def _receipt(row):
    if not isinstance(row, Mapping) or row.get("availability_verified") is not True:
        raise _InvalidReceipt("unverified_article_vintage")
    url = _canonical_url(row.get("canonical_url"))
    body, review = row.get("source_content_sha256"), row.get("review_sha256")
    if not all(isinstance(value, str) and _SHA256.fullmatch(value) for value in (body, review)):
        raise _InvalidReceipt("unbound_body_or_review")
    precision = row.get("publication_precision")
    source = row.get("publication_source")
    if (("publication_conflict" in row and row["publication_conflict"] is not False)
            or source not in _PUBLICATION_SOURCES):
        raise _InvalidReceipt("unknown_or_conflicting_publication")

    if precision == "timestamp":
        earliest_capture = publication_floor = _instant(row.get("published_at"))
        day = publication_floor.astimezone(MANILA).date()
    elif precision == "date" and row.get("published_at") is None:
        day = _publisher_day(row.get("published_date"))
        earliest_capture = datetime.combine(day, time.min, MANILA).astimezone(UTC)
        publication_floor = earliest_capture + timedelta(days=1)
    else:
        raise _InvalidReceipt("unknown_or_conflicting_publication")

    captured = _instant(row.get("captured_at"))
    reviewed = _instant(row.get("reviewed_at"))
    if captured < earliest_capture or reviewed < captured:
        raise _InvalidReceipt("invalid_capture_or_review_chronology")
    return _Article(url, body, review, day, precision, source, publication_floor, captured, reviewed,
                    max(publication_floor, reviewed), _scope(row.get("mapped_series")))


def _concept_conflicts(articles):
    """Do not choose a revised story or broader scope without a revision policy."""
    by_url, by_body, by_review = (defaultdict(set) for _ in range(3))
    for article in articles:
        signature = article.signature
        by_url[article.url].add(signature)
        by_body[article.body_sha256].add(signature)
        by_review[article.review_sha256].add(article.review_binding)
    return {
        article.body_sha256 for article in articles
        if len(by_url[article.url]) > 1 or len(by_body[article.body_sha256]) > 1
        or len(by_review[article.review_sha256]) > 1
    }


def prepare_verified_weekly_news(receipts, *, series_scope, available_through):
    """Build a reviewed-article count lower bound per series for one origin.

    The source-body hash and completed review hash/times are caller-attested
    against immutable evidence. News missing from the reviewed archive is
    unknown, not zero. Never feed this output into a model automatically.
    """
    keys = _scope(series_scope)
    scoped = set(keys)
    cutoff = _instant(available_through)
    origin_day = cutoff.astimezone(MANILA).date()
    start = origin_day - timedelta(days=LOOKBACK)
    end = origin_day - timedelta(days=1)
    available, rejected = [], Counter()
    for receipt in receipts:
        try:
            article = _receipt(receipt)
        except _InvalidReceipt as error:
            rejected[error.args[0]] += 1
            continue
        except (ValueError, TypeError, OverflowError):
            rejected["invalid_vintage_field"] += 1
            continue
        if article.available_at >= cutoff:
            rejected["not_available_strictly_before_issue"] += 1
        else:
            available.append(article)

    # Only compare conflicts already knowable at issue. A later review may
    # affect a future origin but cannot silently rewrite an earlier one.
    conflict = _concept_conflicts(available)
    seen = set()
    counts = Counter()
    supported = []
    for article in sorted(available, key=lambda r: (r.available_at, r.review_sha256, r.url)):
        if article.body_sha256 in conflict:
            rejected["ambiguous_reviewed_article"] += 1
        elif not start <= article.day <= end:
            rejected["outside_previous_seven_manila_days"] += 1
        elif article.body_sha256 in seen:
            rejected["duplicate_reviewed_body"] += 1
        elif not (matched := scoped.intersection(article.scope)):
            rejected["no_exact_requested_series"] += 1
        else:
            seen.add(article.body_sha256)
            counts.update(matched)
            supported.append({
                "canonical_url": article.url,
                "source_content_sha256": article.body_sha256, "review_sha256": article.review_sha256,
                "publication_day_manila": article.day.isoformat(),
                "publication_precision": article.publication_precision,
                "publication_source": article.publication_source,
                "publication_not_before_utc": article.publication_floor.isoformat(),
                "captured_at_utc": article.captured_at.isoformat(),
                "reviewed_at_utc": article.reviewed_at.isoformat(),
                "available_at_utc": article.available_at.isoformat(),
                "reviewed_series": article.scope, "matched_series": sorted(matched),
            })

    rows = [
        {**dict(zip(SERIES_FIELDS, key)), "forecast_origin_manila": origin_day.isoformat(),
         "reviewed_news_article_count_7d": counts[key] or None}
        for key in keys
    ]
    evidence = {
        "feature_policy": POLICY, "forecast_origin_manila": origin_day.isoformat(),
        "publication_window_start_manila": start.isoformat(),
        "publication_window_end_manila": end.isoformat(),
        "available_strictly_before_utc": cutoff.isoformat(),
    }
    # Diagnostics about rejected rows are not part of the admitted as-of evidence.
    encoded = json.dumps({**evidence, "series_scope": keys, "articles": supported},
                         sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("ascii")
    return rows, {
        **evidence, "admitted_context_sha256": hashlib.sha256(encoded).hexdigest(),
        "reviewed_distinct_articles": len(supported),
        "series_with_unknown_news": sum(counts[key] == 0 for key in keys),
        "coverage_complete": False, "source_authenticated_by_this_step": False,
        "training_authorized": False, "publication_authorized": False,
        "rejected_reviews": dict(sorted(rejected.items())),
    }
