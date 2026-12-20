# Reviewed news context for weekly development

This is an opt-in preparation helper, not a training, inference, release, or
publication path. The tracked LightGBM and LSTM feature contracts do not use
news. The news feed, product explanations, and ingestion workflow do not
establish that the forecast model saw any article.

## Prepare one origin

Use already-authorized development data and independently reviewed records
of the exact source article and mapping revision. Do not use an undated
archive, reserved evaluation data, or a current database read as an older
forecast's news snapshot.

```python
from evaluation.verified_weekly_news import prepare_verified_weekly_news

features, audit = prepare_verified_weekly_news(
    reviewed_news_receipts,
    series_scope=verified_price_series,
    available_through="2026-09-14T12:00:00+08:00",
)
```

The example cutoff only illustrates format. Use the real, aware cutoff for
each authorized issue. The scope and every article's mapping use exact
category, product, variant, origin, and unit keys from the price contract.
A matching product name or an unreviewed affected-products list cannot fill
that mapping. An article may be explicitly reviewed for multiple full keys.

Each admitted source record requires:

- `canonical_url`: canonical HTTPS ABS-CBN article permalink, without a query
  string or fragment. `source_content_sha256` identifies the
  exact retained original content, not a generated summary.
- `publication_precision`: `timestamp` with a known UTC offset in
  `published_at`, or `date` with a verified Manila `published_date` and no
  `published_at`. `publication_source` identifies independently verified
  publisher evidence, not a URL path date. Conflicting or unknown timing is
  not replaced with crawl, ingestion, or feature-generation date.
- `captured_at`: actual recorded capture time of the exact original bytes.
  `reviewed_at`: actual completed review time of that revision, its verified
  availability, and `mapped_series`. `review_sha256` identifies the immutable
  review record. `availability_verified` must be literal true; the caller
  checks evidence and hashes independently.

Existing news rows and batch-enrichment candidates do not meet this contract
without additional evidence. `created_at` means ingestion, not publication or
completed review of a particular mapping. A later enrichment may retain the
original row's earlier `created_at`. Do not backdate a new mapping to it or
turn an enrichment start time into a completion receipt.

## What is returned

The feature window is the seven **complete preceding Manila calendar days**,
excluding issue day. A date-only article is never available before the start
of the following Manila day, even if captured earlier. The exact capture,
completed review, and any date-only delay must all be past at issue: evidence
available exactly at the cutoff is still excluded. Stale newly backfilled
stories do not become newly published. Conflicting available reviews of the
same URL, source body, or review digest are withheld. Byte-identical stories
under multiple aliases count once.

The one row per series and issue contains `reviewed_news_article_count_7d`,
a lower bound from the reviewed archive, or null when no eligible evidence
exists. Null is not zero, neutral sentiment, or verified lack of news. This
helper does not certify archive completeness, estimate price impact, or
authorize fitting, publication, or deployment. Its admitted-evidence hash binds selected
review hashes, exact source/capture/review timing, and scope, but not later
rejected records. Freeze the same output once
for all four future weekly steps at that origin; never recompute a step
from articles in its target week.

Offline fixture check from `model_trainer`:

```sh
python -B -m unittest discover -s tests -p test_verified_weekly_news.py -v
```
