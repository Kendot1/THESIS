"""Build an opt-in, no-fit weekly price/news input receipt and separate diagnostics."""

from collections import Counter, defaultdict
from datetime import datetime, time, timedelta
from hashlib import sha256
import json

import pandas as pd

from .development_price_snapshot import (
    AUDIT_CONTRACT as PRICE_CONTRACT, LABEL_POLICY, HASH, SERIES_FIELDS,
    _day, _identity, _instant, _panel_digest, _price,
)
from .frozen_holdout import PHILIPPINE_TIME, calendar_date
from .prospective_horizons_v3 import CLOSED_HOLDOUT_START, STEPS, TARGET_DEFINITION, target_bounds
from .verified_price_inputs import CANONICAL_PHYSICAL_UNITS, PHYSICAL_UNIT_REGISTRY_POLICY
from .verified_weekly_news import LOOKBACK, prepare_verified_weekly_news_at_freeze

CONTRACT = "foodcast_reviewed_weekly_price_news_input_v1"
COVERAGE_POLICY = "independently_reviewed_abs_cbn_archive_absence_v1"


def _is_hash(value):
    return isinstance(value, str) and HASH.fullmatch(value) is not None


def _date_bounds(report, day):
    beginning, first, through, reserve, closed = (
        calendar_date(report[field]) for field in (
            "history_start", "development_start", "development_through", "reserved_from",
            "latest_closed_label_day_in_scope",
        )
    )
    if not (beginning <= first <= day <= through < reserve <= CLOSED_HOLDOUT_START and closed <= through):
        raise ValueError("Price report origin or development boundaries are not eligible")
    return beginning, through, reserve, closed


def _weekly_rows(report, origin, day):
    selected = {}
    for row in report["targets"]:
        if row["origin"] != origin or row["forecast_horizon"] != "weekly":
            continue
        series, step = _identity(row["series"]), row["forecast_step"]
        start, end = target_bounds(day, "weekly", step)
        if series[-1] not in CANONICAL_PHYSICAL_UNITS or (series, step) in selected:
            raise ValueError("Weekly keys require a registered unit and cannot be duplicated")
        if (row["target_period_start"] != start.isoformat() or row["target_period_end"] != end.isoformat()
                or type(row["period_days"]) is not int or row["period_days"] != 7):
            raise ValueError("Weekly target geometry differs from the complete V3 week")
        selected[series, step] = row
    keys = sorted({series for series, _ in selected})
    if not keys or set(selected) != {(key, step) for key in keys for step in range(1, STEPS["weekly"] + 1)}:
        raise ValueError("Each declared weekly series must retain all four expected target keys")
    return keys, selected


def _price_ready(panels, report, origin, day, beginning, keys, freeze):
    evidence = report["origins"][origin]
    cutoff = _instant(evidence["feature_cutoff_utc"])
    if any(value.astimezone(PHILIPPINE_TIME).date() != day for value in (freeze, cutoff)) or freeze > cutoff:
        raise ValueError("Proposed freeze and price cutoff must share the origin day, with freeze no later than cutoff")
    panel = panels.get(origin)
    registry = evidence.get("physical_unit_registry_policy")
    if (panel is None or panel.empty or evidence.get("status") != "reviewed_inputs_prepared"
            or registry != PHYSICAL_UNIT_REGISTRY_POLICY):
        raise ValueError("A verified price panel with the registered physical-unit policy is required")
    flags = panel.is_observed
    if not pd.api.types.is_bool_dtype(flags) or flags.isna().any() or not flags.any():
        raise ValueError("The price panel must preserve a nonempty verified observed scope")
    if (not set(panel[list(SERIES_FIELDS)].itertuples(index=False, name=None)).issubset(set(keys))
            or any(not beginning <= _day(value) <= day for value in panel.report_date)):
        raise ValueError("The price panel crossed the declared series or origin scope")
    digest = _panel_digest(panel, cutoff, registry)
    if digest != evidence.get("input_panel_sha256"):
        raise ValueError("The exact price panel differs from its origin digest")
    observed = panel.loc[flags]
    history = [(_instant(captured), _instant(reviewed)) for captured, reviewed in observed[
        ["unit_evidence_captured_at_utc", "unit_evidence_reviewed_at_utc"]
    ].itertuples(index=False, name=None)]
    if any(captured > reviewed for captured, reviewed in history):
        raise ValueError("Invalid verified price capture and review chronology")
    latest = max(reviewed for _, reviewed in history)
    if latest != _instant(evidence["latest_input_review_at_utc"]) or latest >= freeze:
        raise ValueError("Every used price review must be known strictly before the proposed freeze")
    return cutoff, digest, latest


