"""No-fit, point-in-time development snapshot and paired price evaluation.

The caller supplies already-authorized price and independently reviewed evidence
in memory. This module does not fetch, fit, infer, or issue a forecast.
"""

from collections import Counter, defaultdict
import csv
from datetime import date, datetime, time, timedelta, timezone
from hashlib import sha256
import json
from math import fsum, isfinite
import re

import pandas as pd

from .frozen_holdout import PHILIPPINE_TIME, calendar_date, csv_rows, error_metrics
from .prospective_horizons_v3 import CLOSED_HOLDOUT_START, STEPS, TARGET_DEFINITION, target_bounds
from .verified_price_inputs import (
    IDENTITY, RAW_FIELDS, REVIEW_FIELDS, UNIT_POLICY, _identity as _review_identity,
    _missing_unit, _observed_candidate, _review_metadata_ok, _time, _unit,
)

KEY_FIELDS = (
    "series", "origin", "forecast_horizon", "forecast_step",
    "target_period_start", "target_period_end",
)
FORECAST_FIELDS = {
    *KEY_FIELDS, "feature_cutoff", "frozen_at", "input_panel_sha256", "anchor",
    "prediction", "prediction_status", "status_reason",
}
SERIES_FIELDS = (*IDENTITY, "unit")
AUDIT_CONTRACT = "foodcast_reviewed_development_snapshot_v1"
LABEL_POLICY = "all_period_days_independently_reviewed_before_label_cutoff"
CANDIDATE_POLICY = "independently_reviewed_frozen_development_v1"
PROOF_FIELDS = (
    "source_pdf", "reviewed_pdf_sha256", "reviewed_pdf_page", "reviewed_pdf_cell",
    "unit_mapping_ref", "unit_evidence_captured_at_utc", "unit_evidence_reviewed_at_utc",
)
HASH = re.compile(r"[a-f0-9]{64}")
CLOCK = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}"
    r"(?:\.[0-9]{1,6})?(?:Z|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])",
)
UNKNOWN = {"", "unknown", "unspecified", "none", "null", "n/a", "nan", "-", "?", "p/unit", "per unit", "unit"}


def _instant(value):
    if not isinstance(value, str) or not CLOCK.fullmatch(value) or value.endswith("-00:00"):
        raise ValueError("Use an explicit ISO timestamp and known UTC offset")
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc)


def _day(value):
    if isinstance(value, str):
        return calendar_date(value)
    if type(value) is date:
        return value
    if isinstance(value, datetime) and value.tzinfo is None and value.time() == time.min \
            and not getattr(value, "nanosecond", 0) and not pd.isna(value):
        return value.date()
    raise ValueError("Invalid report calendar date")


def _identity(series):
    if not isinstance(series, str):
        raise ValueError("Declare an exact five-part series")
    parts = tuple(series.split("||"))
    if len(parts) != 5 or any(
        len(value) > 128 or value != value.strip() or not value.isprintable()
        or value.casefold() in UNKNOWN or "|" in value for value in parts
    ):
        raise ValueError("Declare an exact five-part series with known labels and unit")
    return parts


def _price(value):
    if pd.api.types.is_bool(value):
        raise ValueError("Invalid nonnumeric price")
    number = float(value)
    if not isfinite(number) or number <= 0:
        raise ValueError("Invalid positive price")
    return number


def _select_scope(frame, declared, history_start, through, reserve, *, raw=False):
    positions, canonical_days, reasons = [], [], Counter()
    stems = {k[:-1] for k in declared}
    for i, (value, *parts) in enumerate(frame[["report_date", *SERIES_FIELDS]].itertuples(index=False, name=None)):
        try:
            day = _day(value)
        except (TypeError, ValueError, OverflowError):
            reasons["invalid_report_date"] += 1
            continue
        if day >= reserve:
            reasons["reserved_holdout_day"] += 1
        elif day > through:
            reasons["after_development_ceiling"] += 1
        elif day < history_start:
            reasons["before_authorized_history"] += 1
        else:
            stem, unit = tuple(parts[:-1]), parts[-1]
            if (not all(isinstance(v, str) for v in stem) or stem not in stems
                    or (*stem, _unit(unit)) not in declared and not (raw and _missing_unit(unit))):
                reasons["outside_declared_identity"] += 1
                continue
            positions.append(i)
            canonical_days.append(day.isoformat())
    out = frame.iloc[positions].copy()
    out["report_date"] = canonical_days
    return out, dict(sorted(reasons.items()))


