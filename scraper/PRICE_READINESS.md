# Read-only price provenance check

Run this from the repository root on existing local exports before considering a
FOODCAST training run. The command does not obtain a database export, contact DA,
read any secret, load a model, create an artifact, or change a workflow. It emits
one JSON report to stdout. It is independent of the scheduler and of the
holdout's actuals export and scoring procedure.

## 1. Select an exact scope

Provide an inclusive Manila calendar-date range, an explicit timestamp with a
known offset for the cutoff, and one or more exact
"category||product||variant||origin||unit" keys. The quoted example below is
synthetic; use reviewed keys for your own check. Repeat "--series" for more keys.
There is no automatic "all products", inferred origin, variant, or unit.

~~~sh
python -B -m scraper.price_readiness --rows stored-prices.csv --evidence reviewed-pdf-cells.csv --start 2026-12-19 --end 2026-12-20 --cutoff 2026-12-21T12:00:00+08:00 --series "Produce||Fixture Bean||Loose||Local||kg"
~~~

This is intended for a small staging sample: at most 93 days, 30 series, and
4 MiB/30,000 data records per UTF-8 CSV. Every scoped series needs one evidenced
observation on **each** date. The default freshness limit is seven Manila
calendar days relative to the supplied cutoff; "--max-age-days" can set it to
0–31. A later value after a gap does not make the preceding history complete.

Only provide data from an already-authorized local export. Do not turn on
scraping, run the holdout export, request a service key, or modify a stored row
to clear this preflight. Either input can be "-" for stdin, but not both.

## 2. Prepare the two inputs

**Stored prices.** Use the existing stored series fields, with these exact CSV
headers (order does not matter; additional export fields such as "id" are
ignored):

~~~csv
product_category,product_name,product_variant,origin,unit,report_date,price_index,source_pdf
~~~

Prices must be positive plain decimals; dates must use YYYY-MM-DD. A raw DPI
artifact without a reviewed "product_variant" or "origin" is **not** a canonical
stored export. Do not make it one with defaults. Optional "is_observed",
"is_imputed", "observation_kind", and "statistic" columns are checked if
supplied. A flagged copy/fill cannot become an observed label.

**Reviewed PDF cells.** For every exact expected series/date, take the eight
fields above plus these ten:

~~~csv
pdf_report_date,statistic,market,source_unit,pdf_sha256,pdf_page,pdf_cell,mapping_ref,captured_at,reviewed_at
~~~

- Independently open the official NCR **Daily Price Index**. Record the date in
  the PDF, the exact prevailing-retail cell value as "price_index", "NCR" as
  "market", and "ncr_prevailing_retail" as "statistic". Never use Daily Retail
  Price Range market values or its averages. Match the exact known original
  HTTPS URL in "source_pdf"; no queries, signed links, redirects, or guessed
  aliases. Old and revised documents are not interchangeable.
- Preserve the SHA-256 of the exact PDF bytes, the page number (one-based), a
  unique precise cell reference (e.g. "table1:R17:prevailing"), and a reference
  to the independent canonical mapping and review. Use the same exact daily
  PDF version across all scoped series that day, and do not map a cell onto
  multiple series. No unit conversion or origin guess is accepted here; a
  generic P/unit heading alone does not establish a price per kg or a Local
  origin. "source_unit" is the independently reviewed physical unit.
- Record the actual first capture and completed review instants as offset-aware
  ISO timestamps (e.g. "2026-12-20T20:00:00+08:00"). Both must be strictly before
  the selected cutoff. Do not use a URL day or the current retrieval of an old
  report as supposed evidence it was available during a past forecast window.

The command validates consistency with these supplied attestations, not their
authenticity. It does not fetch/have the original PDFs or verify a recorded
digest, report cell, or review on its own. A passing report is not chronological
source certification, a model training approval, or a publication approval.

## 3. Read the result

- **0 / "evidence_consistent_for_review":** All scoped rows match the supplied
  evidence and freshness policy. Separately verify original PDFs/review
  evidence and the independent training or publication gates.
- **1 / "blocked":** One or more evidence, coverage, price, date, unit, or age
  gates failed. Omitting "--evidence" still checks the local stored rows and
  reports missing evidence; it cannot return a pass.
- **2 / "blocked":** Invalid input, malformed CSV, or invalid scope.

"latest_exact_stored_report_date" is only a date from stored rows, not a
freshness signal on its own. "latest_fully_evidenced_report_date" requires every
scoped series on that day; "continuous_evidence_through" stops at the first gap.
The report includes affected-series/date counts and per-series reasons.
An older report URL attached to a later row is a **suspected copy**, not a claim
about how it was produced. Repeated numerical prices on independently reviewed
days do not indicate copying. Input hashes identify which local CSV bytes were
checked; raw rows, URLs, prices, and filenames are not printed.

Run the targeted, offline fixture suite with:

~~~sh
python -B -m unittest -v scraper.test_price_readiness
~~~