def _coverage(receipts, origin, keys, freeze):
    known = defaultdict(list)
    for row in receipts:
        if not isinstance(row, dict) or row.get("forecast_origin_manila") != origin:
            continue
        name = row.get("series")
        if not isinstance(name, str) or name not in keys:
            continue
        try:
            if _instant(row.get("reviewed_at")) >= freeze:
                continue
        except (TypeError, ValueError, OverflowError):
            pass
        known[name].append(row)
    return known


def _absence_proof(known, news, news_series, day, freeze):
    if not known:
        return None, "no_independent_archive_coverage"
    if len(known) != 1 or news["unresolved_review_rows"]:
        return None, "ambiguous_coverage_or_unresolved_news"
    row = known[0]
    if (row.get("policy") != COVERAGE_POLICY
            or row.get("complete_for_declared_archive") is not True
            or row.get("independent_review_verified") is not True
            or row.get("news_freeze_policy") != news["freeze_policy"]
            or row.get("publication_window_start_manila") != news["publication_window_start_manila"]
            or row.get("publication_window_end_manila") != news["publication_window_end_manila"]
            or row.get("series_evidence_sha256") != news_series["series_evidence_sha256"]
            or type(row.get("qualifying_mapped_article_count")) is not int
            or row["qualifying_mapped_article_count"] != 0
            or not _is_hash(row.get("archive_manifest_sha256"))
            or not _is_hash(row.get("coverage_review_sha256"))):
        return None, "archive_coverage_not_independently_attested_for_exact_scope"
    try:
        completed = _instant(row.get("capture_complete_at"))
        reviewed = _instant(row.get("reviewed_at"))
    except (TypeError, ValueError, OverflowError):
        return None, "invalid_archive_coverage_chronology"
    if not datetime.combine(day, time.min, PHILIPPINE_TIME) <= completed <= reviewed < freeze:
        return None, "invalid_archive_coverage_chronology"
    return {
        "policy": COVERAGE_POLICY,
        "archive_manifest_sha256": row["archive_manifest_sha256"],
        "coverage_review_sha256": row["coverage_review_sha256"],
        "capture_complete_at_utc": completed.isoformat(), "reviewed_at_utc": reviewed.isoformat(),
    }, "independently_attested_absence_in_declared_archive"


def _label_status(row, through, reserve, closed):
    end = calendar_date(row["target_period_end"])
    if end >= reserve:
        return "reserved_holdout_target"
    if end > through:
        return "target_after_development_ceiling"
    if end > closed:
        return "target_not_closed_by_label_cutoff"
    days = row["observed_days"]
    if row["target_status"] != "complete_reviewed_label" or type(days) is not int or days != 7:
        return "all_seven_reviewed_days_required"
    try:
        _price(row["actual"])
    except (TypeError, ValueError, OverflowError):
        return "invalid_reviewed_weekly_actual"
    return "all_seven_reviewed_days_attested"


