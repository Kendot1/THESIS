# Reviewed weekly price and news input receipt

This opt-in, no-fit adapter binds a price snapshot and reviewed news for one
proposed freeze. It does not run a predictor, check an existing forecast
artifact, score outcomes, or establish that a candidate was issued. Legacy
price-only preparation and serving are unchanged.

Use the in-memory panel and report returned by `prepare_development_snapshot`
for authorized development data. Use only independently reviewed news
receipts permitted for that same development scope:

```python
from evaluation.weekly_price_news_receipt import prepare_combined_weekly_receipt

receipt, diagnostics = prepare_combined_weekly_receipt(
    origin_panels,
    price_report,
    origin="2026-01-30",
    frozen_at="2026-01-30T21:00:00+08:00",
    news_receipts=reviewed_news_receipts,
)
```

The time and data in this example are illustrative. The proposed freeze and
the price cutoff must share the same Manila issue day, and freeze cannot be
later than that cutoff. The adapter recomputes the exact price panel hash
and requires every used price review strictly before freeze. It also
checks news against that **same proposed freeze** before handling duplicates
or conflicts. A story revised between proposed freeze and issue cutoff is
not part of that frozen input. Origin, exact five-field series scope, both
input hashes, and all four complete next Monday–Sunday target keys per
series are bound in the combined digest. No target label or price-only
candidate result enters the receipt.

## Missing news versus archived absence

A reviewed article can establish presence, with a lower-bound count. No
admissible article normally leaves presence and count null, not zero. News
also remains unknown when its seven complete preceding publication days
would cross the authorized history boundary.

Optional `absence_receipts` attest absence only in a separately reviewed
complete ABS-CBN archive for the exact series and all seven publication days,
not absence of market news. Supply no receipt unless completeness and the
exact mapping have actually been independently established. Each proof uses:

- `policy` = `independently_reviewed_abs_cbn_archive_absence_v1`;
  `complete_for_declared_archive` and `independent_review_verified` = true.
- `series` (canonical five parts joined by `||`), `forecast_origin_manila`,
  `publication_window_start_manila`, and `publication_window_end_manila`.
- `news_freeze_policy` and `series_evidence_sha256` from the exact same
  origin/scope returned by `prepare_verified_weekly_news_at_freeze`. The
  per-series digest does not embed the eventual freeze time; the binding
  must still match the final admitted evidence.
- `qualifying_mapped_article_count` = integer zero, plus
  `archive_manifest_sha256` and `coverage_review_sha256` for independently
  verified immutable evidence.
- `capture_complete_at` and `reviewed_at` with explicit offsets. Collection
  must complete at or after the seven-day window closes, and the completed
  coverage review must precede the proposed freeze.

The adapter checks consistency of these attestations, not their source
truth. Conflicting, out-of-scope, incomplete, or late claims never produce
zero. Unresolved receipt issues also block an absence claim.

## Separate label diagnostics

Diagnostics use the supplied development report only after input binding.
A target can be marked label-ready only if the development report attests
all seven calendar days were independently reviewed, target geometry and
scope match, and the range is closed and not reserved. No target prices are
returned or added to the frozen digest. Diagnostics are not scores or
publication approval. Review real issue and input evidence independently
before attempting any subsequent model comparison.

Fixture test from `model_trainer`:

```sh
python -B -m unittest discover -s tests -p test_weekly_price_news_receipt.py -v
```
