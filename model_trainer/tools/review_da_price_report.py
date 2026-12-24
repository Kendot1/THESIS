"""Produce held-only DA NCR Average cell evidence from one pinned report.

The original parser and raw-capture audit establish local byte consistency and
a candidate transcription only. No review decision, model input, or forecast.
"""
from __future__ import annotations

import argparse
from decimal import Decimal
import hashlib
import importlib.util
import json
import math
from pathlib import Path
import re
import types

_spec = importlib.util.spec_from_file_location("paired_price_capture", Path(__file__).with_name("audit_price_news_capture.py"))
_base = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_base)
SCHEMA = "foodcast.held_da_price_report.v1"
PARSER_SHA256 = "e1a7c545380caa381a6e9ceb847297ac73b12003db57feeab52841cf88220e81"
SUPPORTED = {
    ("Fish", "Round Scad", "Standard", "kg", "Local"),
    ("Fish", "Round Scad", "Standard", "kg", "Imported"),
}
# These are known diagnostic errors from the frozen narrow parser. Unexpected
# parse/format failures reject the whole command, not just a single cell.
HOLD_ERRORS = {
    "missing or ambiguous identity": "missing_or_ambiguous_identity",
    "locator mismatch": "locator_mismatch",
    "ambiguous price cells": "ambiguous_price_cells",
    "ambiguous price range": "ambiguous_price_range",
    "missing geometry": "missing_geometry",
    "fish section boundary missing": "missing_section_boundary",
    "fish section geometry missing": "missing_section_geometry",
    "unit or category not established": "unit_or_category_not_established",
}


def parser():
    # Execute only the adjacent, reviewed parser bytes, not an arbitrary path
    # or an unpinned module found on PATH. Permit checkout-only CRLF conversion.
    path = Path(__file__).with_name("da_ncr_parser.py")
    _base.regular_path(path)
    raw = path.read_bytes().replace(b"\r\n", b"\n")
    _base.require(_base.digest(raw) == PARSER_SHA256, "unexpected_narrow_parser")
    module = types.ModuleType("_frozen_da_ncr_parser")
    exec(compile(raw, str(path), "exec"), module.__dict__)
    _base.require(set(module.CROSSWALK.values()) == SUPPORTED, "unexpected_narrow_parser")
    return module.parse_average


def coordinate(value):
    _base.require(type(value) is str and re.fullmatch(r"[1-9][0-9]{0,3}", value), "invalid_cell_locator")
    return int(value)


def requests(cells):
    _base.require(isinstance(cells, (list, tuple)) and 1 <= len(cells) <= 8, "invalid_cell_count")
    seen_identities, seen_locations = set(), set()
    shaped = []
    for row in cells:
        _base.require(isinstance(row, (list, tuple)) and len(row) == 9
                      and all(type(s) is str for s in row), "invalid_cell_request")
        ident = tuple(row[:5])
        # Limit and preserve exact labels; never silently trim or case-fold.
        _base.require(all(s and s == s.strip() and len(s) <= 100
                          and all(" " <= x <= "~" for x in s) for s in ident), "invalid_identity")
        loc = (*map(coordinate, row[5:8]), row[8])
        _base.require(loc[-1] in ("left", "right"), "invalid_cell_locator")
        _base.require(ident not in seen_identities and loc not in seen_locations, "duplicate_cell_request")
        seen_identities.add(ident)
        seen_locations.add(loc)
        shaped.append((ident, loc))
    return shaped


def report_input(capture, manifest_pin, as_of, report_id, report_date):
    _base.require(type(manifest_pin) is str and _base.HEX.fullmatch(manifest_pin), "manifest_pin_required")
    _base.require(type(report_id) is str and re.fullmatch(r"report-[0-9]{3}", report_id), "invalid_report_id")
    day = _base.day(report_date)
    # The existing audit binds every referenced byte, source-listing URL and time.
    inventory = _base.audit(capture, as_of, manifest_pin)
    _base.require(inventory["issue_eligible"] is False and inventory["audit_status"] == "local_inventory_consistent",
                  "capture_not_audited")
    # Reread only the selected files with that very same independent manifest pin,
    # so replacement after the inventory check cannot change the consumed report.
    package = _base.Package(capture, manifest_pin)
    m = package.manifest
    package.start, package.dead = (_base.stamp(m[key]) for key in ("started_at", "completed_at"))
    rows = [r for r in m["da"]["reports"] if r["receipt"] == report_id + ".receipt.json"]
    _base.require(len(rows) == 1, "missing_or_ambiguous_report")
    row = rows[0]
    _base.require(row["listing_report_date"] == report_date, "report_listing_date_mismatch")
    _base.require(row["raw_status"] == "captured" and row["model_status"] == "unavailable"
                  and row["feature_ready_at"] is None and row["cells"] == report_id + ".cells.json",
                  "unsupported_report_status")
    receipt, pdf = package.observe("da", report_id, "pdf")
    side = _base.decode(package.read("da/" + row["cells"]))
    _base.require(pdf.startswith(b"%PDF-") and receipt["sha256"] == side["pdf_sha256"], "report_parse_binding_mismatch")
    _base.require(_base.stamp(receipt["finished_at"]) <= _base.stamp(side["parsed_at"]) <= package.dead,
                  "report_parse_binding_mismatch")
    return day, pdf, {
        "capture_manifest_sha256": manifest_pin, "report_id": report_id, "report_date": report_date,
        "receipt_sha256": package.files["da/" + row["receipt"]], "pdf_sha256": receipt["sha256"],
        "cells_sidecar_sha256": package.files["da/" + row["cells"]],
        "receipt_observed_at_recorded": receipt["observed_at"], "receipt_finished_at_recorded": receipt["finished_at"],
        "sidecar_parsed_at_recorded": side["parsed_at"], "capture_completed_at_recorded": m["completed_at"],
        "parser_lf_sha256": PARSER_SHA256,
    }


