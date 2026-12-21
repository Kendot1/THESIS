# Review a previously identified NCR price cell

Use `scraper.reviewed_ncr_native_cell.inspect_reviewed_ncr_cell` to cross-check **one** independently reviewed source row, not to find prices in a download. It returns a private review observation; it cannot approve a database insert, training example, forecast cutoff, or production update. It never downloads a PDF or calls a database. The existing [header-only checker](STAGE_DA_PDF.md) remains a separate tool.

## Required inputs

The caller supplies the already captured PDF bytes, its report date and canonical DA NCR DPI-AFC URL, an independent SHA-256 pin for the PDF, and a previously approved UTF-8 JSON review bundle with its own independent SHA-256 pin. Pins must come from trusted capture/review records. Computing a fresh digest from whatever file or bundle happens to be present proves nothing about its provenance.

The bundle has five fields:

| Field | Requirement |
| --- | --- |
| `schema` | `foodcast-ncr-native-row-review/v1` |
| `source` | Exact `url`, `printed_date` (ISO date), and `sha256` of the reviewed report. |
| `header` | The full, unmodified result from the existing first-page header checker for those bytes. It must match a new check, including title date, region, retail statistic and column geometry. |
| `row` | The same `source`; one-based `page`, `table` (currently 1), `section_row`, `row`; and exact printed `section`, `commodity`, and `specification` labels. Use an empty string only for a visibly empty specification. |
| `unit` | The same `source`, full reviewed row in `applies_to`, `basis: reviewed_final_note_applies_to_this_row`, `exceptions_reviewed: true`, `unit: PHP/kg`, `note_page`, and `note_text`. A reviewer must have determined that the rule really applies to this row after considering exceptions. A Boolean alone is not that review. |

```python
from scraper.reviewed_ncr_native_cell import inspect_reviewed_ncr_cell

observation = inspect_reviewed_ncr_cell(
    captured_pdf_bytes,
    report_date=reviewed_date,       # datetime.date
    source_url=official_capture_url,
    expected_source_sha256=capture_record_sha256,
    review_bytes=approved_review_json_bytes,
    expected_review_sha256=independent_review_record_sha256,
)
```

The result identifies the source, exact row, price as a decimal string, and unit. `published_at` and `eligible_at_forecast_origin` stay unknown. `approved_for_ingestion` and `approved_for_training` stay false. Do not connect this result to an automated writer or treat the report's printed date as its publication time.

## What it checks, and when to stop

Version 1 supports a ruled, three-column table with a full-width section heading. It verifies the column roles on the target page, matches the section, and checks that the exact commodity/specification pair occurs **once in that section, at the reviewed row**. Imported versus local, or fresh versus frozen, cannot be substituted by matching coordinates alone. It reads only the selected row's price cell, and requires one positive amount with exactly two decimal places.

The supported physical unit rule is the final page's Note (c), “Price per Unit”: “Agri-fishery commodities except egg: Peso per Kilogram.” The rule must be visible below the last native table; unknown or contradictory assignments in that note stop the check. Explicit egg, cooking oil, salt and sugar families are outside this verifier's scope, even if a reviewer accidentally tags them as ordinary kg rows. Generic “P/UNIT” or a package weight is not unit evidence. A different layout, spec, statistic or denominator needs separate review, not a looser fallback.

The amounts in the test suite are invented. From the repository root with `pdfplumber==0.11.9` installed, run:

```sh
python -B -m unittest -v scraper.test_reviewed_ncr_native_cell scraper.test_quarantined_ncr_dpi
```

No original report, private receipt, credentials or network connection is needed for the tests. Passing synthetic tests does not certify a particular market price.

## The listed `Daily-Price-Index-…` edition

Use a **separate** offline entry for a `Daily-Price-Index-Month-Day-Year.pdf` file whose original listing, PDF and cell review have independently retained pins. It accepts exactly one **source-native** identity, not a database product ID:

| `requested_identity` | Required native section | Exact commodity and specification |
| --- | --- | --- |
| `local_well_milled_rice` | Local commercial rice | `Well Milled` / `1-19% bran streak` |
| `local_fresh_chilled_pork_belly` | Pork | `Belly (Liempo), Local` / `Fresh or Chilled` |

