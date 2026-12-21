# Compare the same retail markets across two dates

A rise in an average can mean prices rose, different markets reported prices, or both. This **offline research diagnostic** answers a narrower question: for one exact product and statistic, what changed among markets priced on both dates? It does not fetch reports, reconcile market names, reproduce DA's headline Daily Price Index, train a model, or estimate typical volatility.

From the repository root, with Python 3.10+ and no dependencies:

```sh
python -B audits/market_cohort/compare.py < audits/market_cohort/synthetic.json
python -B -m unittest discover -s audits/market_cohort -p 'test_compare.py'
```

The example is invented. On each date four markets are listed and three have prices. An inexpensive departing market is replaced by a more expensive one. The equal-weight mean of all priced markets rises **₱20/kg**, while the same two priced markets have **zero** change. The unpriced market counts as listed, not as zero. This illustrates a possibility, not a conclusion about any real DA report.

## Input contract

Supply two different ISO dates in increasing order. The `series` and *every row* must specify the same region (`NCR`), source family (`da_daily_retail_price_range`), product category/name/variant/origin, currency (`PHP`), physical denominator (`kg`, `piece`, or `liter`) and one market-level statistic. Supported statistic identifiers are `market_listed_price`, `market_prevailing`, `market_average`, `market_low`, and `market_high`. Choose the one the source actually supplies. Do not substitute a low/high midpoint or substitute a headline index for a row.

Each row has one reviewed stable `market_id`, date, and a 64-character lowercase `edition_sha256` for its original single-day market sheet. Verify editions, source cells and any market-ID crosswalk **before** using this utility: it checks internal consistency, not authenticity. Supply one edition per date. No fuzzy market-name matching, currency conversion, reweighting, imputation, or implicit unit conversion occurs. Duplicate keys, mixed editions or incompatible identities stop the comparison. An observed price is a positive, ordinary decimal string with at most two fractional places (no currency symbol or separators). An explicitly unpriced record uses `"observation": "not_reported", "price_php": null`; an absent market row means it was not included in the supplied panel, not that the real-world price was zero. Input is bounded to 20,000 rows and 8 MiB in the CLI.

## Reading the result

- `all_priced_equal_weight`: separate means among the numeric market rows available on each date. The market populations can differ.
- `same_markets_equal_weight`: means, change, and up/flat/down counts from the intersection with a numeric observation on both dates. No eligible pair gives null means/delta, not zero movement.
- `coverage`: listed and priced counts, date-only markets, missing prices, and the exact paired IDs. These are counts for the **supplied product rows**, not report-wide market coverage.
- Means and changes include exact rational PHP values and two-decimal presentation values. The change is calculated **before** display rounding. A rounded zero can conceal a small exact change; use the numerators/denominators for analysis.

If citing a published DA headline, quote it separately with its source, statistic, date and report-wide coverage. Two dates and these descriptive comparisons cannot explain causes, establish forecast accuracy, qualify observations at an earlier forecast cutoff, or justify model changes.
