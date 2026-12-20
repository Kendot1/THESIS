# Stage one publisher article, not a model input

Use this opt-in helper when a reviewer has chosen a specific ABS-CBN News article. It does not search, scrape a feed, follow links, call a model, write to a database, or approve a product mapping.

From the repository root, inspect the offline plan. It never inspects the output path, makes a publisher request, or writes a capture. Use `-B` as shown to also suppress Python import bytecode caches:

```sh
python -B -m scraper.stage_abs_cbn_article --url "<exact HTTPS ABS-CBN News permalink>" --output "<new private path outside Git>/article.zip"
```

Explicit collection is supported only on POSIX computers, in a private local directory. On Windows, drive letters can refer to network resources: the offline plan works, but `--collect` stops before any path inspection or request. Do not use network-mounted staging directories.

Only add `--collect` if you are authorized to retain that publisher's content. One credential-free HTTPS GET is allowed to the exact `www.abs-cbn.com/news/…` path. Redirects, retries, non-HTML, compressed responses and bodies over 4 MiB are refused. Socket and body-read timeouts apply. The original HTML must have one explicit, correctly ordered html/head/body structure and a single matching canonical link directly in the real metadata head. The collector refuses malformed or unsupported head markup rather than repairing it. Links and dates inside templates, noscript, styles, or body content are not metadata. Use an existing private staging directory you control; existing files and linked directories are never intentionally replaced. No repository should contain the captured bytes.

The ZIP contains `publisher-body.bin` (unexecuted original response bytes) and `receipt.json`. The receipt records the hash and byte length, actual completed retrieval time in UTC, and **unreviewed** publisher publication metadata. A URL date, the retrieval clock, or the file timestamp is not a publication time. Hints come only from article publication meta elements and direct-head JSON-LD. Conflicting exact times, differing date-only fields, or a date-only field that disagrees with the exact instant’s Manila day stay unknown. Missing or malformed hints stay unknown too. A publisher offset of `-00:00` denotes an unknown source-local offset and is not normalized into a known-offset hint; the original evidence is still in the saved bytes. `Z` and `+00:00` are known UTC offsets. This stricter capture policy does not change the existing ingestion parser. Before using a capture, verify the ZIP, byte length and hash; do not open publisher HTML as an active web page. This is a local record, not tamper-proof independent evidence or a claim of historical availability.

This capture cannot be submitted directly as a reviewed weekly article. A separate reviewer must confirm the original, publication evidence, actual availability and exact five-part price-series mapping, record the time that review finished, and bind an immutable review record. Both capture and review must precede the proposed freeze; an old article collected today cannot be backdated. See [verified weekly news](../model_trainer/evaluation/VERIFIED_WEEKLY_NEWS.md) and the [combined receipt](../model_trainer/evaluation/WEEKLY_PRICE_NEWS_RECEIPT.md).

Offline fixtures from the root: `python -B -m unittest scraper.test_stage_abs_cbn_article`. They use synthetic HTML and a mock connection, never a live article.