def _date_from_dpi_filename(name):
    stamp = re.search(r"([A-Za-z]+)-(\d{1,2})-(\d{4})", name)
    if stamp:
        try:
            return datetime.strptime(" ".join(stamp.groups()), "%B %d %Y")
        except ValueError:
            pass
    return pd.NaT


def _mapping_claims(reviews, declared, beginning, through, reserve):
    """Read non-price mapping claims only, never a competing series' value."""
    indices = []
    relevant_refs = set()
    stems = {key[:-1] for key in declared}
    for i, raw_day in enumerate(reviews["report_date"]):
        try:
            day = _day(raw_day)
        except (TypeError, ValueError, OverflowError):
            continue
        if not beginning <= day <= through or day >= reserve:
            continue  # No other field, even evidence, beyond authorized dates.
        stem = tuple(reviews[k].iat[i] for k in IDENTITY)
        if not all(isinstance(v, str) for v in stem):
            continue
        ref = tuple(str(reviews[k].iat[i]) for k in ("pdf_sha256", "pdf_page", "pdf_cell"))
        indices.append((i, day, stem in stems, ref))
        if (*stem, _unit(reviews["unit"].iat[i])) in declared:
            relevant_refs.add(ref)

    fields = tuple(k for k in REVIEW_FIELDS if k != "price_index") + tuple(
        k for k in ("is_observed", "is_imputed", "observation_kind") if k in reviews)
    claims = []
    for i, day, matching_stem, ref in indices:
        if not matching_stem and ref not in relevant_refs:
            continue
        row = {k: reviews[k].iat[i] for k in fields}
        stem, unit = _review_identity(row), _unit(row["unit"])
        try:
            captured, reviewed = _time(row["captured_at"]), _time(row["reviewed_at"])
            pdf_day = _day(row["pdf_report_date"])
        except (TypeError, ValueError, OverflowError):
            continue
        if (stem is not None and unit is not None and _unit(row["source_unit"]) == unit
                and _observed_candidate(row)
                and _review_metadata_ok(row, day, pdf_day, captured, reviewed, _date_from_dpi_filename)):
            claims.append((day, reviewed, (*stem, unit), ref, row["source_pdf"]))
    return claims


def _scoped_mappings(raw, reviews, claims, declared, cutoff, through):
    by_cell, by_stem = defaultdict(set), defaultdict(list)
    declared_stems = {key[:-1] for key in declared}
    for day, reviewed, key, ref, url in claims:
        if day <= through and reviewed < cutoff:
            ident = (day.isoformat(), *key)
            by_cell[ref].add(ident)
            if key[:-1] in declared_stems:
                by_stem[ident[:-1]].append((ident, url))
    blocked = {ident for hits in by_cell.values() if len(hits) > 1 for ident in hits if ident[1:] in declared}

    def exact(day, pieces):
        return (day, *pieces[:-1], _unit(pieces[-1]))

    audit = {}
    if blocked:
        keep = [exact(day, parts) not in blocked for day, *parts in
                reviews[["report_date", *SERIES_FIELDS]].itertuples(index=False, name=None)]
        reviews = reviews.loc[keep]
        audit["conflicting_source_cell_identity_days_withheld"] = len(blocked)
    keep, unresolved = [], 0
    for day, url, *parts in raw[["report_date", "source_pdf", *SERIES_FIELDS]].itertuples(index=False, name=None):
        ident = exact(day, parts)
        if ident[-1] is not None:
            keep.append(ident not in blocked)
            continue
        # Never infer the missing raw unit from which series the caller chose.
        # Exactly one eligible same-stem/day receipt, for this URL and an
        # authorized, unambiguous complete identity, may resolve it downstream.
        hits = by_stem.get(ident[:-1], ())
        known = (len(hits) == 1 and isinstance(url, str) and hits[0][1] == url
                 and hits[0][0][1:] in declared and hits[0][0] not in blocked)
        keep.append(known)
        unresolved += int(not known)
    if unresolved:
        audit["unresolved_raw_unit_scope_rows_withheld"] = unresolved
    return raw.loc[keep], reviews, audit


