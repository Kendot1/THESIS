"""Audit local FOODCAST price exports before considering any training run."""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import csv
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from hashlib import sha256
import io
import json
from pathlib import Path
import re
import stat
import sys
from urllib.parse import urlsplit

IDENTITY = ("product_category", "product_name", "product_variant", "origin", "unit")
TABLE_COLUMNS = IDENTITY + ("report_date", "price_index", "source_pdf")
EVIDENCE_COLUMNS = TABLE_COLUMNS + (
    "pdf_report_date", "statistic", "market", "source_unit", "pdf_sha256",
    "pdf_page", "pdf_cell", "mapping_ref", "captured_at", "reviewed_at",
)
SCHEMA = "foodcast_price_readiness_v1"
EXPECTED_STATISTIC = "ncr_prevailing_retail"
MANILA = timezone(timedelta(hours=8), "Asia/Manila")
MAX_BYTES = 4 * 1024 * 1024
MAX_ROWS = 30_000
MAX_SERIES = 30
MAX_DAYS = 93
_UNKNOWN = {"", "unknown", "unspecified", "na", "n/a", "null", "none", "nan", "-", "?"}
_UNKNOWN_UNITS = _UNKNOWN | {"unit", "per unit", "p/unit"}
_FALSE = {"false", "0", "no"}
_TRUE = {"true", "1", "yes"}
_SYNTHETIC = {
    "copied", "imputed", "forward_fill", "forward_filled", "ffill",
    "filled", "fill_forward", "carried_forward", "synthetic",
}
_MONTHS = (
    "January February March April May June July August September October November December"
    .lower().split()
)
_STAMP = r"(?P<month>[A-Za-z]+)-(?P<day>[0-9]{1,2})-(?P<year>[0-9]{4})"
_REVISION = r"(?:-[A-Za-z0-9]+)*"
_DPI_NAMES = (
    re.compile(r"Daily-Price-Index-" + _STAMP + _REVISION + r"\.pdf", re.I),
    re.compile(_STAMP + r"-DPI" + _REVISION + r"\.pdf", re.I),
)
_RANGE_NAME = re.compile(r"Price-Monitoring-" + _STAMP + _REVISION + r"\.pdf", re.I)
_UPLOAD = re.compile(r"/wp-content/uploads/[0-9]{4}/(?:0[1-9]|1[0-2])/([^/]+)")
_PDF_HASH = re.compile(r"[a-f0-9]{64}")
_PRICE = re.compile(r"[0-9]{1,9}(?:\.[0-9]{1,20})?")
_INSTANT = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}"
    r"(?:\.[0-9]{1,6})?(?:Z|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])"
)


def calendar_day(value: str) -> date:
    day = date.fromisoformat(value)
    if day.isoformat() != value:
        raise ValueError("Use a YYYY-MM-DD date")
    return day


def instant(value: str) -> datetime:
    if not _INSTANT.fullmatch(value) or value.endswith("-00:00"):
        raise ValueError("Use a timestamp with a known UTC offset")
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def _known_label(value: str, unknown: set[str] = _UNKNOWN) -> bool:
    return (
        0 < len(value) <= 128 and value == value.strip() and "|" not in value
        and value.isprintable() and value.casefold() not in unknown
    )


def _identity(row: dict[str, str]) -> tuple[str, ...]:
    return tuple(row[name] for name in IDENTITY)


def _series(value: str) -> tuple[str, ...]:
    fields = tuple(value.split("||"))
    if len(fields) != len(IDENTITY) or not all(
        _known_label(part, _UNKNOWN_UNITS if i == 4 else _UNKNOWN)
        for i, part in enumerate(fields)
    ):
        # Do not echo unvalidated operator input.
        raise ValueError("Use category||product||variant||origin||unit with known labels")
    return fields


def _positive_price(value: str) -> Decimal | None:
    if not _PRICE.fullmatch(value):
        return None
    number = Decimal(value)
    return number if number > 0 else None


