# Paired weekly price-only / price-plus-news experiment inputs

This opt-in adapter prepares numeric inputs for a **future development experiment**. It does not train a model, compute forecasts, score validation, change the default trainer, or touch a database. The existing trainer uses a different daily price target and feature contract; do not feed these weekly rows to it as if they were daily prices.

## What each arm receives

For each exact product/variant/origin/unit series, both arms get the same ordered keys: issue date, weekly lead 1–4 and the four complete future Monday–Sunday periods under the V3 target definition. The price-only inputs are the last independently observed price available before freeze, its age in days, the net move and mean absolute daily move over seven consecutive observed days ending there (six transitions), and the lead week. The price-plus-news arm adds exactly one column, reviewed article presence during the prior seven complete Manila days. It does not invent sentiment, news volume, prices, or volatility.

A positive presence is evidence of one or more admissible articles, not complete news coverage. Zero requires the existing independent declared-archive absence proof. Unknown never becomes zero. Seven days must be actually observed, not merely forward-filled. If one required key is unavailable, neither arm gets a partial, easier cohort. A binary news comparison also needs both a confirmed presence and a confirmed absence across distinct training origins in each declared series. Repeating one issue date across four forecast leads does not count as four independent news observations.

## Prepare without exposing validation outcomes

1. Before examining validation outcomes, predeclare the exact physical series and origins, history boundary, maximum anchor age, training label cutoff and earliest reserved date. Use the actual approved boundary even if earlier than the global V3 limit. Use authorized records only; never load the sealed holdout to find out whether an experiment looks promising.
2. Retain each origin's `combined_input_sha256` from the independently reviewed [weekly price/news receipt](WEEKLY_PRICE_NEWS_RECEIPT.md). For the exact training series/origins, set the price report's development ceiling to the last training origin's fourth weekly end. Independently retain `report["label_panel"]["label_panel_sha256"]` from [the priced development snapshot](DEVELOPMENT_PRICE_SNAPSHOT.md) with `include_label_panel_sha256=True`, the same history scope and the agreed label review cutoff. That digest binds the source and PDF cell/review evidence as well as observed and working prices. Existing callers need not request it. Recomputing a digest after seeing outcomes does not prove that the evidence was available earlier.
3. All four target weeks for every training origin must close before validation begins. The training label snapshot must be old enough to contain those closed weeks, but must itself precede the first validation freeze. Each validation issue reads price history only through its own date; no future validation label is returned. All training **and validation target ends** must remain before the reservation.

```python
from evaluation.weekly_experiment_frames import prepare_paired_weekly_frames

result = prepare_paired_weekly_frames(
    preprocessor, authorized_prices, independently_reviewed_cells,
    declared_series=exact_series, history_start=history_start,
    training_origins=training_plan, validation_origins=validation_plan,
    training_labels_as_of=training_label_review_cutoff,
    training_label_panel_sha256=retained_training_label_digest,
    reserved_from=first_reserved_day,
    news_receipts=reviewed_news, absence_receipts=reviewed_archive_absences,
)
```

Each plan entry has exactly `origin`, `feature_cutoff`, `frozen_at`, and its separately retained `combined_input_sha256`. The function re-runs the existing receipts against those pins. A pin mismatch is an error. Missing evidence or no training news contrast withholds all matrices and reports the reason. On a complete fixture, `by_series[series]["training"]` contains `keys`, `price_only`, `price_news`, and aligned `labels`; `["validation"]` contains only keys and feature rows. Read the explicit `feature_columns` for each arm. Do not use labels, hashes or identity metadata as predictors or pool PHP-per-piece errors with PHP-per-kilogram errors.

Even a complete matrix is not a fit approval or proof of enough independent weeks. Before any future fitting, independently establish evidence timing, sufficient history and sample size, the fit budget, estimator settings, and a plan for comparing both arms with persistence on the same keys. Freeze any resulting development predictions before separate scored evaluation. A synthetic pass says nothing about current market accuracy or the production price-news model.

Targeted check from `model_trainer`: `python -B -m unittest discover -s tests -p test_weekly_experiment_frames.py -v`.
