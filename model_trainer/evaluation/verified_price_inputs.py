"""Prepare price-only prospective inputs from independently reviewed source cells.

The caller must already have verified the supplied evidence against the exact
PDF bytes, cell and canonical mapping. These checks enforce consistency and
cutoff timing; they do not authenticate the files or authorize training.
"""

from collections import Counter, defaultdict
from datetime import date
from decimal import Decimal, InvalidOperation
import re
from urllib.parse import urlsplit

import numpy as np
import pandas as pd

from .observed_panel_prefix import require_observed_prefix_stability

IDENTITY = ("product_category", "product_name", "product_variant", "origin")
RAW_FIELDS = (*IDENTITY, "unit", "report_date", "price_index", "source_pdf")
REVIEW_FIELDS = (
    *RAW_FIELDS, "pdf_report_date", "market", "statistic", "source_unit",
    "pdf_sha256", "pdf_page", "pdf_cell", "mapping_ref", "captured_at", "reviewed_at",
)
UNIT_POLICY = "verified_same_pdf_cell_v1"
PHYSICAL_UNIT_REGISTRY_POLICY = "ncr_dpi_verified_physical_units_v1"
# Only denominators named in the tracked DPI source mapping (kg, piece, liter)
# and its explicit oil package specifications (350, 500, and 1,000 mL).
# A package keeps its printed amount and its own series identity.
_PHYSICAL_UNIT_ALIASES = {
    "kg": ("kg", "kilogram", "kilograms", "per kg", "p/kg"),
    "piece": ("piece", "pieces", "pc", "pcs", "per piece", "p/piece"),
    "liter": (
        "liter", "liters", "litre", "litres", "l", "per liter", "per litre",
        "p/liter", "p/litre", "1l", "1 l", "1 liter", "1 litre", "1 liter/bottle",
    ),
    "350ml": ("350ml", "350 ml", "350ml/bottle", "350 ml/bottle"),
    "500ml": ("500ml", "500 ml", "500ml/bottle", "500 ml/bottle"),
    "1000ml": (
        "1000ml", "1000 ml", "1,000ml", "1,000 ml",
        "1000ml/bottle", "1000 ml/bottle", "1,000ml/bottle", "1,000 ml/bottle",
    ),
}
CANONICAL_PHYSICAL_UNITS = frozenset(_PHYSICAL_UNIT_ALIASES)
_UNIT_BY_ALIAS = {alias: unit for unit, aliases in _PHYSICAL_UNIT_ALIASES.items() for alias in aliases}
UNKNOWN = {"", "unknown", "unspecified", "n/a", "null", "none", "nan", "?", "-"}
_MISSING_UNIT_LABELS = UNKNOWN | {
    "unit", "per unit", "p/unit", "(p/unit)", "unit (p/unit)",
    "price per unit", "retail price per unit (p/unit)",
}
STAMP = r"[A-Za-z]+-[0-9]{1,2}-[0-9]{4}"
DPI_NAME = re.compile(
    rf"(?:Daily-Price-Index-{STAMP}|{STAMP}-DPI)(?:-[A-Za-z0-9]+)*\.pdf", re.I,
)
OFFICIAL_PATH = re.compile(r"/wp-content/uploads/[0-9]{4}/(?:0[1-9]|1[0-2])/([^/]+)")
HASH = re.compile(r"[a-f0-9]{64}")
CLOCK = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}"
    r"(?:\.[0-9]{1,9})?(?:Z|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])",
)


def _day(value):
    if isinstance(value, str):
        parsed = date.fromisoformat(value)
        if parsed.isoformat() != value:
            raise ValueError("Noncanonical report date")
        return parsed
    if isinstance(value, (date, np.datetime64)):
        stamp = pd.Timestamp(value)
        if not pd.isna(stamp) and stamp.tzinfo is None and stamp == stamp.normalize():
            return stamp.date()
    raise ValueError("Invalid local report date")


def _time(value):
    if isinstance(value, str) and (not CLOCK.fullmatch(value) or value.endswith("-00:00")):
        raise ValueError("Noncanonical evidence timestamp")
    if not isinstance(value, (str, date, np.datetime64)):
        raise ValueError("Invalid evidence timestamp")
    stamp = pd.Timestamp(value)
    if pd.isna(stamp) or stamp.tzinfo is None:
        raise ValueError("An explicit known timezone is required")
    return stamp.tz_convert("UTC")


def _text(value, unknown=UNKNOWN):
    return (
        isinstance(value, str) and 0 < len(value) <= 128 and value.isprintable()
        and value == value.strip() and "|" not in value and value.casefold() not in unknown
    )


def _unit_token(value):
    # Normalize spelling/case and spacing only; never scale or infer a basis.
    return re.sub(r" */ *", "/", re.sub(r" +", " ", value.strip().casefold()))


def _unit(value):
    if not _text(value) or not value.isascii():
        return None
    return _UNIT_BY_ALIAS.get(_unit_token(value))