def prepare_combined_weekly_receipt(
    price_panels, price_report, *, origin, frozen_at, news_receipts=(), absence_receipts=(),
):
    """Return a proposed input receipt and separate later label diagnostics.

    The caller supplies exact authorized source snapshots and independent
    review evidence. This does not open a candidate, run a model, score, or
    certify historical issuance. The declared freeze is not a real clock receipt.
    """
    if (price_report.get("contract") != PRICE_CONTRACT or price_report.get("label_policy") != LABEL_POLICY
            or price_report.get("target_definition") != TARGET_DEFINITION
            or price_report.get("training_authorized") is not False
            or price_report.get("publication_authorized") is not False):
        raise ValueError("Only the no-fit reviewed development price report is compatible")
    if not isinstance(news_receipts, (tuple, list)) or not isinstance(absence_receipts, (tuple, list)):
        raise ValueError("Use authorized sequences of reviewed news receipts")
    day, freeze = calendar_date(origin), _instant(frozen_at)
    beginning, through, reserve, closed = _date_bounds(price_report, day)
    keys, expected = _weekly_rows(price_report, origin, day)
    cutoff, price_digest, price_latest = _price_ready(
        price_panels, price_report, origin, day, beginning, keys, freeze
    )
    full_window = day - timedelta(days=LOOKBACK) >= beginning
    news_rows, news = prepare_verified_weekly_news_at_freeze(
        news_receipts if full_window else (), series_scope=keys, feature_cutoff=cutoff, frozen_at=freeze,
    )
    named_keys = {"||".join(key) for key in keys}
    proofs = _coverage(absence_receipts, origin, named_keys, freeze) if full_window else {}
    news_ready_instants = []
    frozen_news = []
    for row in news_rows:
        name = "||".join(row[field] for field in SERIES_FIELDS)
        series = news["series_evidence"][name]
        count = row["reviewed_news_article_count_7d"]
        if series["latest_admitted_news_available_at_utc"] is not None:
            news_ready_instants.append(_instant(series["latest_admitted_news_available_at_utc"]))
        absence = None
        if count is not None:
            state, present = "reviewed_articles_present_lower_bound", 1
        elif not full_window:
            state, present = "news_window_before_authorized_history", None
        else:
            absence, state = _absence_proof(proofs.get(name), news, series, day, freeze)
            present = None if absence is None else 0
            if absence is not None:
                count = 0
                news_ready_instants.append(_instant(absence["reviewed_at_utc"]))
        frozen_news.append({
            "series": name, "news_presence": present, "reviewed_news_count_7d": count,
            "news_status": state, "absence_coverage": absence,
            "series_evidence_sha256": series["series_evidence_sha256"],
        })
    news_latest = max(news_ready_instants, default=None)
    latest = max(price_latest, news_latest) if news_latest is not None else price_latest
    if latest >= freeze:
        raise ValueError("Combined inputs must have been usable strictly before freeze")

    geometry = [{field: row[field] for field in (
        "series", "origin", "forecast_horizon", "forecast_step", "target_period_start", "target_period_end",
    )} for _, row in sorted(expected.items())]
    bind = {
        "contract": CONTRACT, "target_definition": TARGET_DEFINITION,
        "origin": origin, "feature_cutoff_utc": cutoff.isoformat(), "proposed_frozen_at_utc": freeze.isoformat(),
        "price_input_panel_sha256": price_digest, "physical_unit_registry_policy": PHYSICAL_UNIT_REGISTRY_POLICY,
        "admitted_news_context_sha256": news["admitted_context_sha256"],
        "news_feature_policy": news["feature_policy"], "news_freeze_policy": news["freeze_policy"],
        "latest_used_instants_utc": {
            "price_review": price_latest.isoformat(),
            "news_or_absence": news_latest.isoformat() if news_latest is not None else None,
            "combined": latest.isoformat(),
        },
        "weekly_expected_keys": geometry, "news_by_series": frozen_news,
    }
    encoded = json.dumps(bind, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("ascii")
    receipt = {**bind, "combined_input_sha256": sha256(encoded).hexdigest(),
               "input_evidence_authenticated_here": False, "historical_freeze_verified": False,
               "training_authorized": False, "publication_authorized": False}
    # Label-time information must never feed back into the proposed frozen inputs.
    labels = [
        {**key, "label_diagnostic": _label_status(row, through, reserve, closed)}
        for key, (_, row) in zip(geometry, sorted(expected.items()), strict=True)
    ]
    diagnostics = {
        "status": "label_readiness_only_no_candidate_checked",
        "label_gate_counts": dict(sorted(Counter(row["label_diagnostic"] for row in labels).items())),
        "weekly_labels": labels, "news_review_rejections": news["rejected_reviews"],
        "model_checked": False, "scores_computed": False,
    }
    return receipt, diagnostics
