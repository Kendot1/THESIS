"""Paired weekly development matrices only. No fitting, validation labels or serving."""
from collections import Counter
from datetime import datetime, time, timedelta
from hashlib import sha256
import json
from math import isfinite
from statistics import mean

from .development_price_snapshot import (
    HASH, KEY_FIELDS, _identity, _instant, _observations, _price, prepare_development_snapshot,
)
from .frozen_holdout import PHILIPPINE_TIME, calendar_date
from .prospective_horizons_v3 import CLOSED_HOLDOUT_START, STEPS, TARGET_DEFINITION, target_bounds
from .verified_price_inputs import CANONICAL_PHYSICAL_UNITS, PHYSICAL_UNIT_REGISTRY_POLICY
from .weekly_price_news_receipt import prepare_combined_weekly_receipt


CONTRACT = "paired_weekly_development_frames_no_fit_v1"
PRICE = ("anchor_price", "anchor_age_days", "trailing_7_observed_days_net_move",
         "trailing_7_observed_days_mean_abs_daily_move", "lead_week")
NEWS = ("reviewed_news_present_previous_7_days",)
PLAN = {"origin", "feature_cutoff", "frozen_at", "combined_input_sha256"}
WEEKS = STEPS["weekly"]


def _plan(rows, beginning, reserve):
    out = {}
    if not isinstance(rows, (list, tuple)) or not 1 <= len(rows) <= 24:
        raise ValueError("Declare one to twenty-four origins per split")
    for r in rows:
        if not isinstance(r, dict) or set(r) != PLAN:
            raise ValueError("Each origin requires exact clocks and a separately retained combined input digest")
        origin = r["origin"]
        d, cutoff, freeze = calendar_date(origin), _instant(r["feature_cutoff"]), _instant(r["frozen_at"])
        if (type(origin) is not str or origin != d.isoformat() or origin in out or not beginning <= d < reserve
                or not isinstance(r["combined_input_sha256"], str) or not HASH.fullmatch(r["combined_input_sha256"])
                or not all(x.astimezone(PHILIPPINE_TIME).date() == d for x in (cutoff, freeze))
                or freeze > cutoff or target_bounds(d, "weekly", WEEKS)[1] >= reserve):
            raise ValueError("Duplicate, unpinned, invalid, or holdout-crossing weekly origin")
        out[origin] = dict(r)
    return dict(sorted(out.items()))


def _vector(observations, group, day, age_limit):
    available = {d: value for (s,d),value in observations.items() if s == group and d <= day}
    if not available:
        return None, "missing_observed_anchor"
    anchor_day = max(available)
    age = (day - anchor_day).days
    if age > age_limit:
        return None, "stale_observed_anchor"
    history = [available.get(anchor_day - timedelta(days=i)) for i in reversed(range(7))]
    if any(x is None for x in history):
        return None, "seven_consecutive_observed_anchor_days_required"
    moves = [new - old for old,new in zip(history,history[1:])]
    vector = (history[-1], age, history[-1] - history[0], mean(abs(x) for x in moves))
    if not all(isfinite(x) for x in vector):
        raise ValueError("Nonfinite observed movement feature")
    return vector, None


def _snapshot(preprocessor, raw, reviews, plan, beginning, through, label_cutoff, reserve, series, age,
              *, bind_labels=False):
    return prepare_development_snapshot(
        preprocessor, raw, reviews,
        origins=[{"origin": r["origin"], "feature_cutoff": r["feature_cutoff"]} for r in plan.values()],
        declared_series=series, history_start=beginning.isoformat(), development_start=min(plan),
        development_through=through.isoformat(), label_cutoff=label_cutoff,
        reserved_from=reserve.isoformat(), max_anchor_age_days=age, include_label_panel_sha256=bind_labels,
    )


def _digest(obj):
    return sha256(json.dumps(obj, allow_nan=False, sort_keys=True,
                             separators=(",", ":"), ensure_ascii=True).encode("ascii")).hexdigest()


