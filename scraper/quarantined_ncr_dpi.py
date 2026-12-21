"""Read-only first-page evidence for the NCR weekday-title Daily Price Index layout.

This is not the strict collector or a fallback price parser. It accepts bytes already
in quarantine, verifies them against the caller's independent digest, and never
fetches a URL, writes a receipt, extracts a data row, or approves any observations.
"""
from datetime import date
from hashlib import sha256
from io import BytesIO
import math
import re

import pdfplumber
from pdfplumber.utils import extract_text, extract_words


class HeaderCheckError(ValueError):
    """Named evidence gate, with no price or untrusted PDF text in the message."""


_MONTHS = ("January", "February", "March", "April", "May", "June",
           "July", "August", "September", "October", "November", "December")
_WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
_MONTH = "|".join(_MONTHS)
_WEEKDAY = "|".join(_WEEKDAYS)
_TITLE = "daily price index"
_REGION = "national capital region (ncr)"
_CAPTION = "prevailing retail price of agri-fishery commodities in selected wet markets"
_DATED_TITLE = re.compile(
    rf"\((?P<weekday>{_WEEKDAY}), (?P<month>{_MONTH}) (?P<day>[0-9]{{1,2}}), (?P<year>[0-9]{{4}})\)",
    re.IGNORECASE | re.ASCII,
)
_OTHER_DATE = re.compile(
    rf"\b(?:({_MONTH})\s+[0-9]{{1,2}},?\s+[0-9]{{4}}|[0-9]{{1,2}}\s+({_MONTH}),?\s+[0-9]{{4}}|"
    r"[0-9]{4}[-/][0-9]{1,2}[-/][0-9]{1,2}|[0-9]{1,2}[-/][0-9]{1,2}[-/][0-9]{4})\b",
    re.IGNORECASE | re.ASCII,
)
# A review of the retained listing+header requires one printed date, not a
# second abbreviated or ordinal date above the table. A weekday prefix is
# optional here: any complete named calendar date in the rest of the heading
# is already conflicting evidence. The *primary* title stays stricter.
_NAMED_MONTH = "(?:" + "|".join((*_MONTHS, *(m[:3] for m in _MONTHS), "Sept")) + r")\.?"
_DOM = r"(?:0?[1-9]|[12][0-9]|3[01])(?:st|nd|rd|th)?"
_SEP = r"(?:\s+|\s*[-./]\s*)"
_BEFORE_YEAR = r"(?:\s+|\s*[,./-]\s*)"
_LISTED_OTHER_NAMED_DATE = re.compile(
    rf"(?<![A-Za-z0-9])(?:{_NAMED_MONTH}{_SEP}{_DOM}|{_DOM}{_SEP}{_NAMED_MONTH})"
    rf"{_BEFORE_YEAR}[0-9]{{4}}(?![A-Za-z0-9])", re.IGNORECASE | re.ASCII,
)
_ROLES = (("COMMODITY",), ("SPECIFICATION",),
          ("PREVAILING", "RETAIL", "PRICE", "PER", "UNIT", "(P/UNIT)"))


def _ensure(condition, gate):
    if not condition:
        raise HeaderCheckError(gate)


def _source_agrees(url, requested):
    _ensure(type(requested) is date and isinstance(url, str), "requested_date_and_source_url")
    # Only the witnessed AFC filename family. The older explicit-field collector
    # retains its own official URL and layout policies; do not broaden those here.
    path = (f"/wp-content/uploads/{requested:%Y/%m}/{_MONTHS[requested.month - 1]}"
            f"-{requested.day}-{requested.year:04d}-DPI-AFC.pdf")
    _ensure(url in {"https://da.gov.ph" + path, "https://www.da.gov.ph" + path},
            "official_filename_requested_date")


def _header_cells(page):
    tables = page.find_tables()
    _ensure(bool(tables), "native_first_table")
    table = tables[0]
    _ensure(not any(abs(other.bbox[1] - table.bbox[1]) <= 1.0 for other in tables[1:]),
            "unambiguous_first_table")
    rows = table.rows
    _ensure(bool(rows), "first_native_row")
    cells = [cell for cell in rows[0].cells if cell is not None]
    _ensure(len(cells) == 3 and len(set(cells)) == 3, "three_native_cells")
    boxes = sorted(cells)
    _ensure(all(len(c) == 4 and all(math.isfinite(v) for v in c)
                and c[0] < c[2] and c[1] < c[3] for c in boxes), "finite_native_cells")
    tol = 1.0
    _ensure(all(abs(c[1] - boxes[0][1]) <= tol and abs(c[3] - boxes[0][3]) <= tol for c in boxes)
            and all(abs(a[2] - b[0]) <= tol for a, b in zip(boxes, boxes[1:]))
            and abs(boxes[0][0] - table.bbox[0]) <= tol
            and abs(boxes[-1][2] - table.bbox[2]) <= tol
            and abs(boxes[0][1] - table.bbox[1]) <= tol, "contiguous_first_native_row")
    return boxes


