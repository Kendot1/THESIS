"""An offline regression gate for the observed-row prefix of a price panel.

Call with an already-loaded, authorized archive and the same canonicalizer used
for the candidate: audit_observed_prefix(raw, cutoff, preprocessor.validate).
Run on a permitted development vintage before allocating or fitting a new
candidate. Do not provide reserved holdout rows. This does not change the
legacy canonicalizer, stored data, bundle inputs, or serving paths.
"""

from datetime import date

import numpy as np
import pandas as pd

SERIES_FIELDS = ("product_category", "product_name", "product_variant", "origin", "unit")
CONTRACT = "observed_price_panel_prefix_v1"


def _date(value):
    if type(value) is date:
        return value
    if not isinstance(value, str):
        raise ValueError("Cutoff must be a report calendar date, YYYY-MM-DD")
    parsed = date.fromisoformat(value)
    if parsed.isoformat() != value:
        raise ValueError("Cutoff must be a report calendar date, YYYY-MM-DD")
    return parsed


def _report_days(frame):
    if "report_date" not in frame:
        raise ValueError("No report calendar dates")
    days = []
    for value in frame["report_date"]:
        if isinstance(value, str):
            days.append(_date(value))
            continue
        if not isinstance(value, (date, np.datetime64)):
            raise ValueError("Invalid report calendar dates")
        value = pd.Timestamp(value)
        if pd.isna(value) or value.tzinfo is not None or value != value.normalize():
            raise ValueError("Report dates must be timezone-naive calendar days")
        days.append(value.date())
    return pd.Series(pd.to_datetime(days), index=frame.index)


def _observed_map(frame, cutoff):
    required = {*SERIES_FIELDS, "report_date", "is_observed", "observed_price"}
    if not required.issubset(frame.columns):
        raise ValueError("Canonical panel lacks observed-row fields")
    observed = frame["is_observed"]
    if not pd.api.types.is_bool_dtype(observed) or observed.isna().any():
        raise ValueError("Canonical panel must identify observed rows with booleans")
    days = _report_days(frame)
    selected = frame.loc[observed & days.le(cutoff), [*SERIES_FIELDS, "observed_price"]]
    records = selected.itertuples(index=False, name=None)
    result = {}
    for day, row in zip(days.loc[selected.index], records, strict=True):
        labels, price = row[:-1], float(row[-1])
        if not all(isinstance(label, str) and label.strip() for label in labels):
            raise ValueError("Missing canonical series identity")
        if not np.isfinite(price) or price <= 0:
            raise ValueError("Invalid canonical observed price")
        key = (*labels, day.date())
        if key in result:
            raise ValueError("Duplicate canonical observed key")
        result[key] = price
    return result


def audit_observed_prefix(raw, cutoff, canonicalize):
    """Compare observed key/value pairs with and without rows after the cutoff.

    Equality is only stability for these supplied bytes, this cutoff, and this
    canonicalizer. It does not prove source publication, reviews, freshness,
    model accuracy, or prospective eligibility. Filled feature inputs are not
    counted as labels. No raw values or identities are emitted.
    """
    cutoff_date = _date(cutoff)
    result = {
        "contract": CONTRACT,
        "report_cutoff_inclusive": cutoff_date.isoformat(),
        "status": "blocked",
        "reason": None,
        "rows_after_cutoff": None,
        "prefix_observed_rows": None,
        "full_panel_observed_rows_through_cutoff": None,
        "historical_keys_lost": None,
        "historical_keys_added": None,
        "historical_prices_changed": None,
    }

    def finish(reason, status="blocked"):
        return {**result, "status": status, "reason": reason}

    cutoff_day = pd.Timestamp(cutoff_date)
    try:
        days = _report_days(raw)
    except (TypeError, ValueError, OverflowError):
        return finish("invalid_raw_report_dates")
    prefix_mask = days.le(cutoff_day)
    result["rows_after_cutoff"] = int((~prefix_mask).sum())
    if not prefix_mask.any():
        return finish("no_raw_prefix_rows")
    if prefix_mask.all():
        return finish("no_later_rows_to_test")
    try:
        prefix_clean = canonicalize(raw.loc[prefix_mask].copy(deep=True))
        before = _observed_map(prefix_clean.reset_index(drop=True), cutoff_day)
    except (TypeError, ValueError, OverflowError):
        return finish("prefix_canonicalization_unreviewable")
    result["prefix_observed_rows"] = len(before)
    if not before:
        return finish("no_observed_prefix_rows")
    try:
        full_clean = canonicalize(raw.copy(deep=True))
        after = _observed_map(full_clean.reset_index(drop=True), cutoff_day)
    except (TypeError, ValueError, OverflowError):
        return finish("full_canonicalization_unreviewable")
    result["full_panel_observed_rows_through_cutoff"] = len(after)
    result["historical_keys_lost"] = len(before.keys() - after.keys())
    result["historical_keys_added"] = len(after.keys() - before.keys())
    result["historical_prices_changed"] = sum(before[k] != after[k] for k in before.keys() & after.keys())
    if any(result[k] for k in ("historical_keys_lost", "historical_keys_added", "historical_prices_changed")):
        return finish("later_rows_changed_historical_observations")
    return finish("no_historical_observation_change_detected", "prefix_stable_only")


def require_observed_prefix_stability(raw, cutoff, canonicalize):
    """Fail before a new candidate when the preflight is blocked or inconclusive."""
    report = audit_observed_prefix(raw, cutoff, canonicalize)
    if report["status"] != "prefix_stable_only":
        raise ValueError(f'Observed-price prefix check blocked: {report["reason"]}')
    return report