def _source(value: str) -> tuple[str | None, date | None]:
    """Classify known public DA paths without following or emitting the URL."""
    if not value or value != value.strip() or not value.isprintable():
        return None, None
    try:
        parsed = urlsplit(value)
    except ValueError:
        return None, None
    if (
        parsed.scheme != "https" or parsed.netloc.lower() not in {"da.gov.ph", "www.da.gov.ph"}
        or "?" in value or "#" in value
    ):
        return None, None
    path = _UPLOAD.fullmatch(parsed.path)
    if not path:
        return None, None
    for family, pattern in (
        ("daily_price_index", _DPI_NAMES[0]),
        ("daily_price_index", _DPI_NAMES[1]),
        ("retail_price_range", _RANGE_NAME),
    ):
        match = pattern.fullmatch(path[1])
        if match is not None:
            try:
                month = _MONTHS.index(match["month"].lower()) + 1
                return family, date(int(match["year"]), month, int(match["day"]))
            except ValueError:
                return None, None
    return None, None


def _source_reasons(row: dict[str, str], day: date, *, evidence: bool) -> set[str]:
    prefix = "evidence_" if evidence else ""
    if not row["source_pdf"].strip():
        return {prefix + "missing_source_pdf"}
    family, report_day = _source(row["source_pdf"])
    if family is None:
        return {prefix + "unrecognized_da_source"}
    reasons = set()
    if family != "daily_price_index":
        reasons.add(prefix + "wrong_source_statistic_family")
    if report_day != day:
        reasons.add(prefix + "source_date_mismatch")
        if not evidence and report_day is not None and report_day < day:
            reasons.add("suspected_copied_from_older_report")
    return reasons


def _stored_reasons(row: dict[str, str], day: date) -> set[str]:
    reasons = _source_reasons(row, day, evidence=False)
    obs = row.get("is_observed", "").strip().casefold()
    imp = row.get("is_imputed", "").strip().casefold()
    kind = row.get("observation_kind", "").strip().casefold()
    if obs in _FALSE or imp in _TRUE or kind in _SYNTHETIC:
        reasons.add("explicitly_nonobserved_or_imputed")
    if (obs and obs not in _TRUE | _FALSE) or (imp and imp not in _TRUE | _FALSE):
        reasons.add("unrecognized_observation_flag")
    if kind and kind not in _SYNTHETIC | {"observed", "actual"}:
        reasons.add("unrecognized_observation_flag")
    if _positive_price(row["price_index"]) is None:
        reasons.add("invalid_stored_price")
    if row.get("statistic") and row["statistic"] != EXPECTED_STATISTIC:
        reasons.add("stored_statistic_mismatch")
    return reasons


def _evidence_reasons(
    row: dict[str, str], day: date, unit: str, cutoff: datetime
) -> set[str]:
    reasons = _source_reasons(row, day, evidence=True)
    if row["pdf_report_date"] != day.isoformat():
        reasons.add("pdf_header_date_mismatch")
    if row["statistic"] != EXPECTED_STATISTIC or row["market"] != "NCR":
        reasons.add("evidence_statistic_or_market_mismatch")
    if row["source_unit"] != unit or not _known_label(row["source_unit"], _UNKNOWN_UNITS):
        reasons.add("evidence_unit_mismatch")
    if _positive_price(row["price_index"]) is None:
        reasons.add("invalid_reviewed_price")
    if (
        not _PDF_HASH.fullmatch(row["pdf_sha256"])
        or not re.fullmatch(r"[1-9][0-9]{0,2}", row["pdf_page"])
        or not _known_label(row["pdf_cell"]) or not _known_label(row["mapping_ref"])
    ):
        reasons.add("incomplete_pdf_cell_or_mapping_evidence")
    try:
        captured = instant(row["captured_at"])
        reviewed = instant(row["reviewed_at"])
        if captured.astimezone(MANILA).date() < day or reviewed < captured:
            reasons.add("inconsistent_capture_review_order")
        if not captured < cutoff or not reviewed < cutoff:
            reasons.add("evidence_not_ready_before_cutoff")
    except (ValueError, OverflowError):
        reasons.add("invalid_capture_or_review_time")
    return reasons