def _missing_unit(value):
    return (
        value is None or value is pd.NA or
        isinstance(value, (float, np.floating)) and np.isnan(value) or
        isinstance(value, str) and _unit_token(value) in _MISSING_UNIT_LABELS
    )


def _identity(row):
    keys = tuple(row[k] for k in IDENTITY)
    return keys if all(_text(k) for k in keys) else None


def _price(value):
    if isinstance(value, (bool, np.bool_)):
        return None
    try:
        number = Decimal(str(value))
        if number.is_finite() and number > 0:
            numeric = float(number)
            if np.isfinite(numeric) and numeric > 0:
                return number
    except (InvalidOperation, ValueError, OverflowError):
        pass
    return None


def _source_day(url, source_date):
    if not isinstance(url, str) or not url.isprintable() or url != url.strip() or "?" in url or "#" in url:
        return None
    try:
        source = urlsplit(url)
    except ValueError:
        return None
    path = OFFICIAL_PATH.fullmatch(source.path)
    if (
        source.scheme != "https" or source.netloc.lower() not in {"www.da.gov.ph", "da.gov.ph"}
        or path is None or not DPI_NAME.fullmatch(path[1])
    ):
        return None
    day = source_date(path[1])
    return day.date() if pd.notna(day) else None


def _bool(value):
    if isinstance(value, (bool, np.bool_)):
        return bool(value)
    if isinstance(value, str):
        return {"true": True, "false": False}.get(value.casefold())
    return None


def _observed_candidate(row):
    if "is_observed" in row and _bool(row["is_observed"]) is not True:
        return False
    if "is_imputed" in row and _bool(row["is_imputed"]) is not False:
        return False
    return ("observation_kind" not in row
            or str(row["observation_kind"]).casefold() in {"observed", "actual"})


def _review_metadata_ok(row, day, pdf_day, captured, reviewed, source_date):
    """Validate the non-price evidence fields identically in both no-fit checks."""
    return (
        reviewed >= captured and captured.tz_convert("Asia/Manila").date() >= day
        and str(row["market"]) == "NCR" and str(row["statistic"]) == "ncr_prevailing_retail"
        and _source_day(row["source_pdf"], source_date) == day and pdf_day == day
        and HASH.fullmatch(str(row["pdf_sha256"])) is not None
        and re.fullmatch(r"[1-9][0-9]{0,2}", str(row["pdf_page"])) is not None
        and _text(row["pdf_cell"]) and _text(row["mapping_ref"])
    )


def _index_review(evidence, cutoff, cutoff_day, source_date):
    accepted = defaultdict(list)
    mapped_cells = defaultdict(set)
    rejected = Counter()
    for row in evidence.to_dict("records"):
        try:
            day, pdf_day = _day(row["report_date"]), _day(row["pdf_report_date"])
            captured, reviewed = _time(row["captured_at"]), _time(row["reviewed_at"])
        except (TypeError, ValueError, OverflowError):
            rejected["invalid_review_dates"] += 1
            continue
        if day > cutoff_day or captured >= cutoff or reviewed >= cutoff:
            rejected["review_not_available_by_cutoff"] += 1
            continue
        key = _identity(row)
        unit = _unit(row["unit"])
        if key is None or unit is None or _unit(row["source_unit"]) != unit or not _observed_candidate(row):
            rejected["invalid_reviewed_observation_or_unit"] += 1
            continue
        if not _review_metadata_ok(row, day, pdf_day, captured, reviewed, source_date):
            rejected["unverified_review_metadata"] += 1
            continue
        # A mismatched denominator or invalid evidence is not permission to
        # inspect a numeric value, even if the declared unit happens to match.
        amount = _price(row["price_index"])
        if amount is None:
            rejected["invalid_reviewed_observation_or_unit"] += 1
            continue
        # A URL alias can point to the same reviewed PDF bytes and physical cell.
        # Keep exact raw/review URL matching in _select_rows, not in the reuse key.
        source_cell = (str(row["pdf_sha256"]), str(row["pdf_page"]), row["pdf_cell"])
        mapped_cells[source_cell].add((key, day))
        accepted[key, day].append((unit, amount, captured, reviewed, row))
    conflicted_keys = {key for keys in mapped_cells.values() if len(keys) != 1 for key in keys}
    for key in conflicted_keys:
        rejected["reviewed_pdf_cell_reused"] += len(accepted.pop(key))
    return accepted, dict(sorted(rejected.items()))


