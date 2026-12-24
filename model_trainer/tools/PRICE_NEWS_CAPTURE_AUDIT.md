# Audit an existing paired DA raw capture

This offline command answers one question: **Do the files and timestamps in this local capture agree with one another at the specified time?** It never answers whether a price or article was ready for a model. A consistent inventory is not a forecast, a true count of news, proof of official provenance, or approval to issue.

Run on a **local disk**, using Python 3.10 or later (standard library only). Replace both placeholders. Use the capture's Manila calendar day and include the UTC offset.

```sh
python -IB model_trainer/tools/audit_price_news_capture.py --capture "<local run directory>" --as-of "<YYYY-MM-DDTHH:MM:SS+08:00>"
```

An optional `--expected-manifest-sha256 <digest>` compares to a digest you already have. Comparing to a digest you just calculated from the same package is not independent verification. The command does not modify the directory, navigate URLs, load model weights, fit, schedule, publish, or create a receipt. Capture data does not belong in this repository.

## What it checks

The adapter is for the **legacy paired raw DA capture**: a root `manifest.json` with scope `local_raw_source_capture_only`, a matching `started.json`, and `da/` and `news/` file inventories. This format had no explicit source schema version. An unknown declared schema, ambiguous reference, partial or unsupported record, wrong hash, oversized package, late evidence relative to the requested time, or out-of-directory path is rejected. An extended news-only inventory is a different format, not a substitute for a matching paired capture.

- **Raw prices:** The bounded package has up to seven *listed report dates*. Reconcile the latest seven eligible dates and *all* matching PDF links inside the stored Daily Retail Price Range section. Check report receipt, byte length, PDF digest, sidecar page order and nonempty-table-row counts, and recorded parse time. These checks do not re-extract PDF contents. A PDF/date is not a mapped NCR Average observation: no identities, cell values or ready prices are extracted.
- **Raw news:** Re-read the four stored listing pages, enumerate their article links in page order, and reconcile downloaded article receipts, exact source bytes, canonical tag, publisher date tags, sidecar and local capture/ingestion times. Each listing receipt must land on its requested `/category/news/` or numbered `/category/news/page/N/` path. A recorded redirect between the two allowed DA hostnames or to the same path without its final slash is accepted; a different page, category or unrecognized query/fragment is not. Relative article links use the final listing URL. Four successful requests that all land on page one are not four captured pages. Distinct routes do not prove distinct content or archive completeness. Repeated listings do not create additional versions. An unresolved duplicate canonical identity is rejected rather than merged. This is an inventory of downloaded versions, **not** 7/14/30-day counts; four captured pages do not establish complete historical coverage or a clean revision timeline. The saved body checksum is checked against the saved sidecar, but the tool does not re-extract or verify the text/byline against raw HTML. No publisher date is treated as a known feature-ready time.
- **Timing:** Offset-aware local capture, retrieval, parse and ingestion times must not postdate the capture completion or caller's cutoff. All timestamps, including publisher metadata and the command-line cutoff, use `YYYY-MM-DDTHH:MM:SS[.fraction]` with `Z` or a numeric `±HH:MM` offset (hours 00–23, minutes 00–59). UTC and local offsets are compared as instants. Exact equality at the cutoff is allowed; even one microsecond later is not. The audit compares at microsecond precision: extra trailing zeroes are accepted if no information is lost, but a nonzero digit after the sixth decimal place is rejected, never rounded. For example, `.123456000Z` represents the same instant as `.123456Z`; `.123456001Z` is unsupported. Report dates and publisher claims are distinct from recorded observation times. Local timestamps are not trusted timestamps. The capture's own planned cutoff is not the prospective forecast deadline.

Exit 0 means `local_inventory_consistent` for the referenced files in this particular format. Exit 1 means `rejected`; see the single reason. Both results always include `issue_eligible: false`. Per-source unavailable records fail closed. Unreferenced files on disk are not read; extra records declared in the manifest cannot silently pass. The tool assumes an ordinary, stable local filesystem: it does not authenticate the source, transport, operator, review, local clock or upstream completeness.

## Before a future study

1. Predeclare genuinely future issue dates, complete commodity/lead population, fixed candidate and comparator, issue cutoff and scoring rules. Pin the artifacts and obtain an independently verifiable commitment before the first issue. An old schedule, manual invocation or local hash is not prospective evidence.
2. At issue time use only 14 eligible, strictly ordered observations of the same category, name, variant, origin and unit for both arms. Verify age support, source/version, report date, exact official NCR Average row/cell, review and availability by cutoff. Preserve missing or unsupported keys in the denominator. Do not substitute another product or a later report.
3. Prove timely, consecutive, rechecked news listing traversal beyond the lookback, reconcile discovered canonical articles with their exact captured versions, revisions and source-supported dates, and establish when the derived inputs were actually ready. The frozen article model uses **global** publisher-date-plus-one-Manila-day availability and windows `[origin - w, origin)`. It does not use product-specific event judgements. Unknown coverage never means zero news.
4. Only under a separately authorized and committed protocol may a prospective issuer use these inputs. Commit paired forecasts before target outcomes, keep late or failed slots, and evaluate the same matured keys without changing the incumbent. This inventory command never opens that gate.

