"""Matched, no-fit weekly movement diagnostics for reviewed development inputs."""

from collections.abc import Mapping
from datetime import datetime, time
from decimal import Context, Decimal, localcontext
from math import isfinite
from statistics import mean

from .development_price_snapshot import AUDIT_CONTRACT, HASH, KEY_FIELDS, LABEL_POLICY, _identity, _instant
from .frozen_holdout import PHILIPPINE_TIME, calendar_date
from .prospective_horizons_v3 import CLOSED_HOLDOUT_START, STEPS, TARGET_DEFINITION, target_bounds
from .verified_price_inputs import CANONICAL_PHYSICAL_UNITS, PHYSICAL_UNIT_REGISTRY_POLICY

CONTRACT = "foodcast_matched_weekly_volatility_diagnostics_v1"
MODELS = ("persistence", "price_only", "candidate")


def _number(value):
    if type(value) not in (float, int):
        return None
    try:
        return Decimal(str(value)) if isfinite(value) and value > 0 else None
    except OverflowError:
        return None


def _scope(report, material_moves, tolerance):
    if (not isinstance(report, Mapping)
            or report.get("contract") != AUDIT_CONTRACT
            or report.get("label_policy") != LABEL_POLICY
            or report.get("target_definition") != TARGET_DEFINITION
            or any(report.get(flag) is not False for flag in
                   ("prospective_result", "training_authorized", "publication_authorized"))):
        raise ValueError("A reviewed, development-only price snapshot report is required")
    beginning, first, through, reserve, closed = (
        calendar_date(report[name]) for name in
        ("history_start", "development_start", "development_through", "reserved_from",
         "latest_closed_label_day_in_scope")
    )
    label_cutoff = _instant(report["labels_available_strictly_before_utc"])
    if (not beginning <= first <= through < reserve <= CLOSED_HOLDOUT_START
            or closed > through or closed >= label_cutoff.astimezone(PHILIPPINE_TIME).date()
            or label_cutoff > datetime.combine(reserve, time.min, PHILIPPINE_TIME)):
        raise ValueError("Invalid development and reserved date boundaries")
    label_receipt = report["label_panel"]
    has_reviewed_labels = label_receipt.get("status") == "reviewed_inputs_prepared"
    if has_reviewed_labels and label_receipt.get("physical_unit_registry_policy") != PHYSICAL_UNIT_REGISTRY_POLICY:
        raise ValueError("The reviewed label panel must use the canonical physical-unit registry")
    max_age = report["max_anchor_age_days"]
    if type(max_age) is not int or not 0 <= max_age <= 31:
        raise ValueError("Invalid origin anchor age policy")
    if not isinstance(material_moves, Mapping) or not 1 <= len(material_moves) <= 30:
        raise ValueError("Declare the full series scope and a material threshold per series")
    if type(tolerance) not in (float, int) or not 0 <= tolerance < 1:
        raise ValueError("Predeclare an amplitude tolerance fraction in [0, 1)")
    floors = {}
    for series, floor in material_moves.items():
        threshold = _number(floor)
        if _identity(series)[-1] not in CANONICAL_PHYSICAL_UNITS or threshold is None:
            raise ValueError("Use five exact identity fields, a canonical unit and a positive material threshold")
        floors[series] = threshold

    origins = report["origins"]
    if not isinstance(origins, Mapping) or not 1 <= len(origins) <= 24:
        raise ValueError("Reviewed origin receipts are required")
    keys, origin_inputs = {}, {}
    for origin, receipt in sorted(origins.items()):
        day = calendar_date(origin)
        cutoff = _instant(receipt["feature_cutoff_utc"])
        digest, latest = receipt["input_panel_sha256"], receipt["latest_input_review_at_utc"]
        review_time = _instant(latest) if latest is not None else None
        if not first <= day <= through or cutoff.astimezone(PHILIPPINE_TIME).date() != day or cutoff >= label_cutoff:
            raise ValueError("Price input receipt does not match its exact development origin")
        has_panel = receipt.get("status") == "reviewed_inputs_prepared"
        if has_panel and (
            not isinstance(digest, str) or not HASH.fullmatch(digest) or review_time is None
            or review_time >= cutoff or receipt.get("physical_unit_registry_policy") != PHYSICAL_UNIT_REGISTRY_POLICY
        ):
            raise ValueError("Origin input evidence must use the canonical physical-unit registry and cutoff")
        if not has_panel and (digest is not None or review_time is not None):
            raise ValueError("Unavailable origin panel cannot claim a digest or review time")
        origin_inputs[origin] = (cutoff, digest, review_time)
        for step in range(1, STEPS["weekly"] + 1):
            start, end = target_bounds(day, "weekly", step)
            if end >= reserve:
                raise ValueError("Reserved weekly target is outside development diagnostics")
            for series in sorted(floors):
                keys[(series, origin, "weekly", step, start.isoformat(), end.isoformat())] = end
    return floors, origin_inputs, keys, beginning, min(through, closed) if has_reviewed_labels else None, max_age