def _select_rows(raw, review, cutoff_day, source_date):
    candidates = defaultdict(list)
    rejected = Counter()
    for row in raw.to_dict("records"):
        try:
            day = _day(row["report_date"])
        except (TypeError, ValueError, OverflowError):
            rejected["invalid_report_date"] += 1
            continue
        if day > cutoff_day:
            rejected["future_report_date"] += 1
            continue
        key = _identity(row)
        amount = _price(row["price_index"])
        if key is None or amount is None or not _observed_candidate(row):
            rejected["unusable_raw_observation"] += 1
            continue
        if _source_day(row["source_pdf"], source_date) != day:
            rejected["unverified_or_copied_raw_source"] += 1
            continue
        cells = review.get((key, day), ())
        if not cells:
            rejected["same_row_review_missing_at_cutoff"] += 1
            continue
        if len(cells) != 1:
            rejected["ambiguous_same_row_review"] += 1
            continue
        unit, reviewed_amount, captured_at, reviewed_at, evidence = cells[0]
        if row["source_pdf"] != evidence["source_pdf"]:
            rejected["same_row_source_mismatch"] += 1
            continue
        known_unit = _unit(row["unit"])
        if (not _missing_unit(row["unit"]) and known_unit != unit) or amount != reviewed_amount:
            rejected["reviewed_price_or_explicit_unit_mismatch"] += 1
            continue
        prepared = {
            **row, "report_date": day.isoformat(), "price_index": float(amount),
            "unit": unit, "is_observed": True,
            "reviewed_pdf_sha256": evidence["pdf_sha256"], "unit_mapping_ref": evidence["mapping_ref"],
            "reviewed_pdf_page": str(evidence["pdf_page"]), "reviewed_pdf_cell": evidence["pdf_cell"],
            "unit_evidence_captured_at_utc": captured_at.isoformat(),
            "unit_evidence_reviewed_at_utc": reviewed_at.isoformat(),
        }
        candidates[key, unit, day].append(prepared)
    rows = []
    for group in candidates.values():
        if len(group) != 1:
            rejected["duplicate_canonical_raw_rows"] += len(group)
        else:
            rows.append(group[0])
    return pd.DataFrame.from_records(rows), dict(sorted(rejected.items()))


def prepare_verified_price_panel(raw, reviewed_cells, cutoff, *, source_date, canonicalize,
                                 normalize_unit=None):
    """Return review-attested single-origin inputs and aggregate evidence.

    Only an exact reviewed cell for the same raw series/date/source/value may
    supply a missing unit. Run separately for each origin, not once at a later
    cutoff then sliced for earlier dates. Do not supply reserved holdout rows.
    Report date never stands in for a verified publication or ingestion time.
    The former normalize_unit hook remains accepted for call compatibility
    but is not used: only the reviewed physical registry can map a unit.
    """
    if not set(RAW_FIELDS).issubset(raw.columns) or not set(REVIEW_FIELDS).issubset(reviewed_cells.columns):
        raise ValueError("Verified price inputs require canonical raw rows and reviewed PDF cell fields")
    if not raw.columns.is_unique or not reviewed_cells.columns.is_unique:
        raise ValueError("Duplicate input columns in verified price preparation")
    cutoff = _time(cutoff)
    cutoff_day = cutoff.tz_convert("Asia/Manila").date()
    review, review_rejections = _index_review(reviewed_cells, cutoff, cutoff_day, source_date)
    selected, raw_rejections = _select_rows(raw, review, cutoff_day, source_date)
    if selected.empty:
        raise ValueError(f"No eligible reviewed price observations: {raw_rejections}")

    def prepared_for_origin(frame):
        scoped, _ = _select_rows(frame, review, cutoff_day, source_date)
        if scoped.empty:
            raise ValueError("No eligible reviewed price observations")
        return canonicalize(scoped)

    panel = canonicalize(selected)
    if not panel.is_observed.any():
        raise ValueError("No observed prices remain after canonical source-quality checks")
    # Use the same frozen cutoff/evidence on both sides of the counterfactual.
    # Later report rows must never rekey already-observed historical inputs.
    clean_dates = []
    positions = []
    for i, raw_day in enumerate(raw.report_date):
        try:
            clean_dates.append(_day(raw_day))
        except (TypeError, ValueError, OverflowError):
            continue
        positions.append(i)
    if any(day > cutoff_day for day in clean_dates):
        probe = raw.iloc[positions].copy()
        probe["report_date"] = [day.isoformat() for day in clean_dates]
        prefix = require_observed_prefix_stability(probe, cutoff_day, prepared_for_origin)
    else:
        prefix = {"status": "no_later_report_rows_supplied"}
    return panel, {
        "status": "prepared_verified_inputs_for_review",
        "unit_identity_policy": UNIT_POLICY,
        "physical_unit_registry_policy": PHYSICAL_UNIT_REGISTRY_POLICY,
        "origin_report_date_manila": cutoff_day.isoformat(),
        "available_strictly_before_utc": cutoff.isoformat(),
        "source_authenticated_by_this_step": False,
        "training_authorized": False,
        "publication_authorized": False,
        "admitted_raw_rows": len(selected),
        "canonical_observed_rows": int(panel.is_observed.sum()),
        "review_rejections": review_rejections,
        "raw_rejections": raw_rejections,
        "observed_prefix_check": prefix,
    }
