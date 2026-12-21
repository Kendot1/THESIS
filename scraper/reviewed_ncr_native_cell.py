"""Read one native cell for private review, never for automatic ingestion.

The caller supplies independent pins for the captured original and the already
reviewed prerequisite bundle. A new digest of an untrusted bundle is not an
attestation. No downloader, CLI, price writer, DB client or model integration.
"""
from datetime import date
from decimal import Decimal
from hashlib import sha256
from io import BytesIO
import json
import math
import re

import pdfplumber
from pdfplumber.utils import extract_text, extract_words

from scraper.quarantined_ncr_dpi import HeaderCheckError, inspect_quarantined_ncr_dpi


class ObservationHold(ValueError):
    """A required gate failed. No price is returned."""


def _check(ok, reason):
    if not ok:
        raise ObservationHold(reason)


def _keys(obj, names):
    _check(type(obj) is dict and set(obj) == set(names.split()), "evidence_schema")


def _unique(pairs):
    out = {}
    for key, value in pairs:
        _check(key not in out, "duplicate_evidence_key")
        out[key] = value
    return out


def _invalid_number(_):
    raise ObservationHold("nonfinite_json")


def _same(a, b):
    # In Python True == 1; evidence identity must not equate distinct JSON types.
    return json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True)


def _pin(content, expected, limit, gate):
    _check(type(content) is bytes and 0 < len(content) <= limit
           and type(expected) is str and re.fullmatch(r"[0-9a-f]{64}", expected)
           and sha256(content).hexdigest() == expected, gate)


def _label(v):
    return type(v) is str and 0 < len(v) <= 200 and " ".join(v.split()) == v


def _positive_index(v, hi):
    return type(v) is int and 1 <= v <= hi


def _read_pinned_review(bundle_bytes, bundle_pin):
    _pin(bundle_bytes, bundle_pin, 16 * 1024, "review_bundle_sha256")
    try:
        bundle = json.loads(bundle_bytes.decode("utf-8"), object_pairs_hook=_unique,
                            parse_constant=_invalid_number)
    except (UnicodeError, json.JSONDecodeError, RecursionError):
        raise ObservationHold("invalid_review_json") from None
    return bundle


def _check_row_unit(row, unit, source):
    _keys(row, "source page table section_row row section commodity specification")
    _check(row["source"] == source and _positive_index(row["page"], 64)
           and type(row["table"]) is int and row["table"] == 1
           and _positive_index(row["section_row"], 512)
           and _positive_index(row["row"], 512)
           and 1 < row["section_row"] < row["row"], "row_location")
    _check(all(_label(row[k]) for k in ("section", "commodity"))
           and (row["specification"] == "" or _label(row["specification"])), "row_labels")
    # V1 handles only the non-exception agri-fishery kg rule. Reject explicit
    # exception families even if a reviewed packet inadvertently assigns kg.
    labels = " ".join(row[k] for k in ("section", "commodity", "specification")).casefold()
    _check(not re.search(r"\b(?:eggs?|cooking oil|salt|sugar)\b", labels), "exceptional_unit_family")
    _keys(unit, "source applies_to basis unit note_page note_text exceptions_reviewed")
    # A reviewed mapping, including consideration of exceptions, is mandatory.
    # Neither "P/UNIT" nor a weight printed in a specification establishes a price unit.
    _check(unit["source"] == source and _same(unit["applies_to"], row), "unit_row_binding")
    _check(unit["basis"] == "reviewed_final_note_applies_to_this_row"
           and unit["exceptions_reviewed"] is True
           and unit["unit"] == "PHP/kg" and _positive_index(unit["note_page"], 64)
           and unit["note_page"] >= row["page"], "unit_evidence")
    _check(unit["note_text"] == "Agri-fishery commodities except egg: Peso per Kilogram",
           "unsupported_unit_rule")


def _claims(native, day, url, digest, bundle_bytes, bundle_pin):
    _check(type(day) is date and type(url) is str, "source_identity")
    _pin(native, digest, 16 * 1024 * 1024, "capture_sha256")
    bundle = _read_pinned_review(bundle_bytes, bundle_pin)
    _keys(bundle, "schema source header row unit")
    _check(bundle["schema"] == "foodcast-ncr-native-row-review/v1", "evidence_schema")
    source = {"sha256": digest, "printed_date": day.isoformat(), "url": url}
    _check(bundle["source"] == source, "source_identity")
    row, unit = bundle["row"], bundle["unit"]
    _check_row_unit(row, unit, source)
    # Match the independently reviewed complete header to the public verifier's
    # fresh result, including its date, official URL, statistic and column geometry.
    try:
        actual = inspect_quarantined_ncr_dpi(native, day, url, digest)
    except HeaderCheckError as exc:
        raise ObservationHold("source_header") from exc
    _check(_same(actual, bundle["header"]),
           "header_receipt")
    return row, unit


