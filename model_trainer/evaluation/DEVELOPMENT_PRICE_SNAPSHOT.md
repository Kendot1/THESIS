# Point-in-time price development snapshot

This is an offline adapter for already-authorized development data, not a
training command, a price collector, a prospective holdout scorer, or a
production forecast service. It does not load weights, issue a forecast,
fetch a source, write an artifact, or use a database client.

## Prepare the review snapshot

Use DataFrames with the canonical price columns and independently reviewed
PDF-cell evidence required by the verified prospective preprocessor. Supply
only authorized input. Do not load sealed actuals to feed this command.
Example scope and product names below are fictional.

~~~python
from data.preprocessor import DataPreprocessor
from evaluation.development_price_snapshot import prepare_development_snapshot

panels, report = prepare_development_snapshot(
    DataPreprocessor(),
    raw=authorized_development_prices,
    reviewed_cells=authorized_reviewed_pdf_cells,
    origins=[
        {"origin": "2026-01-30", "feature_cutoff": "2026-01-30T22:00:00+08:00"},
    ],
    declared_series=["Produce||Fixture Bean||Loose||Local||kg"],
    history_start="2026-01-24",
    development_start="2026-01-30",
    development_through="2026-03-01",
    label_cutoff="2026-03-02T22:00:00+08:00",
)
~~~

Every supplied origin needs its own exact Manila calendar day and
offset-aware cutoff. Do not prepare a later input snapshot and reuse it at
earlier origins. The adapter calls the verified preprocessor separately for
each origin with only authorized source days through that date. Reviewed
PDF evidence is still admitted strictly before the specific cutoff. The
price report's calendar date does not establish its publication,
capture, ingestion, or review time. The optional physical-unit registry
policy is recorded by the newer preprocessor when present and is bound to
the input snapshot hash; the adapter must not claim that check if absent.

The fixed reserved boundary is October 6, 2026. A caller-supplied
"reserved_from" can move it earlier, never later. Reserved or out-of-scope
records do not reach the preprocessor. The label cutoff is independent
of the feature cutoffs, must not extend beyond the start of the reserved
period, and closes only report days strictly before its Manila calendar
day. Review timing remains separately enforced for those labels.

A narrow series declaration must not hide a conflicting source-to-series mapping.
Within the supplied, authorized development evidence, the snapshot compares
physical cell references (PDF digest, page and cell) to **all five** canonical
identity fields, including the registered physical unit. If eligible reviews
assign the same cell to conflicting identities or report days, each affected
declared identity loses that day when both reviews are available, whether the
rival series was declared or not. This check reads mapping metadata, not prices;
a missing rival amount cannot resolve a contradiction. Unrelated cells and
dates stay available.

An explicitly unrequested unit is excluded before its price is processed.
A raw row with a genuinely missing unit may advance only when one eligible
same-stem, same-day receipt matches its exact source URL and unambiguously
supports a declared unit. The verified preprocessor then checks its value and
provenance. The declaration itself cannot break a tie between kilograms and
pieces, even when their physical cells are different. The cutoff audit reports
affected identity/days and unresolved raw-unit rows when nonzero.

A nonempty `mapping_ref` is a reference to independently checked evidence.
It does not prove that a source-native label was mapped to the correct five
model fields (category, product, variant, origin and physical unit). An offline
source-cell receipt is not that crosswalk. If the crosswalk or its timing cannot
be established, do not submit that observation. This collision check cannot
detect rival claims absent from the authorized evidence supplied.

## Terms of comparison

- Target geometry is the tracked V3 "daily7_fullweek4_fullmonth1":
  seven next-day steps, four full next Monday–Sunday weeks, one full
  next calendar month. Do not use rolling-serving or calendar point
  prices as equivalent evidence.
- This **development** adapter imposes a stricter label coverage rule:
  it requires verified observed prices for **every** calendar day in the
  target. A missing day, a partially closed period, a filled feature
  value, or a known label after the cutoff cannot become an actual.
  The expected keys are retained even when unscorable.
- The reference is simple persistence: the last independently reviewed
  observed price in the exact full series available by the origin's
  cutoff. Its default maximum age is seven days. It is not a predicted
  weekly curve. Error metrics are reported separately by horizon.

No frozen candidate is assumed. If an independent reviewer has already
verified an originally available **development-only** frozen candidate,
pass its exact CSV bytes and independent receipt. Do not generate a new
historical file to fill missing evidence. The receipt fields are:

~~~text
policy = independently_reviewed_frozen_development_v1
target_definition = daily7_fullweek4_fullmonth1
forecast_sha256 = digest of exact candidate CSV bytes
model_id = independently reviewed candidate identifier
model_metadata_sha256 = reviewed fixed model metadata digest
original_availability_verified = true
development_only_verified = true
independent_review_ref = independent verification record reference
~~~

The CSV columns are:

~~~text
series,origin,forecast_horizon,forecast_step,target_period_start,target_period_end,feature_cutoff,frozen_at,input_panel_sha256,anchor,prediction,prediction_status,status_reason
~~~

Use the exact reference keys and cutoff, not nearest dates or a partial
product name. The input snapshot hash and anchor must match the reviewed
origin panel we prepared. A candidate must be frozen by the origin's
cutoff, and no earlier than the verified inputs it claims to include.
Use "active", "fallback", or "missing"; a fallback must equal the same
reference anchor, and missing/fallback rows require a reason. Supplied
candidate rows must have a verified positive anchor. Leave rows without
one out of the optional artifact rather than inventing an anchor; the
adapter still preserves their expected keys in its report.
Candidate comparison is withheld if the artifact lacks any otherwise
eligible matched target. Persistence metrics and the reason counts
remain available. Nothing is scored or compared on a reserved target.

The adapter validates the input bytes and consistency with supplied
attestations. It cannot independently authenticate PDF availability,
candidate model metadata, or original issuance. The report is descriptive
development evidence and never authorizes training, activation, or
publication. A run with no verified data has no scorable keys, not zero
error.

Targeted no-fit checks from "model_trainer":

~~~sh
python -B -m unittest discover -s tests -p test_development_price_snapshot.py -v
~~~