Run the synthetic suite:

```sh
python -IB -m unittest discover -s model_trainer/tests -p test_capture_audit_cli.py -v
```

## Compare previously captured article versions

The companion command groups observations from one to eight **already completed, paired raw captures** by their exact stored canonical URL. Specify a separately recorded manifest fingerprint for each input (a locally computed fingerprint checks byte consistency, not authorship). Choose an offset-aware cutoff at or after the completion of every supplied capture:

```sh
python -IB model_trainer/tools/audit_news_versions.py --as-of "<ISO time with offset>" --capture "<earlier run>" "<earlier manifest SHA-256>" --capture "<later run>" "<later manifest SHA-256>"
```

The command fully audits each pinned raw inventory before printing anything. A rejected, late-to-the-requested-cutoff, duplicate or incomplete input rejects the entire comparison. The separate news-only capture format is not accepted. The result is deterministic JSON on stdout; no file is written or changed. It retains every observation, even byte-identical repeats. It exposes the captured URLs, raw HTML and saved extracted-body fingerprints, publisher-claimed dates, and local observation and ingestion times. Private query/fragment URLs are not supported. The saved extracted body is hash-checked, **not independently re-extracted from HTML**. A changed page with the same extracted text is evidence of two raw versions, not proof that the articles were equivalent. Identical HTML with a changed saved extraction is flagged separately. Differing canonical URLs are never merged; shared request/final URLs are flagged for review. Tied observation times establish no order.

First/last means **within the supplied inputs only**. The ledger does not reconstruct unobserved revisions, authenticate historical availability, certify archive coverage, calculate the model's 7/14/30-day features, or issue a forecast. No results grant eligibility.

## Review proposed DA news observations without constructing features

Use `review_da_news_inputs.py` to ask whether **every** candidate in a batch matches its exact
archived DA source evidence by the cutoff. This is a private, offline source review, not a price
prediction, news feature, or certification that the publisher wrote the story. Non-DA sources from
a general-news collector do not qualify by labeling themselves DA. The program does not do HTTP,
change a capture, issue a forecast, or export article text.

Use a previously recorded, independently checked manifest SHA-256 for each local capture.
Prepare a UTF-8 JSON document on standard input. The following is the input shape; angle-bracket
values are placeholders, not accepted hashes:

```json
{
  "schema": "foodcast.da_news_source_candidates.v1",
  "candidates": [{
    "manifest_sha256": "<64 lowercase hexadecimal characters>",
    "receipt": "news/article-001.receipt.json",
    "canonical_url": "https://www.da.gov.ph/example-article/",
    "raw_html_sha256": "<exact raw source SHA-256>",
    "saved_extracted_body_sha256": "<exact saved extraction SHA-256>"
  }]
}
```

```sh
python -IB model_trainer/tools/review_da_news_inputs.py \
  --capture "<local run directory>" "<verified manifest SHA-256>" \
  --as-of "<offset-aware timestamp>" < candidates.json
```

A candidate must match a single version from the complete pinned capture audit and supply all five
fields. Repeated observations of one URL on different runs stay separate. All URL hops must use one
article path on the allowed HTTPS DA hosts (permitting the DA hostname alias and one final slash).
The known `/price-monitoring/` index is a *price* source, never an article, even if a listing links to
it and its receipts, raw canonical tag and saved body all agree. This is an exact route rejection,
not a ban on legitimate news slugs containing the word “price”. Archive/navigation and asset routes
are also excluded. This recognizes known non-article routes, not every possible WordPress page type.
Unknown/ambiguous source identity, invalid input, a late capture or any mismatched candidate rejects
the **whole batch**, with no accepted rows. A batch is limited to 1,024 candidates and 1 MiB of JSON.

Exit 0 and `source_observations_matched` mean only that the requested captured evidence agreed.
The receipt retains exact requested/final/canonical URLs, publisher date claims (including null),
observation and ingestion times, and both digests. A publisher timestamp is not proof of feature
availability. The captured four listing pages cannot establish complete archive coverage. Nothing
here emits article counts, certifies a study, activates the news hybrid, or allows issuance.