def _prepared(preprocessor, raw, reviews, cutoff, through, declared, mapping_claims):
    if raw.empty or reviews.empty:
        return None, {"status": "no_reviewed_source_rows_for_cutoff"}
    day = through.isoformat()
    raw = raw.loc[raw.report_date.le(day)]
    reviews = reviews.loc[reviews.report_date.le(day)]
    if raw.empty or reviews.empty:
        return None, {"status": "no_reviewed_source_rows_for_cutoff"}
    raw, reviews, scope_audit = _scoped_mappings(raw, reviews, mapping_claims, declared, cutoff, through)
    if raw.empty or reviews.empty:
        return None, {"status": "mapping_unresolved_at_cutoff", **scope_audit}
    try:
        panel, audit = preprocessor.prepare_verified_prospective(raw, reviews, cutoff.isoformat())
    except ValueError:
        return None, {"status": "verified_preparation_blocked_at_cutoff", **scope_audit}
    if audit.get("unit_identity_policy") != UNIT_POLICY or audit.get("status") != "prepared_verified_inputs_for_review":
        raise ValueError("Only the reviewed prospective preprocessor is supported")
    mask = [k in declared for k in panel[list(SERIES_FIELDS)].itertuples(index=False, name=None)]
    panel = panel.loc[mask].copy().reset_index(drop=True)
    if panel.empty or not panel.is_observed.any():
        return None, {"status": "no_observed_exact_series_for_cutoff"}
    flags = panel.is_observed
    if not pd.api.types.is_bool_dtype(flags) or flags.isna().any():
        raise ValueError("Prepared panel must preserve observed labels")
    if any(_day(d) > through for d in panel.report_date):
        raise ValueError("Prepared panel crossed the declared source date ceiling")
    return panel, {
        "status": "reviewed_inputs_prepared", **scope_audit,
        "observed_rows": int(flags.sum()),
        "working_panel_rows": len(panel),
        "raw_rejections": audit["raw_rejections"],
        "review_rejections": audit["review_rejections"],
        "physical_unit_registry_policy": audit.get("physical_unit_registry_policy"),
    }


def _observations(panel):
    observed = {}
    if panel is None:
        return observed
    for row in panel.loc[panel.is_observed].to_dict("records"):
        key = tuple(row[field] for field in SERIES_FIELDS)
        day = _day(row["report_date"])
        identity = (key, day)
        if identity in observed:
            raise ValueError("Duplicate prepared observed series and day")
        observed[identity] = _price(row["observed_price"])
    return observed


