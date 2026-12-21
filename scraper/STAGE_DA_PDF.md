# Keep a DA report whose table cannot be verified

Raw quarantine saves **what was retrieved**, not a price observation. Use it when the strict staging path cannot verify a Daily Price Index document. Strict staging never falls back to quarantine. Neither path admits prices.

Preview the exact-date request from the project root (no network, files, or destination checks):

```sh
python -B -m scraper.stage_da_pdf --report-date 2026-12-20 --quarantine-only --destination /private/da/2026-12-20.quarantine.zip
```

Only for an authorized new capture, add `--collect`. Choose an **existing, private local POSIX directory** you own (mode `0700`), outside Git and not on a network mount. Choose a **new** filename ending in `.quarantine.zip`. Windows supports the offline plan, not raw collection. If the original download is already retained, don't fetch it again just to create this format.

The collector uses the official index and the PDF listed for the requested date, with the same bounded HTTPS policy as strict staging. It does not substitute another date or consult a fallback source. A PDF signature is not evidence that the document's printed date, rows, or units are correct.

## How raw quarantine chooses the report

For the requested date, the official year’s **Daily Price Index** section must identify one distinct official PDF. The captured `Month-Day-Year-DPI-AFC.pdf` and `Daily-Price-Index-Month-Day-Year.pdf` layouts require matching visible link text and filename dates, including the expected uploads year/month. The older `Month-Day-Year-DPI.pdf` raw-only layout still permits a non-date label, but not a contradictory date. Duplicate links to the identical URL are harmless. Two different candidate URLs, a wrong report family on the requested row, conflicting dates, or an ambiguous section stop before the PDF request. A corrected or annotated link clearly naming that date is treated as competing evidence, not silently ignored; it cannot qualify solely from a date mentioned in its text. A hidden/template date or section cannot establish the match, and a hidden help heading cannot end a visible index section. Visible subordinate headings such as “Revised daily reports” remain in scope; a visible peer/higher heading or the exact title of a different known report series ends the index section. Visibility here means static HTML signals (for example, a `hidden` attribute or inline `display:none`), not a browser-computed stylesheet. The separate Daily Retail Price Range table is not a substitute. No URL is constructed as a fallback. This selection says nothing about the PDF's printed date, units, prices, publication time or suitability for training. The strict collector's own rules are unchanged.

The private ZIP contains two inert files (`source-index.bin`, `source-pdf.bin`) and `QUARANTINE.json`. The record gives the listing, listed PDF and final download URLs, completed retrieval time in UTC, and byte counts and SHA-256 fingerprints for both originals. The date is a **listing/filename claim only**. Printed date and publication time stay unknown. No PDF parser runs; no cells or units are checked, no prices are emitted, and `approved_for_ingestion` is always false. There is no strict staging receipt or automatic promotion. An incomplete ZIP or any mismatched member hash is not a complete capture. Keep it out of the database, training data, and production.

## Inspect a retained NCR weekday-title header without changing quarantine

The offline Python function `scraper.quarantined_ncr_dpi.inspect_quarantined_ncr_dpi(pdf_bytes, requested_date, source_url, expected_sha256)` accepts an existing PDF in memory, a `datetime.date`, its canonical DA `Month-Day-Year-DPI-AFC.pdf` URL, and the SHA-256 from the original capture. It never downloads a file. Supply the recorded digest, not a new digest computed from potentially changed bytes.

It checks the exact first-page NCR title, calendar date and weekday, wet-market retail caption and the three column headings in their own ruled cells. A pass returns header evidence only. Failure names the gate and does not relax it. Neither result writes a receipt, parses observations, establishes a commodity’s physical unit or publication time, or changes quarantine, strict staging, the database or model. Other report layouts are outside this check; the existing explicit-field staging and raw quarantine commands are unchanged.