```python
from scraper.listed_ncr_native_cell import inspect_listed_ncr_cell

observation = inspect_listed_ncr_cell(
    pdf_bytes, requested_identity="local_well_milled_rice", report_date=reviewed_date,
    listing_url=capture["listing_url"], listing_content=index_bytes,
    expected_listing_sha256=capture["files"]["source-index.bin"]["sha256"],
    listed_pdf_url=capture["listed_pdf_url"], download_url=capture["download_url"],
    expected_source_sha256=capture["files"]["source-pdf.bin"]["sha256"],
    review_bytes=approved_review_json_bytes, expected_review_sha256=independent_review_sha256,
)
```

The independently reviewed UTF-8 JSON must have exactly `schema: foodcast-listed-ncr-native-cell-review/v1`, `source`, `listing`, `header`, `identity`, `row` and `unit`. The source, row and unit shapes are as above. `listing` stores its `url`, `sha256`, byte count `bytes`, `listed_pdf_url` and `download_url`. `header` is the **full** output (including all three cell boxes) from the separate [listing-bound header check](STAGE_DA_PDF.md#verify-a-header-against-its-saved-listing). The function reproduces that result from the pinned originals, not from the filename. The extra identity field is, for example:

```json
{"source_native_id":"local_well_milled_rice","region":"NCR","statistic":"ncr_prevailing_retail","category":"local commercial rice","product":"Well Milled","variant":"1-19% bran streak","origin":"Local","unit":"PHP/kg"}
```

The numbered table and row come from that **edition’s** prior review. The named full-width section must occur once on the target table and the labels must match the reviewed position. Within that section, a split category band, a missing commodity/specification label, a neighboring row with no price-cell glyphs, or an explicit alternative category in the label cells causes a hold rather than an origin guess. Neighboring numeric values are not decoded. This does not establish uniqueness across the entire PDF or identify individual markets. The terminal unit note must print the general peso/kg rule, and the named exceptions for oil, eggs and salt/sugar. A weight in a specification or a generic `P/UNIT` header is not a unit. A different layout, a third commodity, an incomplete review, a source with only a summary, or a changed edition is a **hold**, not permission to infer facts or reuse yesterday’s packet.

The resulting price is a decimal string with source-native labels and provenance only. Neither this tool nor its tests verify a production database mapping, issue-time availability, a fixed market cohort, or a newly added December price. It does not create a sample, receipt or forecast. The original AFC verifier and strict collector are unchanged. Run `python -B -m unittest scraper.test_listed_ncr_native_cell` from the repository root to check the invented examples.

## Hand off a source observation without guessing a FOODCAST series

The cell check stops at the printed document. Before using a row with
[verified prospective price preparation](../model_trainer/evaluation/VERIFIED_PRICE_PREPARATION.md#evidence-input),
keep three separate records:

1. **Source and cell.** Keep the edition’s original and independent pins, the header, the exact section and data-row positions, and the terminal note bound to that row. The listed-file route also needs the original index bytes and recorded URLs. A quarantine plan, a listing hash without its bytes, or a direct AFC capture is not a listing-bound result.
2. **Series mapping.** An independent review must bind that exact native identity and cell to the complete catalogue key: `product_category`, `product_name`, `product_variant`, `origin`, `unit`. Identify the catalogue revision and review record used. Match rice grade and domestic/imported origin, or pork cut, origin and fresh/frozen condition. For example, source `PHP/kg` describes currency and denominator; it is not a database key. Do not simply replace it with `kg`. A reviewed mapping must establish the same currency, denominator and amount, without rescaling. A display name or nonempty `mapping_ref` is not proof of that mapping.
3. **Timing and scope.** Record capture and completed-review instants independently of the printed date. Both must strictly precede any claimed forecast cutoff; first retrieval is not proof of earlier publication. Check that the date is in the authorized development window before handing it to a model evaluation.

If any record is missing or competing mappings remain, keep the row source-only and name the missing evidence. Do not turn it into a database row, training example or historical truth to fill a chart gap.