def _panel_digest(panel, cutoff, registry_policy):
    if panel is None:
        return None
    records = []
    seen = set()
    for item in panel.to_dict("records"):
        observed = bool(item["is_observed"])
        key = tuple(item[field] for field in SERIES_FIELDS)
        day = _day(item["report_date"]).isoformat()
        if (key, day) in seen:
            raise ValueError("Duplicate prepared input series and day")
        seen.add((key, day))
        records.append({
            "series": key, "report_date": day, "is_observed": observed,
            "input_price": None if pd.isna(item["price_index"]) else _price(item["price_index"]),
            "observed_price": _price(item["observed_price"]) if observed else None,
            "review": {field: item[field] for field in PROOF_FIELDS} if observed else None,
        })
    wire = {
        "contract": AUDIT_CONTRACT, "target_definition": TARGET_DEFINITION,
        "unit_policy": UNIT_POLICY, "physical_unit_registry_policy": registry_policy,
        "feature_cutoff_utc": cutoff.isoformat(),
        "rows": sorted(records, key=lambda row: (row["series"], row["report_date"])),
    }
    return sha256(json.dumps(wire, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")).hexdigest()


def _forecast_key(row):
    return tuple(str(row[field]) for field in KEY_FIELDS)


def _candidate_rows(artifact, receipt, expected, cutoffs):
    if artifact is None and receipt is None:
        return {}, "no_verified_frozen_candidate_supplied"
    if (
        type(artifact) is not bytes or not 0 < len(artifact) <= 4_194_304 or not isinstance(receipt, dict)
        or receipt.get("policy") != CANDIDATE_POLICY
        or receipt.get("target_definition") != TARGET_DEFINITION
        or receipt.get("original_availability_verified") is not True
        or receipt.get("development_only_verified") is not True
        or receipt.get("forecast_sha256") != sha256(artifact).hexdigest()
        or not isinstance(receipt.get("model_id"), str) or not receipt["model_id"].strip()
        or not HASH.fullmatch(str(receipt.get("model_metadata_sha256")))
        or not isinstance(receipt.get("independent_review_ref"), str)
        or not receipt["independent_review_ref"].strip()
    ):
        return {}, "candidate_receipt_or_artifact_not_verified"
    rows = {}
    try:
        for row in csv_rows(artifact, FORECAST_FIELDS):
            key = _forecast_key(row)
            if key in rows or key not in expected:
                return {}, "candidate_keys_duplicate_or_outside_exact_scope"
            if expected[key]["target_status"] in {"reserved_holdout_target", "target_after_development_ceiling"}:
                return {}, "candidate_rows_include_prohibited_target"
            status = row["prediction_status"]
            if status not in {"active", "fallback", "missing"} or (status != "active" and not row["status_reason"].strip()):
                raise ValueError("Invalid candidate row status")
            if status == "missing" and row["prediction"].strip():
                raise ValueError("Missing candidate has a price")
            value = None if status == "missing" else _price(row["prediction"])
            anchor = _price(row["anchor"])
            if status == "fallback" and value != anchor:
                raise ValueError("Fallback must equal persistence")
            if not HASH.fullmatch(row["input_panel_sha256"]):
                raise ValueError("Missing input snapshot digest")
            feature_cutoff, frozen_at = _instant(row["feature_cutoff"]), _instant(row["frozen_at"])
            requested = cutoffs[row["origin"]]
            prepared = expected[key]
            # A dated archive or copied artifact alone does not establish
            # original availability or compatibility with this exact input.
            if feature_cutoff != requested or frozen_at > requested:
                rows[key] = (None, "candidate_not_available_on_exact_origin_cutoff")
            elif row["input_panel_sha256"] != prepared["input_panel_sha256"] or anchor != prepared["anchor"]:
                rows[key] = (None, "candidate_input_panel_or_anchor_mismatch")
            elif (prepared["latest_input_review_at_utc"] is not None
                  and frozen_at < _instant(prepared["latest_input_review_at_utc"])):
                rows[key] = (None, "candidate_frozen_before_verified_inputs")
            elif status == "missing":
                rows[key] = (None, "candidate_marked_missing")
            else:
                rows[key] = (value, "matched_candidate_" + status)
    except (TypeError, ValueError, OverflowError, csv.Error):
        return {}, "malformed_candidate_artifact"
    return rows, "candidate_rows_checked_against_scope"


def prepare_development_snapshot(
    preprocessor, raw, reviewed_cells, *, origins, declared_series,
    history_start, development_start, development_through, label_cutoff,
    reserved_from=None, max_anchor_age_days=7, candidate_csv=None, candidate_receipt=None,
    include_label_panel_sha256=False,
):
    """Return feature panels and a coverage/evidence report, never a model.

    The candidate receipt represents independent verification supplied by the
    caller. The adapter verifies its bytes and internal alignment, not the
    truth of an external attestation or a supposed historical issuance.
    """
    if type(include_label_panel_sha256) is not bool:
        raise ValueError("The label-panel digest option must be an explicit boolean")
    if not set(RAW_FIELDS).issubset(raw.columns) or not set(REVIEW_FIELDS).issubset(reviewed_cells.columns):
        raise ValueError("Raw and reviewed source fields are required")
    if not raw.columns.is_unique or not reviewed_cells.columns.is_unique:
        raise ValueError("Duplicate source columns are prohibited")
    beginning, first, limit = map(calendar_date, (history_start, development_start, development_through))
    reserve = calendar_date(reserved_from) if reserved_from is not None else CLOSED_HOLDOUT_START
    label_time = _instant(label_cutoff)
    label_day = label_time.astimezone(PHILIPPINE_TIME).date()
    if (
        not date(1900, 1, 1) <= beginning <= first <= limit < reserve <= CLOSED_HOLDOUT_START
        or label_time > datetime.combine(reserve, time.min, PHILIPPINE_TIME)
        or date(1900, 1, 1) >= label_day
        or type(max_anchor_age_days) is not int or not 0 <= max_anchor_age_days <= 31
    ):
        raise ValueError("Development history, labels or reserved holdout boundaries are invalid")
    if not isinstance(declared_series, (list, tuple)) or not 1 <= len(declared_series) <= 30:
        raise ValueError("Declare between one and thirty exact series")
    declared = {_identity(value) for value in declared_series}
    if len(declared) != len(declared_series):
        raise ValueError("Duplicate declared series")
    if not isinstance(origins, (list, tuple)) or not 1 <= len(origins) <= 24:
        raise ValueError("Declare between one and twenty-four development origins")
    cutoffs = {}
    for scope in origins:
        if not isinstance(scope, dict) or not {"origin", "feature_cutoff"}.issubset(scope):
            raise ValueError("Each origin requires its own explicit feature cutoff")
        origin, cutoff = calendar_date(scope["origin"]), _instant(scope["feature_cutoff"])
        if (
            not first <= origin <= limit or origin.isoformat() in cutoffs
            or cutoff.astimezone(PHILIPPINE_TIME).date() != origin or cutoff >= label_time
        ):
            raise ValueError("Origin is outside scope, duplicated, or not at its own Manila cutoff")
        cutoffs[origin.isoformat()] = cutoff
    mapping_claims = _mapping_claims(reviewed_cells, declared, beginning, limit, reserve)
    raw, raw_skips = _select_scope(raw, declared, beginning, limit, reserve, raw=True)
    reviews, review_skips = _select_scope(reviewed_cells, declared, beginning, limit, reserve)

    origin_panels, origin_receipts, anchors = {}, {}, {}
    for origin, cutoff in sorted(cutoffs.items()):
        day = calendar_date(origin)
        panel, audit = _prepared(preprocessor, raw, reviews, cutoff, day, declared, mapping_claims)
        latest_review = max((_instant(value) for value in
                             panel.loc[panel.is_observed, "unit_evidence_reviewed_at_utc"]), default=None) \
            if panel is not None else None
        origin_receipts[origin] = {
            **audit, "feature_cutoff_utc": cutoff.isoformat(), "input_panel_sha256": _panel_digest(panel, cutoff, audit.get("physical_unit_registry_policy")),
            "latest_input_review_at_utc": latest_review.isoformat() if latest_review is not None else None,
        }
        if panel is not None:
            origin_panels[origin] = panel
        latest = {}
        for (key, observed_day), price in _observations(panel).items():
            if key not in latest or observed_day > latest[key][0]:
                latest[key] = (observed_day, price)
        anchors[origin] = latest
    # Closed calendar periods only. Do not prepare labels on the label cutoff day.
    label_through = min(limit, label_day - timedelta(days=1))
    labels_panel, labels_receipt = _prepared(preprocessor, raw, reviews, label_time, label_through, declared, mapping_claims)
    if include_label_panel_sha256:
        labels_receipt = {
            **labels_receipt,
            "label_panel_sha256": _panel_digest(
                labels_panel, label_time, labels_receipt.get("physical_unit_registry_policy")
            ),
        }
    labels = _observations(labels_panel)

    expected = {}
    for origin in sorted(cutoffs):
        origin_day = calendar_date(origin)
        receipt = origin_receipts[origin]
        for key in sorted(declared):
            anchor_date, anchor = anchors[origin].get(key, (None, None))
            age = (origin_day - anchor_date).days if anchor_date is not None else None
            if anchor_date is None:
                anchor_status = "missing_verified_origin_anchor"
            elif age > max_anchor_age_days:
                anchor_status = "stale_verified_origin_anchor"
                anchor = None
            else:
                anchor_status = "origin_known_persistence"
            for horizon, steps in STEPS.items():
                for step in range(1, steps + 1):
                    start, end = target_bounds(origin_day, horizon, step)
                    n = (end - start).days + 1
                    observed_days, actual = None, None
                    if end >= reserve:
                        label_status = "reserved_holdout_target"
                    elif end > limit:
                        label_status = "target_after_development_ceiling"
                    elif end > label_through:
                        label_status = "target_not_closed_by_label_cutoff"
                    else:
                        required = (start + timedelta(days=i) for i in range(n))
                        values = [labels[(key, day)] for day in required if (key, day) in labels]
                        observed_days = len(values)
                        if observed_days == n:
                            actual = fsum(values) / n
                            label_status = "complete_reviewed_label"
                        else:
                            label_status = "missing_verified_target_days"
                    item = {
                        "series": "||".join(key), "origin": origin,
                        "forecast_horizon": horizon, "forecast_step": step,
                        "target_period_start": start.isoformat(), "target_period_end": end.isoformat(),
                        "target_status": label_status, "period_days": n, "observed_days": observed_days,
                        "actual": actual, "anchor": anchor, "anchor_status": anchor_status,
                        "anchor_report_date": anchor_date.isoformat() if anchor_date else None,
                        "anchor_age_days": age, "input_panel_sha256": receipt["input_panel_sha256"],
                        "latest_input_review_at_utc": receipt["latest_input_review_at_utc"],
                    }
                    expected[_forecast_key(item)] = item

    candidate, candidate_check = _candidate_rows(candidate_csv, candidate_receipt, expected, cutoffs)
    targets = list(expected.values())
    for key, row in expected.items():
        prediction, status = candidate.get(key, (None, "candidate_key_unavailable"))
        row.update(candidate_prediction=prediction, candidate_status=status)
    eligible = [row for row in targets if row["actual"] is not None and row["anchor"] is not None]
    matched = [row for row in eligible if row["candidate_prediction"] is not None]
    complete_match = bool(eligible) and len(matched) == len(eligible)
    report = {
        "contract": AUDIT_CONTRACT,
        "status": "descriptive_development_review" if eligible else "no_scorable_development_keys",
        "target_definition": TARGET_DEFINITION, "label_policy": LABEL_POLICY,
        "history_start": beginning.isoformat(), "development_start": first.isoformat(),
        "development_through": limit.isoformat(), "reserved_from": reserve.isoformat(),
        "labels_available_strictly_before_utc": label_time.isoformat(),
        "latest_closed_label_day_in_scope": label_through.isoformat(),
        "max_anchor_age_days": max_anchor_age_days,
        "raw_scope_skips": raw_skips, "review_scope_skips": review_skips,
        "origins": origin_receipts, "label_panel": labels_receipt, "targets": targets,
        "target_status_counts": dict(sorted(Counter(row["target_status"] for row in targets).items())),
        "anchor_status_counts": dict(sorted(Counter(row["anchor_status"] for row in targets).items())),
        "candidate_status_counts_on_eligible": dict(sorted(Counter(row["candidate_status"] for row in eligible).items())),
        "candidate_check": candidate_check,
        "candidate_model_id": candidate_receipt["model_id"] if candidate_check == "candidate_rows_checked_against_scope" else None,
        "eligible_keys": len(eligible),
        "matched_candidate_keys": len(matched), "comparison_complete_on_eligible_keys": complete_match,
        "evidence_authenticated_by_adapter": False, "prospective_result": False,
        "training_authorized": False, "publication_authorized": False,
        "by_horizon": {},
    }
    for horizon in STEPS:
        report["by_horizon"][horizon] = {
            "expected_keys": sum(row["forecast_horizon"] == horizon for row in targets),
            "persistence_on_eligible_keys": error_metrics(
                [row for row in eligible if row["forecast_horizon"] == horizon], "anchor"),
            "candidate_on_same_eligible_keys": error_metrics(
                [row for row in matched if row["forecast_horizon"] == horizon], "candidate_prediction")
            if complete_match else None,
        }
    return origin_panels, report