def _cell_words(page, box, cap=220):
    x0, y0, x1, y1 = box
    chars, seen = [], set()
    for ch in page.chars:
        if x0 <= (ch["x0"] + ch["x1"]) / 2 < x1 and y0 <= (ch["top"] + ch["bottom"]) / 2 < y1:
            key = tuple(ch[k] for k in ("text", "fontname", "size", "x0", "x1", "top", "bottom"))
            if key not in seen:
                seen.add(key)
                chars.append(ch)
            _check(len(chars) <= cap, "cell_text_budget")
    words = extract_words(chars, x_tolerance=3, y_tolerance=3, keep_blank_chars=False,
                          use_text_flow=False)
    return " ".join(w["text"] for w in words)


def _boxes(row):
    return sorted(c for c in row.cells if c is not None)


def _near(a, b):
    return abs(a - b) <= 1.0


def _shape(cells, bounds, page):
    x0, y0, x1, y1 = bounds
    return (bool(cells) and all(len(b) == 4 and all(map(math.isfinite, b))
                                and 0 <= b[0] < b[2] <= page.width + 1
                                and 0 <= b[1] < b[3] <= page.height + 1 for b in cells)
            and all(_near(b[1], cells[0][1]) and _near(b[3], cells[0][3]) for b in cells)
            and _near(cells[0][0], x0) and _near(cells[-1][2], x1)
            and y0 - 1 <= cells[0][1] < cells[0][3] <= y1 + 1
            and all(_near(a[2], b[0]) for a, b in zip(cells, cells[1:])))


# Known DA category bands are *not* data rows just because a line happens
# to split them into two or three ruled cells. This is a rejection vocabulary
# for the narrowly listed rice/pork review, not a way to assign categories.
_LISTED_SECTION_LABELS = frozenset({
    "imported commercial rice", "local commercial rice", "commercial rice",
    "imported", "local", "pork", "beef", "poultry", "corn", "corn products",
    "legumes", "fish", "fish products", "livestock & poultry", "products",
    "lowland vegetables", "highland vegetables", "spices", "fruits",
    "other basic commodities", "beef meat products", "pork meat products",
    "other livestock meat products", "poultry products",
})


def _has_glyph_geometry(page, box):
    # Position only: do not decode, concatenate or interpret a neighboring amount.
    x0, y0, x1, y1 = box
    return any(x0 <= (ch["x0"] + ch["x1"]) / 2 < x1
               and y0 <= (ch["top"] + ch["bottom"]) / 2 < y1 for ch in page.chars)


def _price(page, row, *, listed=False):
    tables = page.find_tables(table_settings={"vertical_strategy": "lines",
                                               "horizontal_strategy": "lines"})
    _check(tables and not any(_near(t.bbox[1], tables[0].bbox[1]) for t in tables[1:]),
           "unambiguous_first_table")
    table = tables[0]
    _check(row["row"] <= len(table.rows) <= 128, "row_location_or_table_budget")
    header = _boxes(table.rows[0])
    _check(len(header) == 3 and _shape(header, table.bbox, page)
           and _near(header[0][1], table.bbox[1]), "native_columns")
    roles = tuple(_cell_words(page, b).upper() for b in header)
    _check(roles == ("COMMODITY", "SPECIFICATION", "PREVAILING RETAIL PRICE PER UNIT (P/UNIT)"),
           "target_table_roles")
    section = _boxes(table.rows[row["section_row"] - 1])
    _check(len(section) == 1 and _shape(section, table.bbox, page)
           and _cell_words(page, section[0]) == row["section"], "native_section")
    if listed:
        # The new source-specific schema cannot choose one of two sections of
        # the same name in the target table. Inspect only full-width labels.
        same_sections = []
        for ordinal, other in enumerate(table.rows[1:], 2):
            labels = _boxes(other)
            if (len(labels) == 1 and _shape(labels, table.bbox, page)
                    and _cell_words(page, labels[0]).casefold() == row["section"].casefold()):
                same_sections.append(ordinal)
        _check(same_sections == [row["section_row"]], "unique_native_section")
    # Match one identity within its native section. A later full-width band is
    # a new section; split/merged columns are not evidence for either a label
    # or a price. Inspect neighboring labels, never their amounts.
    target, matches = None, []
    for ordinal, raw in enumerate(table.rows[row["section_row"]:], row["section_row"] + 1):
        cells = _boxes(raw)
        if len(cells) == 1 and _shape(cells, table.bbox, page):
            break
        _check(len(cells) == 3 and _shape(cells, table.bbox, page)
               and all(_near(a[0], b[0]) and _near(a[2], b[2])
                       for a, b in zip(cells, header)), "native_row_columns_or_section")
        commodity, spec = _cell_words(page, cells[0]), _cell_words(page, cells[1])
        _check(commodity.upper() != "COMMODITY", "repeated_table_header")
        if listed:
            # A three-column divider changes (or obscures) the governing native
            # section. Do not cross it to select a later price under a prior origin.
            labels = (commodity.casefold(), spec.casefold(), (commodity + " " + spec).casefold())
            _check(bool(commodity and spec)
                   and not any(label in _LISTED_SECTION_LABELS for label in labels),
                   "ambiguous_split_section_or_missing_identity")
            if (commodity, spec) != (row["commodity"], row["specification"]):
                _check(_has_glyph_geometry(page, cells[2]), "ambiguous_split_section_or_missing_identity")
        if (commodity, spec) == (row["commodity"], row["specification"]):
            matches.append(ordinal)
            target = cells[2]
    _check(matches == [row["row"]], "native_row_identity")
    amount = _cell_words(page, target, cap=32)
    match = re.fullmatch(r"(?:(?:PHP|P|₱) ?)?((?:0|[1-9][0-9]{0,8}|[1-9][0-9]{0,2}(?:,[0-9]{3}){1,2})\.[0-9]{2})",
                         amount, flags=re.ASCII)
    _check(match is not None, "one_printed_price")
    value = Decimal(match[1].replace(",", ""))
    _check(value > 0, "positive_price")
    return format(value, "f")


