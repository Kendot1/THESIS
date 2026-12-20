# Verified prospective price preparation

Use this opt-in, **no-fit** path for a new candidate only. The legacy
"DataPreprocessor.validate()" contract remains the default for existing model
bundles, training commands, local preview, and serving. This change neither
activates a candidate nor changes any stored model or forecast.

## Prepare one origin

From the model trainer environment, with already-loaded, authorized
development-only pandas DataFrames:

~~~python
from data.preprocessor import DataPreprocessor

panel, audit = DataPreprocessor().prepare_verified_prospective(
    raw=authorized_price_rows,
    reviewed_cells=independently_reviewed_pdf_cells,
    available_through="2026-12-20T22:00:00+08:00",
)
~~~

The cutoff above is a format example, not a proposed historical issue. Call
this for **each** authorized development origin with its original cutoff. Do
not prepare one later panel and slice it for earlier origins. Do not supply
sealed or otherwise reserved holdout rows. This path can run without any
database or model clients and does not use credentials, fit a model, generate
forecasts, write files, or invoke an issue or publication workflow. Importing
the existing data package still uses its normal configuration initialization.

## Evidence input

The raw frame has the canonical existing fields:
"product_category", "product_name", "product_variant", "origin", "unit",
"report_date", "price_index", and "source_pdf". "report_date" is a Manila
calendar date. If present, the optional observed/imputed labels must support
an actual observation. An older PDF is never evidence for a copied value
assigned to a subsequent report date.

The reviewed PDF-cell frame has the same key/date/source/price fields, with
the independently reviewed canonical physical "unit", plus:

| Evidence field | Required meaning |
| --- | --- |
| "pdf_report_date" | Report date visually verified in the PDF header |
| "market", "statistic" | "NCR" and "ncr_prevailing_retail" from the official Daily Price Index, not an average or a Retail Price Range PDF |
| "source_unit" | Independently verified physical source denominator, matching "unit" through the explicit registry; generic P/unit is not evidence |
| "pdf_sha256", "pdf_page", "pdf_cell" | Digest of the reviewed PDF revision, page, and unique cell reference |
| "mapping_ref" | Record of the independently checked source-to-canonical series mapping |
| "captured_at", "reviewed_at" | Actual recorded capture and completed review with explicit UTC offsets; both strictly before the cutoff and in chronological order |

A receipt is for the **exact** product, variant, origin, date, document, and
price in the candidate row. Only that receipt may resolve a missing unit.
The versioned NCR DPI registry currently allows only kg, piece, liter, and
the tracked 350 mL, 500 mL, and 1,000 mL package denominations, with explicit
equivalent spellings from the [DPI source mapping](../../scraper/build_daily_price_index_sql.py).
A generic raw heading such as P / unit is missing, not a physical denominator
for either receipt field. Bare mL, bottle, pack, and unregistered package
sizes are withheld even if both receipt fields agree. Registered milliliter
package prices retain their published amounts and distinct units, with no
conversion to a liter series.
The receipt, not a product name or origin label, supplies the unit. The
preparation audit reports the same-row policy and the physical registry version.
No other day's unit, legacy product-specific default, or sole unit in a
future panel may decide the row's unit. An explicit unit that disagrees with
the receipt, competing reviewed cells, reused cells, and duplicate eligible
raw rows are withheld. A later reviewed version does not enter an earlier
cutoff's admissible evidence. Neither a report date nor a dated PDF filename
establishes historical source publication, ingestion, or review time.

The caller must verify the PDF digest, cell, mapping, and recorded capture and
review evidence independently. This method checks consistency with supplied
attestations; it does not fetch or authenticate the PDF or certify completeness.
A preparation error or excluded row is not fixed by editing dates or guessing
units. When later report rows are supplied for a counterfactual development
check, the existing observed-prefix guard blocks any rekeyed or rewritten
historical observations before the panel is returned.

## What the prepared panel means

A returned panel contains only admitted observations as truth. The standard
bounded causal fill can still supply feature inputs for missing dates inside a
series; filled rows do not gain "observed_price", an observation flag, or
review evidence. The audit includes rejection counts and the cutoff and
keeps training and publication authorization false. Check actual coverage,
freshness, eligibility, and holdout policy separately before any new work.

Targeted offline tests from "model_trainer":

~~~sh
python -B -m unittest discover -s tests -p test_verified_price_inputs.py -v
python -B -m unittest discover -s tests -p test_observed_panel_prefix.py -v
~~~
