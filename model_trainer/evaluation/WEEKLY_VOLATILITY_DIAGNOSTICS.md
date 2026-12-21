# Matched weekly movement diagnostics

This no-fit development check compares supplied forecasts, never runs a model.
Use it only on an authorized development cohort. It cannot establish original
issuance, news causality, improved model accuracy, or readiness to ship. Do not
load reserved actuals, production tables, or dated replays presented as live
forecasts.

## Run on a fixed comparison set

1. Before seeing outcomes, retain the complete declared exact series and issue
   origins, weekly target definition, material price-move threshold for each
   series in PHP per recorded physical unit, relative amplitude tolerance,
   and the metrics and error budgets in the review plan.
2. Use the report from [the verified development price adapter](DEVELOPMENT_PRICE_SNAPSHOT.md)
   with the current physical-unit registry, and independently reviewed original
   development forecast artifacts for the candidate and price-only reference.
   Verify both exact artifact bytes, input receipts and model/run provenance
   separately. For a news-aware candidate, confirm its reviewed
   [combined input receipt](WEEKLY_PRICE_NEWS_RECEIPT.md) is the actual frozen
   input, including news usable strictly before freeze. This function does not
   authenticate either forecast artifact or the news receipt.
3. Pass the artifacts' already reviewed *weekly* rows in memory. Use all four
   full future Monday–Sunday weekly means per series and issue origin. Do not
   convert a daily endpoint or any rolling week into a weekly mean here.

~~~python
from evaluation.weekly_volatility_diagnostics import compare_weekly_volatility

report = compare_weekly_volatility(
    reviewed_development_price_report,
    candidate_rows=reviewed_candidate_weekly_rows,
    price_only_rows=reviewed_price_only_weekly_rows,
    material_move_by_series={"Produce||Fixture Bean||Loose||Local||kg": 5.0},
    amplitude_tolerance=0.20,
)
~~~

The example threshold and tolerance are fictional, not default market rules.
The exact row key is `series`, `origin`, `forecast_horizon`, `forecast_step`,
`target_period_start`, and `target_period_end`. Use ISO dates, literal `weekly`,
a typed integer step, and all five series fields including origin and canonical
physical unit. Forecast rows also carry `feature_cutoff`, `frozen_at` (explicit
offsets), `input_panel_sha256`, `anchor`, `prediction`, `prediction_status`, and
`status_reason` for fallback/missing. Use numeric prices, not CSV strings.
A missing prediction carries null; an explicit fallback must equal the verified
persistence anchor and remains visible in coverage. If no anchor is verified,
leave its forecast out rather than inventing one. This helper checks alignment
to the same price input panel and anchor, and freeze after all reviewed price
inputs but no later than the origin cutoff.

For truth, every Monday–Sunday day must be independently reviewed and the whole
week closed by the label cutoff. Imputed values, missing truth or anchor, and
missing candidate or reference forecasts do not reduce the denominator: any gap
withholds all model metrics and keeps the expected/matched coverage counts.
Extra, malformed or duplicate keys are rejected. A scope crossing the reserved
boundary is rejected before inspecting target or forecast values.

## What is matched?

The four forecasts for each origin and model are matched by the five-part product series and the same complete calendar weeks. Their observed target is the mean of seven reviewed daily **NCR product-level index values**, not the mean for a fixed set of retail markets. `market = NCR` names a region, not a market ID. A PDF cell and edition identify the published value; they do not identify which markets contributed to it. Even an unchanged count of reporting markets would not establish that they were the same markets.

The strict diagnostic’s `target_price_basis` describes the seven-day label it **requires**, even when a report is withheld. It is not a statement that seven prices were found. Check `coverage.complete_reviewed_truth` and `status` to see whether the required labels and forecasts were present.

The older direct-versus-active [period comparison](compare_horizon_periods_active.py) requires the incumbent’s **forecast path** to span the full period, not seven days of observed prices. A week can qualify with four observed days. The two observed period means must agree within absolute tolerance `1e-8` (`rtol=0`); the two lists of contributing dates are not compared. Its scores do not establish seven-day-complete actuals or a fixed market cohort.

A change in the published series, or an error against it, is meaningful for that index. It cannot by itself establish a price change at the same markets or show that the model captures within-market volatility. A separate [two-date market comparison](../../audits/market_cohort/README.md) needs matching, independently reviewed market rows for the same product, unit and statistic; it neither reconstructs the index nor supplies model labels.

## Read the results

- Weekly level MAE is in PHP per recorded unit, reported separately for each
  series. There is no pooled price error across incompatible units.
- The last origin-known observed price to week one is separate from the three
  week-to-week movements *within the same four-week path*. A forecast can get
  the first move right while its subsequent weekly curve stays flat.
- A material actual move has absolute change at least the declared threshold.
  Directional accuracy counts any nonzero forecast in the correct direction;
  a material directional hit must also reach the threshold. Actual move counts
  and material hits are split by up and down. The magnitude MAE
  on material changes ignores direction by definition; check it together with
  reversals and signed movement MAE (absolute error of the signed change).
- On actual material moves, opposite-sign forecasts are reversals. Otherwise,
  the magnitude ratio below `1 - tolerance` is undershoot, above `1 + tolerance`
  is overshoot, and inclusive bounds are proportionate. Zero is undershoot.
- On actual steady moves (below threshold), a forecast at or above the threshold
  is a false movement. An undefined rate is null, not zero. Four-week ranges are
  max minus min, and a below-threshold range on a material actual path flags a
  practically flat forecast. Neither extra range nor a larger change is a win
  without lower error or better direction and proportionate movement.

## Development review rubric (not an automatic gate)

- Require 100% of predeclared matched keys, inspect fallback counts against the
  predeclared budget, and have sufficient independent up, down and steady weeks
  before interpreting rates. Report unique observed weeks: neighboring issue
  origins reuse target weeks, so these row-weighted diagnostics are not
  independent trials. Check gains on predeclared non-overlapping blocks and
  separately inspect volatile and quiet periods rather than generalizing a
  single seasonal replay.
- Look for improved **within-path** material direction and movement/magnitude
  error against the same-key price-only and persistence references. Check
  undershoot, overshoot, and reversals separately; one can improve while another
  worsens. A gain limited to the initial anchor-to-week-one jump does not show
  that the weekly trajectory responds better.
- Hold if level MAE, reversals, or false movements on steady weeks breach the
  predeclared error budgets. If coverage, baselines, review-time evidence, or
  either movement cohort is insufficient, say indeterminate. Do not widen
  tolerances, drop difficult keys, or inject noise to make the curve look active.
- Treat historical or reused development results as descriptive. A candidate
  still needs independent, genuinely prospective evidence and the existing
  release review; this report does not choose a model, spend a fit budget, or
  authorize release.

Run the synthetic no-fit suite from `model_trainer`:

~~~sh
python -B -m unittest discover -s tests -p test_weekly_volatility_diagnostics.py -v
~~~