def _unit_note(page, attested, *, listed=False):
    tables = page.find_tables(table_settings={"vertical_strategy": "lines",
                                               "horizontal_strategy": "lines"})
    _check(bool(tables), "final_page_table_boundary")
    bottom = max(t.bbox[3] for t in tables)
    chars = [ch for ch in page.chars if ch["top"] >= bottom]
    _check(0 < len(chars) <= 6500, "final_note_budget")
    text = extract_text(chars, x_tolerance=3, y_tolerance=3, layout=False)
    lines = [" ".join(v.casefold().strip(" \t•").split()) for v in text.splitlines() if v.strip()]
    note = r"(?:\(c\)|c[.)])" if listed else r"(?:\(c\)|c\.)"
    heads = [i for i, v in enumerate(lines) if re.fullmatch(
        r"(?:note )?" + note + r"[ :.-]+price per unit[.:]?", v)]
    _check(len(heads) == 1, "unique_final_note_c")
    accepted = {attested.casefold(): "general", "cooking oil: peso per liter": "oil",
                "egg: peso per piece": "egg", "eggs: peso per piece": "egg",
                "salt and sugar: peso per kilogram": "salt/sugar"}
    found = set()
    next_note = r"(?:\([a-z]\)|[a-z][.)])" if listed else r"(?:\([a-z]\)|[a-z]\.)"
    for v in lines[heads[0] + 1:]:
        if re.match(r"^(?:note )?" + next_note + r"\s", v):
            if listed:
                _check(re.fullmatch(r"(?:note )?(?:\(d\)|d[.)])[ :.-]+covered markets?[:.]?", v),
                       "unsupported_next_unit_note")
            break
        # Unknown or conflicting exceptions must not be silently ignored.
        if not v:
            continue
        kind = accepted.get(v)
        _check(kind is not None and kind not in found, "unambiguous_native_unit_rule")
        found.add(kind)
    _check("general" in found, "unambiguous_native_unit_rule")
    if listed:
        _check(found == {"general", "oil", "egg", "salt/sugar"}, "all_listed_unit_clauses")


def _read_native_amount(content, row, unit, *, listed=False):
    # Request the successor as a metadata sentinel. Never decode it: its very
    # presence means the alleged final note page is not final.
    selected = sorted({row["page"], unit["note_page"], unit["note_page"] + 1})
    with pdfplumber.open(BytesIO(content), pages=selected) as pdf:
        pages = {p.page_number: p for p in pdf.pages}
        _check(set(pages) == {row["page"], unit["note_page"]}, "native_row_or_final_note_page")
        _unit_note(pages[unit["note_page"]], unit["note_text"], listed=listed)
        return _price(pages[row["page"]], row, listed=listed)


def inspect_reviewed_ncr_cell(content, *, report_date, source_url, expected_source_sha256,
                              review_bytes, expected_review_sha256):
    """Return one non-admitted observation, or raise; input is never persisted."""
    row, unit = _claims(content, report_date, source_url, expected_source_sha256,
                        review_bytes, expected_review_sha256)
    value = _read_native_amount(content, row, unit)
    return {"status": "source_observation_review_only", "source": row["source"],
            "prerequisite_sha256": expected_review_sha256,
            "row": {k: row[k] for k in ("page", "table", "row", "section_row", "section",
                                        "commodity", "specification")},
            "reported_price": value, "unit": unit["unit"], "unit_basis": unit["basis"],
            "unit_note_page": unit["note_page"], "published_at": None,
            "eligible_at_forecast_origin": None, "approved_for_ingestion": False,
            "approved_for_training": False}