def _index(rows, expected, *, snapshot=False):
    max_rows = len(expected) * (sum(STEPS.values()) // STEPS["weekly"] if snapshot else 1)
    if not isinstance(rows, (tuple, list)) or len(rows) > max_rows:
        raise ValueError("Use bounded in-memory weekly row sequences")
    indexed = {}
    for row in rows:
        if not isinstance(row, Mapping):
            raise ValueError("Each row requires the exact typed weekly target key")
        if snapshot and row.get("forecast_horizon") in {"daily", "monthly"}:
            continue  # Neither label values nor forecasts in another horizon are needed.
        key = tuple(row.get(field) for field in KEY_FIELDS)
        if (not all(type(value) is str for i, value in enumerate(key) if i != 3)
                or type(key[3]) is not int or key not in expected or key in indexed):
            raise ValueError("Incomplete, duplicate or out-of-scope weekly target key")
        indexed[key] = row
    return indexed


def _observed_and_anchor(row, *, end, beginning, closed, origin, origin_input, max_age):
    if row is None:
        return None, None
    _, digest, latest = origin_input
    row_review = row.get("latest_input_review_at_utc")
    if (row.get("input_panel_sha256") != digest
            or (_instant(row_review) if row_review is not None else None) != latest
            or type(row.get("period_days")) is not int or row["period_days"] != 7):
        raise ValueError("Weekly target and its origin evidence are inconsistent")
    actual = (
        _number(row.get("actual"))
        if closed is not None and end <= closed and row.get("target_status") == "complete_reviewed_label"
        and type(row.get("observed_days")) is int and row["observed_days"] == 7 else None
    )
    anchor = None
    if latest is not None and row.get("anchor_status") == "origin_known_persistence":
        anchor_day = calendar_date(row["anchor_report_date"])
        age = (calendar_date(origin) - anchor_day).days
        if beginning <= anchor_day and 0 <= age <= max_age and (
            type(row.get("anchor_age_days")) is int and row["anchor_age_days"] == age
        ):
            anchor = _number(row.get("anchor"))
    return actual, anchor


def _prediction(row, anchor, origin_input):
    if row is None:
        return None, False
    cutoff, digest, latest = origin_input
    clock, frozen = _instant(row.get("feature_cutoff")), _instant(row.get("frozen_at"))
    if (digest is None or clock != cutoff or row.get("input_panel_sha256") != digest
            or frozen.astimezone(PHILIPPINE_TIME).date() != cutoff.astimezone(PHILIPPINE_TIME).date()
            or frozen > cutoff or (latest is not None and frozen <= latest)):
        raise ValueError("Prediction must bind the same origin panel and a valid freeze time")
    if anchor is not None and _number(row.get("anchor")) != anchor:
        raise ValueError("Prediction anchor differs from origin-known persistence")
    status, reason = row.get("prediction_status"), row.get("status_reason")
    if status not in ("active", "fallback", "missing") or (
        status != "active" and (not isinstance(reason, str) or not reason.strip())
    ):
        raise ValueError("Prediction status or fallback/missing reason is invalid")
    if status == "missing":
        if row.get("prediction") is not None:
            raise ValueError("Missing prediction must not carry a value")
        return None, False
    prediction = _number(row.get("prediction"))
    if status == "fallback" and (prediction is None or prediction != _number(row.get("anchor"))):
        raise ValueError("Fallback must explicitly equal origin-known persistence")
    return prediction, status == "fallback"


def _mean(values):
    value = float(mean(values)) if values else None
    if value is not None and not isfinite(value):
        raise ValueError("Price metric exceeds the supported numeric range")
    return value


def _rate(count, total):
    return count / total if total else None


def _moves(actual, predictions, floor, tolerance):
    material = [i for i, move in enumerate(actual) if abs(move) >= floor]
    steady = [i for i, move in enumerate(actual) if abs(move) < floor]
    material_up = sum(actual[i] > 0 for i in material)
    result = {
        "transitions": len(actual), "material_actual": len(material), "steady_actual": len(steady),
        "material_actual_up": material_up, "material_actual_down": len(material) - material_up,
        "actual_mean_abs_move": _mean([abs(move) for move in actual]), "by_model": {},
    }
    for model, forecast in predictions.items():
        directional = up_hits = down_hits = under = over = reversed_ = proportionate = 0
        for i in material:
            a, p = actual[i], forecast[i]
            same = p != 0 and (p > 0) == (a > 0)
            directional += same
            if same and abs(p) >= floor:
                up_hits += a > 0
                down_hits += a < 0
            if p != 0 and not same:
                reversed_ += 1
            elif abs(p) < abs(a) * (1 - tolerance):
                under += 1
            elif abs(p) > abs(a) * (1 + tolerance):
                over += 1
            else:
                proportionate += 1
        false_steady = sum(abs(forecast[i]) >= floor for i in steady)
        result["by_model"][model] = {
            "mean_abs_move": _mean([abs(move) for move in forecast]),
            "movement_mae": _mean([abs(p - a) for a, p in zip(actual, forecast)]),
            "direction_hits_on_material": directional,
            "direction_accuracy_on_material": _rate(directional, len(material)),
            "material_direction_hits": up_hits + down_hits,
            "material_up_hits": up_hits, "material_down_hits": down_hits,
            "material_direction_hit_rate": _rate(up_hits + down_hits, len(material)),
            "amplitude_mae_on_material": _mean([abs(abs(forecast[i]) - abs(actual[i])) for i in material]),
            "under_reaction_on_material": under, "over_reaction_on_material": over,
            "reversed_on_material": reversed_, "proportionate_on_material": proportionate,
            "false_material_movements_on_steady": false_steady,
            "false_material_movement_rate": _rate(false_steady, len(steady)),
        }
    return result


def _series_diagnostics(paths, floor, tolerance):
    # One path is ordered future weeks for one exact series and origin.
    price_paths = {
        name: [tuple(row[i] for row in path) for path in paths]
        for i, name in enumerate(("actual", *MODELS))
    }
    paths_by_name = {name: forecasts for name, forecasts in price_paths.items() if name != "actual"}
    levels = {
        name: _mean([abs(p - a) for expected, projected in zip(price_paths["actual"], forecasts)
                     for a, p in zip(expected, projected)])
        for name, forecasts in paths_by_name.items()
    }
    first_delta = {name: [path[0] - anchor[0] for path, anchor in zip(forecasts, price_paths["persistence"])]
                   for name, forecasts in price_paths.items()}
    within = {name: [after - before for path in forecasts for before, after in zip(path, path[1:])]
              for name, forecasts in price_paths.items()}
    ranges = {name: [max(path) - min(path) for path in forecasts] for name, forecasts in price_paths.items()}
    material_paths = [i for i, size in enumerate(ranges["actual"]) if size >= floor]
    return {
        "level_mae": levels,
        "anchor_to_first_week": _moves(first_delta["actual"], {n: first_delta[n] for n in MODELS}, floor, tolerance),
        "within_path_weeks": _moves(within["actual"], {n: within[n] for n in MODELS}, floor, tolerance),
        "four_week_ranges": {
            "paths": len(paths), "material_actual_ranges": len(material_paths),
            "actual_mean_range": _mean(ranges["actual"]),
            "by_model": {
                name: {"mean_range": _mean(ranges[name]),
                       "below_material_range_on_material_actuals": sum(ranges[name][i] < floor for i in material_paths)}
                for name in MODELS
            },
        },
    }


def compare_weekly_volatility(
    price_report, *, candidate_rows, price_only_rows, material_move_by_series, amplitude_tolerance,
):
    """Compare already independently reviewed rows; withhold metrics on any coverage gap.

    This is descriptive development arithmetic, not an authenticator, freeze
    mechanism, model evaluator for reserved data, or selection/release policy.
    """
    floors, inputs, expected, beginning, closed, max_age = _scope(
        price_report, material_move_by_series, amplitude_tolerance,
    )
    truth = _index(price_report["targets"], expected, snapshot=True)
    candidate = _index(candidate_rows, expected)
    reference = _index(price_only_rows, expected)
    coverage = {
        "expected_keys": len(expected), "snapshot_keys": len(truth), "candidate_keys": len(candidate),
        "price_only_keys": len(reference), "complete_reviewed_truth": 0, "origin_known_anchor": 0,
        "candidate_available": 0, "price_only_available": 0, "candidate_fallback": 0,
        "price_only_fallback": 0, "matched_keys": 0,
    }
    paths, known_actuals, known_anchors = {}, {}, {}
    for key, end in sorted(expected.items()):
        series, origin, _, step, start, finish = key
        actual, anchor = _observed_and_anchor(
            truth.get(key), end=end, beginning=beginning, closed=closed, origin=origin,
            origin_input=inputs[origin], max_age=max_age,
        )
        if actual is not None and known_actuals.setdefault((series, start, finish), actual) != actual:
            raise ValueError("Conflicting observed labels for the same series and week")
        if anchor is not None and known_anchors.setdefault((series, origin), anchor) != anchor:
            raise ValueError("Origin-known persistence must be constant across the four weeks")
        c, cf = _prediction(candidate.get(key), anchor, inputs[origin])
        p, pf = _prediction(reference.get(key), anchor, inputs[origin])
        coverage["complete_reviewed_truth"] += actual is not None
        coverage["origin_known_anchor"] += anchor is not None
        coverage["candidate_available"] += c is not None
        coverage["price_only_available"] += p is not None
        coverage["candidate_fallback"] += cf
        coverage["price_only_fallback"] += pf
        if None not in (actual, anchor, p, c):
            coverage["matched_keys"] += 1
            paths.setdefault((series, origin), {})[step] = (actual, anchor, p, c)
    complete = coverage["matched_keys"] == len(expected)
    result = {
        "contract": CONTRACT, "status": "descriptive_matched_development" if complete else "withheld_incomplete_coverage",
        "target_definition": TARGET_DEFINITION, "coverage": coverage,
        "target_price_basis": "mean_of_seven_reviewed_daily_ncr_product_index_values",
        "retail_market_membership_verified": False,
        "origins": sorted(inputs), "series": sorted(floors), "reserved_from": price_report["reserved_from"],
        "material_move_by_series": dict(sorted(material_move_by_series.items())),
        "amplitude_tolerance": amplitude_tolerance, "by_series": None,
        "input_evidence_authenticated_here": False, "prospective_result": False,
        "selection_authorized": False, "training_authorized": False, "publication_authorized": False,
    }
    if complete:
        with localcontext(Context(prec=34)):
            result["by_series"] = {
                series: {
                    "unique_observed_weeks": sum(key[0] == series for key in known_actuals),
                    **_series_diagnostics(
                        [[paths[series, origin][step] for step in range(1, STEPS["weekly"] + 1)]
                         for origin in sorted(inputs)],
                        floors[series], Decimal(str(amplitude_tolerance)),
                    ),
                }
                for series in sorted(floors)
            }
    return result