def bbox(value):
    _base.require(isinstance(value, (tuple, list)) and len(value) == 4
                  and all(type(n) in (int, float) and math.isfinite(n) for n in value), "unexpected_parser_geometry")
    _base.require(value[0] < value[2] and value[1] < value[3], "unexpected_parser_geometry")
    return list(value)


def transcribe(parsed, digest, day, pdf, identity, location):
    p, t, r, s = location
    result = {
        "requested_identity": list(identity),
        "requested_cell": {"page": p, "table": t, "table_row": r, "side": s},
        "statistic": "average", "review_status": "not_reviewed",
        "source_authenticated": False, "identity_authenticated": False, "time_authenticated": False,
        "feature_ready_at": None, "model_eligible": False, "issue_eligible": False,
        "status": "held", "reason": "unsupported_identity",
    }
    if identity not in SUPPORTED:
        return result
    try:
        value = parsed(pdf, digest, day, identity, page=p, table=t, row=r, side=s)
    except ValueError as error:
        reason = HOLD_ERRORS.get(str(error))
        if reason is None:
            raise _base.Rejected("narrow_parser_rejected_report") from None
        result["reason"] = reason
        return result
    _base.require(tuple(value["identity"]) == identity and (value["page"], value["table"], value["row"], value["side"]) == location
                  and value["pdf_sha256"] == digest and value["source_authenticated"] is False
                  and value["identity_authenticated"] is False, "unexpected_parser_result")
    label = " ".join((identity[-1], "Round Scad (Galunggong)"))
    _base.require(value["label"] == label and type(value["average"]) is Decimal
                  and value["average"].is_finite() and value["average"] > 0, "unexpected_parser_result")
    lb, ab = bbox(value["label_bbox"]), bbox(value["average_bbox"])
    _base.require(lb[2] < ab[0] and max(lb[1], ab[1]) < min(lb[3], ab[3]), "unexpected_parser_geometry")
    result.update(reason="awaiting_independent_mapping_and_timing_review",
                  candidate_average_transcription=format(value["average"], "f"),
                  label_evidence=label, label_bbox=lb, average_bbox=ab)
    return result


def review(capture, manifest_pin, as_of, report_id, report_date, cells, *, statistic="average"):
    _base.require(statistic == "average", "unsupported_statistic")
    shaped = requests(cells)
    day, pdf, evidence = report_input(capture, manifest_pin, as_of, report_id, report_date)
    # Verify the parser even if every requested identity was unsupported.
    parsed = parser()
    rows = [transcribe(parsed, evidence["pdf_sha256"], day, pdf, identity, loc) for identity, loc in shaped]
    return {"schema": SCHEMA, "status": "held_review_candidates_only", "report": evidence,
            "as_of": _base.stamp(as_of).isoformat(), "candidates": rows,
            "held_count": len(rows), "reviewed_count": 0, "model_ready_count": 0,
            "source_authenticity": "not_established", "issue_eligible": False}


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--capture", required=True, metavar="LOCAL_RUN")
    p.add_argument("--manifest-sha256", required=True)
    p.add_argument("--as-of", required=True, metavar="OFFSET_TIMESTAMP")
    p.add_argument("--report-id", required=True, metavar="report-NNN")
    p.add_argument("--report-date", required=True, metavar="YYYY-MM-DD")
    p.add_argument("--statistic", choices=["average"], default="average")
    p.add_argument("--cell", action="append", nargs=9, required=True,
                   metavar=("CATEGORY", "PRODUCT", "VARIANT", "UNIT", "ORIGIN", "PAGE", "TABLE", "ROW", "SIDE"))
    args = p.parse_args(argv)
    try:
        result = review(args.capture, args.manifest_sha256, args.as_of, args.report_id,
                        args.report_date, args.cell, statistic=args.statistic)
    except (OSError, ValueError, KeyError, TypeError, AttributeError, IndexError,
            ImportError, RecursionError, OverflowError) as error:
        reason = str(error) if isinstance(error, _base.Rejected) else "missing_or_invalid_price_report"
        print(json.dumps({"schema": SCHEMA, "status": "rejected", "reason": reason,
                          "model_ready_count": 0, "issue_eligible": False}, sort_keys=True))
        return 1
    print(json.dumps(result, ensure_ascii=True, sort_keys=True, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
