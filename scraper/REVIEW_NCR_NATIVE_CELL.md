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