def _read_csv(file_arg: str, required: tuple[str, ...]) -> tuple[list[dict[str, str]], str]:
    """Read an explicitly supplied regular file (or stdin), never a network URL."""
    if file_arg == "-":
        payload = sys.stdin.buffer.read(MAX_BYTES + 1)
    else:
        if file_arg.startswith(("//", "\\\\")) or "://" in file_arg:
            raise ValueError("Only local files or stdin are supported")
        path = Path(file_arg)
        info = path.stat()
        if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_BYTES:
            raise ValueError("Input is not a bounded local regular file")
        with path.open("rb") as handle:
            payload = handle.read(MAX_BYTES + 1)
    if len(payload) > MAX_BYTES:
        raise ValueError("CSV exceeds the size limit")
    reader = csv.DictReader(io.StringIO(payload.decode("utf-8-sig"), newline=""), strict=True)
    columns = reader.fieldnames
    if (
        not columns or len(columns) > 64 or len(set(columns)) != len(columns)
        or not set(required).issubset(columns)
    ):
        raise ValueError("Missing or duplicate CSV columns")
    rows = []
    for row in reader:
        if len(rows) >= MAX_ROWS or None in row or None in row.values():
            raise ValueError("CSV has too many rows or an inconsistent width")
        if any(len(value) > 2048 for value in row.values()):
            raise ValueError("CSV field exceeds the length limit")
        rows.append(row)
    return rows, sha256(payload).hexdigest()


def _select(
    rows: list[dict[str, str]],
    keys: set[tuple[str, ...]],
    start: date,
    end: date,
) -> tuple[dict, dict, dict, int]:
    exact = defaultdict(list)
    ambiguity = defaultdict(set)
    stored_shapes = defaultdict(set)
    invalid_days = 0
    groups = defaultdict(set)
    legacy_keys = set()
    for key in keys:
        groups[key[:3]].add(key)
        legacy_keys.add(key[1:4])
    for row in rows:
        identity = _identity(row)
        local_keys = groups.get(identity[:3], ())
        origin_ok = _known_label(identity[3])
        unit_ok = _known_label(identity[4], _UNKNOWN_UNITS)
        related = [
            key for key in local_keys if (not origin_ok or key[3] == identity[3])
            and (not unit_ok or key[4] == identity[4])
        ]
        in_legacy_scope = identity[1:4] in legacy_keys
        if not related and not in_legacy_scope:
            continue
        try:
            day = calendar_day(row["report_date"])
        except ValueError:
            if related:
                invalid_days += 1
            continue
        if not start <= day <= end:
            continue
        if in_legacy_scope:
            stored_shapes[identity[1:4], day].add((identity[0], identity[4]))
        if not origin_ok or not unit_ok:
            for key in related:
                if not origin_ok:
                    ambiguity[key, day].add("unknown_origin")
                if not unit_ok:
                    ambiguity[key, day].add("unknown_unit")
        elif identity in keys:
            exact[identity, day].append(row)
    return exact, ambiguity, stored_shapes, invalid_days


def _base_report(status: str) -> dict:
    return {
        "schema": SCHEMA,
        "status": status,
        "source_authentication_performed": False,
        "training_authorized": False,
        "publication_authorized": False,
    }


def _scope_days(
    keys: set[tuple[str, ...]], start: date, end: date, cutoff: datetime, max_age_days: int
) -> tuple[int, date]:
    if cutoff.tzinfo is None or cutoff.utcoffset() is None:
        raise ValueError("Cutoff must have a known offset")
    clock_day = cutoff.astimezone(MANILA).date()
    date_count = (end - start).days + 1
    if (
        not 1 <= date_count <= MAX_DAYS or end > clock_day
        or not 1 <= len(keys) <= MAX_SERIES or not 0 <= max_age_days <= 31
        or start.year < 1970 or end.year > 9998
    ):
        raise ValueError("Invalid scope")
    return date_count, clock_day