def _distinct(chars):
    # Collapse only true geometric overprints, not repeated labels at other positions.
    seen = set()
    for ch in chars:
        key = tuple(ch.get(k) for k in ("text", "fontname", "size", "x0", "x1", "top", "bottom"))
        if key not in seen:
            seen.add(key)
            yield ch


def _printed_header(page, top, requested, *, listing_bound=False):
    # No flattened page or data-row text. Extract lines only above the first
    # ruled row's measured top; no crop depends on a particular PDF position.
    chars = list(_distinct(ch for ch in page.chars if ch["bottom"] <= top))
    upper = extract_text(chars, x_tolerance=3, y_tolerance=3, layout=False)
    lines = [" ".join(line.casefold().split()) for line in upper.splitlines() if line.strip()]
    block = " ".join(lines)
    _ensure(not re.search(r"\bdate\s+of\s+monitoring\b", block), "explicit_monitoring_field_not_this_layout")
    _ensure(lines.count(_TITLE) == 1 and lines.count(_REGION) == 1, "one_exact_ncr_dpi_title")
    start = lines.index(_TITLE)
    if listing_bound:
        # The indexed, independently witnessed layout also names the agency. A
        # second report's heading above the first table leaves its identity in doubt.
        _ensure(lines.count("department of agriculture") == 1 and start > 0
                and lines[start - 1] == "department of agriculture", "agency_above_index_title")
        _ensure(not any(label in block for label in
                        ("daily retail price range", "price monitoring", "noche buena price guide",
                         "weekly average prices")), "single_index_report_family")
    _ensure(start + 2 < len(lines) and lines[start + 1] == _REGION, "three_adjacent_title_lines")
    match = _DATED_TITLE.fullmatch(lines[start + 2])
    _ensure(match is not None, "parenthesized_weekday_date")
    month = next(i for i, name in enumerate(_MONTHS, 1) if name.casefold() == match["month"].casefold())
    try:
        printed = date(int(match["year"]), month, int(match["day"]))
    except ValueError:
        raise HeaderCheckError("valid_printed_calendar_date") from None
    _ensure(match["weekday"].casefold() == _WEEKDAYS[printed.weekday()].casefold(), "printed_weekday_agrees")
    _ensure(printed == requested, "printed_requested_date_agree")
    _ensure(len(_OTHER_DATE.findall(block)) == 1, "one_unambiguous_printed_date")
    if listing_bound:
        # Exclude the already validated primary date line; keep the two sides
        # separate so removing it cannot manufacture a neighboring date.
        _ensure(not any(_LISTED_OTHER_NAMED_DATE.search(" ".join(side))
                        for side in (lines[:start + 2], lines[start + 3:])),
                "one_unambiguous_printed_date")
    # Complete line(s), not a substring of a wrong region/statistic's caption.
    # The start/end must be whole lines, preserving wrap without reading columns.
    words = _CAPTION.split()
    matches = 0
    for n, line in enumerate(lines):
        if not (line == words[0] or line.startswith(words[0] + " ")):
            continue
        joined = ""
        for part in lines[n:]:
            joined = (joined + " " + part).strip()
            if joined == _CAPTION:
                matches += 1
                break
            if not _CAPTION.startswith(joined + " "):
                break
    _ensure(matches == 1 and block.count("commodities in selected wet markets") == 1,
            "one_exact_retail_market_caption")
    return printed


def _check_roles(page, boxes):
    for pos, ((x0, top, x1, bottom), role) in enumerate(zip(boxes, _ROLES), 1):
        chars = _distinct(ch for ch in page.chars
                          if x0 <= (ch["x0"] + ch["x1"]) / 2 < x1
                          and top <= (ch["top"] + ch["bottom"]) / 2 < bottom)
        words = extract_words(list(chars), x_tolerance=3, y_tolerance=3,
                              keep_blank_chars=False, use_text_flow=False)
        _ensure(tuple(w["text"].upper() for w in words) == role, f"native_header_role_{pos}")