def prepare_paired_weekly_frames(
    preprocessor, raw, reviewed_cells, *, declared_series, history_start, training_origins,
    validation_origins, training_labels_as_of, training_label_panel_sha256, reserved_from, news_receipts=(),
    absence_receipts=(), max_anchor_age_days=7,
):
    """Rebuild pinned inputs and return two blind arms per exact physical series.

    The supplied price/news evidence and predeclared pins must already have been
    independently authorized. This function cannot authenticate them, authorize
    a fit, establish statistical adequacy, or recover historical issuance.
    """
    beginning, reserve = calendar_date(history_start), calendar_date(reserved_from)
    if not beginning < reserve <= CLOSED_HOLDOUT_START:
        raise ValueError("Declare a development-only boundary no later than the existing holdout")
    if type(max_anchor_age_days) is not int or not 0 <= max_anchor_age_days <= 31:
        raise ValueError("Invalid anchor-age policy")
    if not isinstance(declared_series, (list,tuple)) or not 1 <= len(declared_series) <= 30:
        raise ValueError("Declare between one and thirty exact physical series")
    keys = {s:_identity(s) for s in declared_series}
    if len(keys) != len(declared_series) or any(k[-1] not in CANONICAL_PHYSICAL_UNITS for k in keys.values()):
        raise ValueError("Duplicate or noncanonical series")
    series = sorted(keys)
    train = _plan(training_origins, beginning, reserve)
    valid = _plan(validation_origins, beginning, reserve)
    as_of = _instant(training_labels_as_of)
    if not isinstance(training_label_panel_sha256, str) or not HASH.fullmatch(training_label_panel_sha256):
        raise ValueError("A separately retained, cutoff-bound training label-panel digest is required")
    last_train_end = target_bounds(calendar_date(max(train)), "weekly", WEEKS)[1]
    first_valid = calendar_date(min(valid))
    if (len(train) + len(valid) > 24 or set(train) & set(valid) or last_train_end >= first_valid
            or last_train_end >= as_of.astimezone(PHILIPPINE_TIME).date()
            or as_of >= min(_instant(r["frozen_at"]) for r in valid.values())):
        raise ValueError("All four training weeks must close and their label snapshot must precede validation freeze")

    frames = {s:{} for s in series}
    blocked, evidence = Counter(), {}
    input_support = {s:{0:set(), 1:set()} for s in series}
    support = {s:{0:set(), 1:set()} for s in series}
    eligible = {"training":0, "validation":0}
    for split in ("training", "validation"):
        for s in series:
            frames[s][split] = {"keys":[], "price_only":[], "price_news":[]}
            if split == "training":
                frames[s][split]["labels"] = []

    def add(split, plan, panels, report):
        for origin,r in plan.items():
            d = calendar_date(origin)
            if origin not in panels:
                blocked[split + ":missing_verified_price_panel"] += WEEKS * len(series)
                continue
            receipt, _ = prepare_combined_weekly_receipt(
                panels, report, origin=origin, frozen_at=r["frozen_at"],
                news_receipts=news_receipts, absence_receipts=absence_receipts)
            if receipt["combined_input_sha256"] != r["combined_input_sha256"]:
                raise ValueError("Rebuilt price/news input differs from the retained origin digest")
            evidence[origin] = {"combined":r["combined_input_sha256"],
                                "price":receipt["price_input_panel_sha256"]}
            obs = _observations(panels[origin])
            news = {item["series"]:item for item in receipt["news_by_series"]}
            targets = {(t["series"],t["forecast_step"]):t for t in report["targets"]
                       if t["origin"] == origin and t["forecast_horizon"] == "weekly"}
            if set(targets) != {(s,i) for s in series for i in range(1,WEEKS+1)}:
                raise ValueError("Weekly receipt differs from the declared exact cohort")
            for s in series:
                base, reason = _vector(obs, keys[s], d, max_anchor_age_days)
                n = news[s]["news_presence"]
                if reason is None and n is None:
                    reason = "unknown_news_not_an_archived_zero"
                if reason is not None:
                    blocked[split+":"+reason] += WEEKS
                    continue
                if (type(n) is not int or n not in (0,1)
                        or (n == 0 and news[s]["absence_coverage"] is None)):
                    raise ValueError("Unknown or unaudited news semantics")
                if split == "training":
                    input_support[s][n].add(origin)
                arm = frames[s][split]
                keys_before = len(arm["keys"])
                for step in range(1, WEEKS+1):
                    t = targets[s,step]
                    if (t["anchor_status"] != "origin_known_persistence" or t["anchor"] != base[0]
                            or t["anchor_age_days"] != base[1]):
                        raise ValueError("Price feature anchor disagrees with its reviewed snapshot")
                    if split == "training":
                        if (report["label_panel"].get("status") != "reviewed_inputs_prepared"
                                or report["label_panel"].get("physical_unit_registry_policy") != PHYSICAL_UNIT_REGISTRY_POLICY
                                or t["target_status"] != "complete_reviewed_label" or t["observed_days"] != 7):
                            blocked["training:all_seven_reviewed_target_days_required"] += 1
                            continue
                        arm["labels"].append(_price(t["actual"]))
                    price = (*base, step)
                    arm["keys"].append(tuple(t[k] for k in KEY_FIELDS))
                    arm["price_only"].append(price)
                    arm["price_news"].append((*price, n))
                    eligible[split] += 1
                # Input-time news is not training support unless this series and
                # origin contributed the four labelled leads in the declared cohort.
                if split == "training" and len(arm["keys"]) - keys_before == WEEKS:
                    support[s][n].add(origin)

    panels, report = _snapshot(preprocessor, raw, reviewed_cells, train, beginning, last_train_end,
                               training_labels_as_of, reserve, series, max_anchor_age_days, bind_labels=True)
    labels_digest = report["label_panel"]["label_panel_sha256"]
    if labels_digest is not None and labels_digest != training_label_panel_sha256:
        raise ValueError("Rebuilt training label evidence differs from its retained digest")
    add("training", train, panels, report)
    # Blind validation preparation. The common snapshot adapter also builds a
    # label diagnostic, so cap its source calendar at THIS origin: no future
    # weekly outcome for this issuance can enter even that intermediate result.
    for origin, r in valid.items():
        d = calendar_date(origin)
        next_midnight = datetime.combine(d+timedelta(days=1), time.min, PHILIPPINE_TIME)
        one = {origin:r}
        panels, report = _snapshot(preprocessor, raw, reviewed_cells, one, beginning, d,
                                   next_midnight.isoformat(), reserve, series, max_anchor_age_days)
        add("validation", one, panels, report)

    expected = {k:len(v)*len(series)*WEEKS for k,v in (("training",train),("validation",valid))}
    # Repeating one origin across four leads does not create news contrast.
    constant = [s for s in series if not support[s][0] or not support[s][1]]
    complete = eligible == expected and not blocked and not constant
    schema = {"price_only":PRICE, "price_news":PRICE+NEWS}

    def counts_by_series(origins):
        return {s:{"archive_absence_origins":len(origins[s][0]),
                   "presence_origins":len(origins[s][1])} for s in series}

    return {
        "contract":CONTRACT, "target_definition":TARGET_DEFINITION, "feature_columns":schema,
        "status":"paired_development_frames_for_review" if complete else "withheld_incomplete_cohort",
        "expected_keys":expected, "eligible_keys":eligible, "first_blocking_reason_counts":dict(sorted(blocked.items())),
        "training_news_input_support_by_series":counts_by_series(input_support),
        "training_news_support_by_series":counts_by_series(support),
        "training_news_support_basis":"distinct_series_origins_with_all_four_reviewed_weekly_labels",
        "series_without_training_news_contrast":constant,
        "training_origins":list(train), "validation_origins":list(valid), "reserved_from":reserve.isoformat(),
        "training_labels_as_of_utc":as_of.isoformat(), "training_label_panel_sha256":labels_digest,
        "origin_inputs":evidence,
        "by_series":frames if complete else None,
        "frames_sha256":_digest({"contract":CONTRACT, "target_definition":TARGET_DEFINITION,
                                 "schema":schema, "by_series":frames, "origin_inputs":evidence,
                                 "label_panel_sha256":labels_digest, "labels_as_of_utc":as_of.isoformat(),
                                 "history_start":beginning.isoformat(), "max_anchor_age_days":max_anchor_age_days,
                                 "reserved_from":reserve.isoformat()})
        if complete else None,
        "historical_freeze_authenticated":False, "training_authorized":False,
        "prospective_result":False, "publication_authorized":False,
    }
