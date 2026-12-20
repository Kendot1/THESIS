"""Exact, complete scored-row admission for retrospective model comparisons."""

from datetime import date, datetime, time
from math import isfinite


def _calendar_day(value):
    if isinstance(value, str):
        if len(value) == 10:
            day = date.fromisoformat(value)
            if day.isoformat() != value:
                raise ValueError("Noncanonical date")
            return day
        value = datetime.fromisoformat(value)
    if isinstance(value, datetime):
        if (value.tzinfo is not None or value.time() != time.min
                or getattr(value, "nanosecond", 0)):
            raise ValueError("Expected a date or naive midnight")
        return value.date()
    if isinstance(value, date):
        return value
    raise ValueError("Missing calendar date")


def _positive_number(value):
    if isinstance(value, bool):
        raise ValueError("Expected a number, not a flag")
    result = float(value)
    if not isfinite(result) or result <= 0:
        raise ValueError("Expected a finite positive price or lead")
    return result


def _score_rows(rows, prediction):
    found = {}
    for row in rows:
        series = row["series"]
        if not isinstance(series, str) or not series.strip():
            raise ValueError("Missing series identity")
        origin, target = _calendar_day(row["origin"]), _calendar_day(row["date"])
        lead = _positive_number(row["horizon"])
        if not lead.is_integer() or (target - origin).days != int(lead):
            raise ValueError("Forecast target date does not match its daily lead")
        key = (series, origin, target, int(lead))
        if key in found:
            raise ValueError("Duplicate scored forecast row")
        _positive_number(row[prediction])
        found[key] = (_positive_number(row["actual"]), _positive_number(row["anchor"]))
    return found


def exact_development_population(left, right, left_prediction="ensemble",
                                 right_prediction="ensemble"):
    """Require identical keys, truth, and anchors with valid predictions on all rows.

    This checks comparability of the supplied rows, not coverage of an external
    frozen population or proof that a forecast was issued prospectively.
    """
    try:
        a = _score_rows(left, left_prediction)
        b = _score_rows(right, right_prediction)
    except (KeyError, TypeError, ValueError, OverflowError):
        return False
    return bool(a) and a == b