def inspect_quarantined_ncr_dpi(content, requested, source_url, expected_sha256):
    """Check identity and a printed header only. No admission or implicit fallback.

    source_url and expected_sha256 describe a previously captured original, not
    independent proof of when the source was published or of any commodity unit.
    """
    _source_agrees(source_url, requested)
    return _inspect_captured_header(content, requested, source_url, expected_sha256)


def _inspect_captured_header(content, requested, source_url, expected_sha256, *, listing_bound=False):
    # The appropriate caller has already checked its own URL policy.
    _ensure(isinstance(content, bytes) and 0 < len(content) <= 16 * 1024 * 1024, "pdf_byte_budget")
    _ensure(isinstance(expected_sha256, str) and re.fullmatch(r"[0-9a-f]{64}", expected_sha256)
            and sha256(content).hexdigest() == expected_sha256, "capture_sha256")
    _ensure(content.startswith(b"%PDF-"), "pdf_signature")
    with pdfplumber.open(BytesIO(content), pages=[1]) as pdf:
        _ensure(len(pdf.pages) == 1, "first_page_present")
        page = pdf.pages[0]
        boxes = _header_cells(page)
        printed = _printed_header(page, boxes[0][1], requested, listing_bound=listing_bound)
        _check_roles(page, boxes)
    return {
        "status": "quarantined_header_verified_only",
        "basis": "page_1_ncr_dpi_weekday_title_caption_native_retail_roles_v1",
        "requested_date": requested.isoformat(), "printed_date": printed.isoformat(),
        "source_url": source_url, "source_sha256": expected_sha256, "source_bytes": len(content),
        "page": 1, "table": 1, "header_row": 1,
        "header_cell_boxes": [list(box) for box in boxes],
        "published_at": None, "physical_unit": None, "prices_parsed": False,
        "approved_for_ingestion": False, "approved_for_training": False,
    }


def inspect_listed_ncr_dpi_header(content, *, requested, listing_url, listing_content,
                                  expected_listing_sha256, listed_pdf_url, download_url, expected_sha256):
    """Read one retained official listing and PDF in memory; return non-admitting header evidence.

    URLs and digests must come from the original trusted capture, not be asserted
    from these same inputs during review. This function never downloads anything.
    """
    from .quarantine_index import select_quarantine_index_link

    _ensure(type(requested) is date, "requested_calendar_date")
    hosts = ("https://www.da.gov.ph", "https://da.gov.ph")
    _ensure(type(listing_url) is str and listing_url in
            tuple(host + "/price-monitoring/" for host in hosts), "official_index_url")
    _ensure(type(listing_content) is bytes and 0 < len(listing_content) <= 4 * 1024 * 1024,
            "index_byte_budget")
    _ensure(type(expected_listing_sha256) is str and re.fullmatch(r"[0-9a-f]{64}", expected_listing_sha256)
            and sha256(listing_content).hexdigest() == expected_listing_sha256, "index_capture_sha256")
    _ensure(type(listed_pdf_url) is str and type(download_url) is str
            and listed_pdf_url == download_url, "listed_final_url_agree")
    folder = f"/wp-content/uploads/{requested.year:04d}/{requested.month:02d}/"
    stamp = f"{_MONTHS[requested.month - 1]}-{requested.day}-{requested.year:04d}"
    families = {host + folder + name: family for host in hosts for name, family in (
        (stamp + "-DPI-AFC.pdf", "dated_dpi_afc"),
        ("Daily-Price-Index-" + stamp + ".pdf", "daily_price_index_dated"))}
    _ensure(listed_pdf_url in families, "official_header_family_requested_date")
    try:
        selected = select_quarantine_index_link(listing_content.decode("utf-8"), requested,
                                                review_listing_url=listing_url)
    except (ValueError, AssertionError):
        # HTMLParser can raise AssertionError for malformed marked sections.
        raise HeaderCheckError("visible_unique_official_index_row") from None
    _ensure(selected == listed_pdf_url, "visible_row_matches_capture_url")

    result = _inspect_captured_header(content, requested, download_url, expected_sha256, listing_bound=True)
    return {**result, "status": "listed_quarantined_header_verified_only",
            "basis": "official_index_section_and_ncr_weekday_header_v1",
            "source_family": families[selected], "listing_url": listing_url,
            "listing_sha256": expected_listing_sha256, "listing_bytes": len(listing_content),
            "listed_pdf_url": selected, "download_url": download_url}
