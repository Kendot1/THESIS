"""Offline, review-only cross-check of one already identified native NCR index cell.

Never infer a database series, authorize ingestion, or find/report prices from a URL.
Only the two explicit source identities below are supported; coordinates come
from the independent review rather than from a particular report's page layout.
"""
from datetime import date

from scraper.quarantined_ncr_dpi import HeaderCheckError, inspect_listed_ncr_dpi_header
from scraper.reviewed_ncr_native_cell import (
    ObservationHold, _check, _check_row_unit, _keys, _pin, _read_native_amount,
    _read_pinned_review, _same,
)

SCHEMA = "foodcast-listed-ncr-native-cell-review/v1"
_IDENTITIES = {
    "local_well_milled_rice": ("local commercial rice", "Well Milled", "1-19% bran streak"),
    "local_fresh_chilled_pork_belly": ("pork", "Belly (Liempo), Local", "Fresh or Chilled"),
}


def inspect_listed_ncr_cell(
    content, *, requested_identity, report_date, listing_url, listing_content,
    expected_listing_sha256, listed_pdf_url, download_url, expected_source_sha256,
    review_bytes, expected_review_sha256,
):
    """Return exactly one non-admitted, source-native price or raise.

    Both originals' pins and the independent review's pin must come from
    trusted records. Hashing newly supplied values does not establish authority.
    """
    _check(type(requested_identity) is str and requested_identity in _IDENTITIES,
           "unsupported_requested_identity")
    _check(type(report_date) is date and type(listing_url) is str and type(listed_pdf_url) is str
           and type(download_url) is str and listed_pdf_url == download_url
           and download_url.rsplit("/", 1)[-1].startswith("Daily-Price-Index-"),
           "listed_native_source_family")
    _pin(listing_content, expected_listing_sha256, 4 * 1024 * 1024, "listing_capture_sha256")
    _pin(content, expected_source_sha256, 16 * 1024 * 1024, "capture_sha256")
    packet = _read_pinned_review(review_bytes, expected_review_sha256)
    _keys(packet, "schema source listing header identity row unit")
    _check(packet["schema"] == SCHEMA, "evidence_schema")
    source = {"url": download_url, "sha256": expected_source_sha256,
              "printed_date": report_date.isoformat()}
    index = {"url": listing_url, "sha256": expected_listing_sha256, "bytes": len(listing_content),
             "listed_pdf_url": listed_pdf_url, "download_url": download_url}
    _check(_same(packet["source"], source) and _same(packet["listing"], index), "pinned_capture_identity")

    category, product, variant = _IDENTITIES[requested_identity]
    identity = {"source_native_id": requested_identity, "region": "NCR", "statistic": "ncr_prevailing_retail",
                "category": category, "product": product, "variant": variant, "origin": "Local", "unit": "PHP/kg"}
    _check(_same(packet["identity"], identity), "native_identity_attestation")
    row, unit = packet["row"], packet["unit"]
    _check_row_unit(row, unit, source)
    _check((row["section"].casefold(), row["commodity"], row["specification"])
           == (category, product, variant), "requested_row_native_labels")

    # Even the saved header must already describe *this* pair of originals
    # before a decoder opens. Recompute geometry below; a matching label alone
    # is not evidence for a row or even for the same document.
    declared = packet["header"]
    expected_binding = {
        "status": "listed_quarantined_header_verified_only", "source_family": "daily_price_index_dated",
        "basis": "official_index_section_and_ncr_weekday_header_v1",
        "requested_date": report_date.isoformat(), "printed_date": report_date.isoformat(),
        "source_sha256": expected_source_sha256, "source_url": download_url, "source_bytes": len(content),
        "listing_url": listing_url, "listing_sha256": expected_listing_sha256, "listing_bytes": len(listing_content),
        "listed_pdf_url": listed_pdf_url, "download_url": download_url, "page": 1, "table": 1, "header_row": 1,
        "prices_parsed": False, "physical_unit": None, "published_at": None,
        "approved_for_ingestion": False, "approved_for_training": False,
    }
    _check(type(declared) is dict and set(declared) == set(expected_binding) | {"header_cell_boxes"}
           and _same({k: declared[k] for k in expected_binding}, expected_binding)
           and type(declared["header_cell_boxes"]) is list and len(declared["header_cell_boxes"]) == 3,
           "pinned_listed_header")
    try:
        header = inspect_listed_ncr_dpi_header(
            content, requested=report_date, listing_url=listing_url, listing_content=listing_content,
            expected_listing_sha256=expected_listing_sha256, listed_pdf_url=listed_pdf_url,
            download_url=download_url, expected_sha256=expected_source_sha256,
        )
    except HeaderCheckError as exc:
        raise ObservationHold("listed_source_header") from exc
    _check(header["source_family"] == "daily_price_index_dated" and _same(header, packet["header"]),
           "listed_header_receipt")
    value = _read_native_amount(content, row, unit, listed=True)
    return {
        "status": "listed_native_observation_review_only", "source": source, "listing": index,
        "source_native_identity": identity, "prerequisite_sha256": expected_review_sha256,
        "row": {k: row[k] for k in ("page", "table", "section_row", "row", "section", "commodity", "specification")},
        "reported_price": value, "unit": unit["unit"], "unit_basis": unit["basis"],
        "unit_note_page": unit["note_page"], "published_at": None, "eligible_at_forecast_origin": None,
        "approved_for_ingestion": False, "approved_for_training": False,
    }