def audit(
    rows: list[dict[str, str]],
    evidence: list[dict[str, str]],
    keys: set[tuple[str, ...]],
    start: date,
    end: date,
    cutoff: datetime,
    max_age_days: int,
) -> dict:
    days_in_scope, clock_day = _scope_days(keys, start, end, cutoff, max_age_days)
    days = [start + timedelta(days=i) for i in range(days_in_scope)]
    exact, unknown, legacy, invalid_rows = _select(rows, keys, start, end)
    reviewed, unknown_proof, _, invalid_evidence = _select(evidence, keys, start, end)
    vintages = defaultdict(set)
    cell_keys = defaultdict(set)
    for (key, day), proofs in reviewed.items():
        for proof in proofs:
            doc = (proof["source_pdf"], proof["pdf_sha256"])
            if _source(doc[0]) == ("daily_price_index", day) and _PDF_HASH.fullmatch(doc[1]):
                vintages[day].add(doc)
                cell_keys[day, doc, proof["pdf_page"], proof["pdf_cell"]].add(key)
    contested_cells = {
        (key, day) for (day, _, _, _), mapped in cell_keys.items() if len(mapped) > 1
        for key in mapped
    }
    reason_counts: Counter = Counter()
    complete_for_day: Counter = Counter()
    missing = 0
    breakdown = []
    for key in sorted(keys):
        series_status = {"series": "||".join(key), "missing_stored_dates": [], "blocked_dates": []}
        for day in days:
            group = exact.get((key, day), [])
            proofs = reviewed.get((key, day), [])
            reasons = set(unknown.get((key, day), ()))
            reasons.update("evidence_" + reason for reason in unknown_proof.get((key, day), ()))
            if len(vintages.get(day, ())) > 1:
                reasons.add("mixed_pdf_vintages_on_day")
            if (key, day) in contested_cells:
                reasons.add("reviewed_pdf_cell_reused_for_other_series")
            if len(legacy.get((key[1:4], day), ())) > 1:
                reasons.add("legacy_upsert_key_collision")
            if not group:
                reasons.add("missing_exact_stored_row")
                series_status["missing_stored_dates"].append(day.isoformat())
                missing += 1
            elif len(group) > 1:
                reasons.add("duplicate_exact_stored_rows")
            for row in group:
                reasons.update(_stored_reasons(row, day))
            if not proofs:
                reasons.add("missing_reviewed_pdf_cell")
            elif len(proofs) > 1:
                reasons.add("duplicate_reviewed_pdf_cells")
            for proof in proofs:
                reasons.update(_evidence_reasons(proof, day, key[4], cutoff))
            if len(group) == len(proofs) == 1:
                row, proof = group[0], proofs[0]
                if row["source_pdf"] != proof["source_pdf"]:
                    reasons.add("source_document_mismatch")
                stored_price = _positive_price(row["price_index"])
                reviewed_price = _positive_price(proof["price_index"])
                if stored_price is not None and reviewed_price is not None and stored_price != reviewed_price:
                    reasons.add("reviewed_price_mismatch")
            if reasons:
                reason_counts.update(reasons)
                series_status["blocked_dates"].append({"date": day.isoformat(), "reason_codes": sorted(reasons)})
            else:
                complete_for_day[day] += 1
        breakdown.append(series_status)
    complete = [day for day in days if complete_for_day[day] == len(keys)]
    continuous = None
    for day in days:
        if complete_for_day[day] != len(keys):
            break
        continuous = day
    latest = complete[-1] if complete else None
    age = (clock_day - latest).days if latest is not None else None
    blockers = set()
    if not evidence:
        blockers.add("no_review_evidence_rows")
    if invalid_rows:
        blockers.add("invalid_scoped_stored_report_dates")
    if invalid_evidence:
        blockers.add("invalid_scoped_evidence_report_dates")
    if len(complete) != len(days):
        blockers.add("incomplete_series_date_coverage")
    if age is None:
        blockers.add("no_fully_evidenced_day")
    elif age > max_age_days:
        blockers.add("stale_fully_evidenced_coverage")
    required_cells = len(keys) * len(days)
    consistent = sum(complete_for_day.values())
    raw_latest = max((day for _, day in exact), default=None)
    return {
        **_base_report("blocked" if blockers else "evidence_consistent_for_review"),
        "scope": {
            "start": start.isoformat(), "end": end.isoformat(),
            "cutoff_utc": cutoff.astimezone(timezone.utc).isoformat(),
            "cutoff_manila_day": clock_day.isoformat(), "max_age_days": max_age_days,
        },
        "required_series_dates": required_cells,
        "consistent_series_dates": consistent,
        "blocked_series_dates": required_cells - consistent,
        "missing_exact_stored_series_dates": missing,
        "invalid_scoped_stored_dates": invalid_rows,
        "invalid_scoped_evidence_dates": invalid_evidence,
        "latest_exact_stored_report_date": raw_latest.isoformat() if raw_latest else None,
        "latest_fully_evidenced_report_date": latest.isoformat() if latest else None,
        "latest_fully_evidenced_age_days": age,
        "continuous_evidence_through": continuous.isoformat() if continuous else None,
        "blocking_reasons": sorted(blockers),
        "affected_series_date_counts": dict(sorted(reason_counts.items())),
        "series": breakdown,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rows", required=True, help="Local stored price CSV; '-' for stdin")
    parser.add_argument("--evidence", help="Local reviewed PDF-cell CSV; '-' for stdin")
    parser.add_argument("--start", required=True, help="Inclusive Manila report date, YYYY-MM-DD")
    parser.add_argument("--end", required=True, help="Inclusive Manila report date, YYYY-MM-DD")
    parser.add_argument("--cutoff", required=True, help="ISO timestamp with a known offset")
    parser.add_argument("--series", required=True, action="append", help="category||product||variant||origin||unit")
    parser.add_argument("--max-age-days", type=int, default=7, help="Maximum evidence age; default 7")
    args = parser.parse_args(argv)
    try:
        keys = {_series(value) for value in args.series}
        if len(keys) != len(args.series) or args.rows == args.evidence == "-":
            raise ValueError("Ambiguous options")
        start, end, cutoff = calendar_day(args.start), calendar_day(args.end), instant(args.cutoff)
        # Reject implausible or reversed scopes before reading any export.
        _scope_days(keys, start, end, cutoff, args.max_age_days)
    except (ValueError, OverflowError):
        print(json.dumps({**_base_report("blocked"), "blocking_reasons": ["invalid_audit_scope"]}))
        return 2
    read_failed = None
    try:
        rows, row_digest = _read_csv(args.rows, TABLE_COLUMNS)
    except (OSError, ValueError, csv.Error):
        read_failed = "unreadable_or_invalid_stored_csv"
    if read_failed is None:
        try:
            proof, proof_digest = _read_csv(args.evidence, EVIDENCE_COLUMNS) if args.evidence else ([], None)
        except (OSError, ValueError, csv.Error):
            read_failed = "unreadable_or_invalid_evidence_csv"
    if read_failed is not None:
        print(json.dumps({**_base_report("blocked"), "blocking_reasons": [read_failed]}))
        return 2
    report = audit(rows, proof, keys, start, end, cutoff, args.max_age_days)
    report["input_sha256"] = {"stored_csv": row_digest, "reviewed_csv": proof_digest}
    if args.evidence is None:
        report["blocking_reasons"] = sorted(set(report["blocking_reasons"]) | {"evidence_csv_not_supplied"})
    print(json.dumps(report, ensure_ascii=True, allow_nan=False, sort_keys=True))
    return 0 if report["status"] == "evidence_consistent_for_review" else 1


if __name__ == "__main__":
    raise SystemExit(main())
