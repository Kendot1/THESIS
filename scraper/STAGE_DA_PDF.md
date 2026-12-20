# Keep a DA report whose table cannot be verified

Raw quarantine saves **what was retrieved**, not a price observation. Use it when the strict staging path cannot verify a Daily Price Index document. Strict staging never falls back to quarantine. Neither path admits prices.

Preview the exact-date request from the project root (no network, files, or destination checks):

```sh
python -B -m scraper.stage_da_pdf --report-date 2026-12-20 --quarantine-only --destination /private/da/2026-12-20.quarantine.zip
```

Only for an authorized new capture, add `--collect`. Choose an **existing, private local POSIX directory** you own (mode `0700`), outside Git and not on a network mount. Choose a **new** filename ending in `.quarantine.zip`. Windows supports the offline plan, not raw collection. If the original download is already retained, don't fetch it again just to create this format.

The collector uses the official index and the PDF listed for the requested date, with the same bounded HTTPS policy as strict staging. It does not substitute another date or consult a fallback source. A PDF signature is not evidence that the document's printed date, rows, or units are correct.

The private ZIP contains two inert files (`source-index.bin`, `source-pdf.bin`) and `QUARANTINE.json`. The record gives the listing, listed PDF and final download URLs, completed retrieval time in UTC, and byte counts and SHA-256 fingerprints for both originals. The date is a **listing/filename claim only**. Printed date and publication time stay unknown. No PDF parser runs; no cells or units are checked, no prices are emitted, and `approved_for_ingestion` is always false. There is no strict staging receipt or automatic promotion. An incomplete ZIP or any mismatched member hash is not a complete capture. Keep it out of the database, training data, and production.
