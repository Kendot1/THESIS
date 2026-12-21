"""Stage one exact official Daily Price Index PDF for local human review only."""

from __future__ import annotations

import argparse
from contextlib import contextmanager
from datetime import date, datetime, timezone
from hashlib import sha256
from http.client import HTTPException, HTTPSConnection
from io import BytesIO
import json
import os
from pathlib import Path
import re
import stat
import time
from urllib.parse import urljoin, urlsplit
from zipfile import ZIP_STORED, ZipFile

from .pdf_detector import DA_PRICE_MONITORING_PAGE, USER_AGENT, _DA_HOSTS, extract_daily_index_links
from .utils import extract_date_from_url

INDEX_LIMIT = 4 * 1024 * 1024
PDF_LIMIT = 16 * 1024 * 1024
REPORT_PATH = re.compile(r"/wp-content/uploads/\d{4}/\d{2}/[A-Za-z0-9_.-]+\.pdf", re.I)
REPARSE_POINT = 0x400


def _official_url(url, *, listing):
    parsed = urlsplit(url)
    if (parsed.scheme != "https" or parsed.netloc not in _DA_HOSTS
            or parsed.query or parsed.fragment):
        raise ValueError("Only plain official DA HTTPS source URLs are allowed")
    if listing:
        if parsed.path != "/price-monitoring/":
            raise ValueError("Not the official price-monitoring index")
    elif not REPORT_PATH.fullmatch(parsed.path):
        raise ValueError("Not an official uploads PDF path")
    return parsed


def _fetch(url, *, listing, connection_factory=HTTPSConnection):
    """Use only credential-free HTTPS GET; validate even the single optional redirect before following."""
    limit = INDEX_LIMIT if listing else PDF_LIMIT
    accepted = {"text/html"} if listing else {"application/pdf", "application/octet-stream"}
    wanted = _official_url(url, listing=listing).path
    for attempt in range(2):
        parsed = _official_url(url, listing=listing)
        if parsed.path != wanted:
            raise ValueError("DA redirect changed the selected source path")
        connection = connection_factory(parsed.hostname, timeout=12)
        deadline = time.monotonic() + 35
        try:
            connection.request("GET", parsed.path, headers={"User-Agent": USER_AGENT,
                               "Accept": "text/html" if listing else "application/pdf",
                               "Accept-Encoding": "identity"})
            response = connection.getresponse()
            if response.status in {301, 302, 303, 307, 308}:
                location = response.getheader("Location")
                if attempt or not location:
                    raise ValueError("DA source redirect was missing or exceeded one hop")
                url = urljoin(url, location)
                continue
            if response.status != 200:
                raise ValueError(f"DA source returned HTTP {response.status}")
            media = response.getheader("Content-Type", "").split(";", 1)[0].strip().lower()
            encoding = response.getheader("Content-Encoding", "identity").strip().lower()
            if media not in accepted or encoding != "identity":
                raise ValueError("Unexpected source type or content encoding")
            declared = response.getheader("Content-Length")
            if declared is not None and not 0 < int(declared) <= limit:
                raise ValueError("DA source exceeds its byte budget or is empty")
            data = bytearray()
            while len(data) <= limit:
                if time.monotonic() >= deadline:
                    raise TimeoutError("DA source read timed out")
                chunk = response.read1(min(65_536, limit + 1 - len(data)))
                if not chunk:
                    break
                data.extend(chunk)
            if not 0 < len(data) <= limit or (declared is not None and len(data) != int(declared)):
                raise ValueError("DA source is empty, truncated or over its byte budget")
            return bytes(data), url
        finally:
            connection.close()
    raise ValueError("DA source redirect exceeded one hop")


def _read_provenance(pdf, requested):
    from .parser import read_staged_daily_index_provenance

    return read_staged_daily_index_provenance(pdf, requested)


def _require_new_destination(value):
    target = Path(os.path.abspath(value))
    for parent in reversed(target.parents):
        info = parent.lstat()
        if (not stat.S_ISDIR(info.st_mode) or stat.S_ISLNK(info.st_mode)
                or getattr(info, "st_file_attributes", 0) & REPARSE_POINT):
            raise ValueError("Staging requires a trusted local parent directory without links")
    try:
        target.lstat()
    except FileNotFoundError:
        return target
    raise ValueError("Staging destination already exists; nothing was replaced")


def _download_exact(requested, fetch, *, quarantine_only=False):
    """Transport and index selection only. A filename does not attest the PDF's contents."""
    index, listing_url = fetch(DA_PRICE_MONITORING_PAGE, listing=True)
    _official_url(listing_url, listing=True)
    html = index.decode("utf-8")
    if quarantine_only:
        from .quarantine_index import select_quarantine_index_link
        listed_url = select_quarantine_index_link(html, requested)
    else:
        # Keep the strict collector's own source/date and printed report gates unchanged.
        links = extract_daily_index_links(html, requested, requested)
        if len(links) != 1:
            raise ValueError("The exact requested report was not listed; no older date was substituted")
        listed_url = links[0]
    path = _official_url(listed_url, listing=False).path
    if extract_date_from_url(path.rsplit("/", 1)[-1]) != requested:
        raise ValueError("The selected PDF filename does not give the exact requested date")
    pdf, downloaded_url = fetch(listed_url, listing=False)
    if _official_url(downloaded_url, listing=False).path != path:
        raise ValueError("Downloaded PDF is not the selected source path")
    return index, listing_url, listed_url, pdf, downloaded_url


def collect(requested, destination, *, fetch=_fetch, inspect_pdf=_read_provenance):
    target = _require_new_destination(destination)
    index, listing_url, listed_url, pdf, downloaded_url = _download_exact(requested, fetch)
    printed, pages = inspect_pdf(pdf, requested)
    if printed != requested or type(pages) is not int or pages < 1:
        raise ValueError("PDF evidence does not match the exact requested report date")

    manifest = {
        "format": "da-dpi-local-staging-v1", "status": "verified_bytes_for_review_only",
        "requested_report_date": requested.isoformat(), "printed_report_date": printed.isoformat(),
        "printed_report_date_basis": "page_1_date_of_monitoring",
        "retrieved_at_utc": datetime.now(timezone.utc).isoformat(),
        "published_at": None, "publication_precision": "unknown",
        "listing_url": listing_url, "listed_pdf_url": listed_url, "download_url": downloaded_url,
        "page_count": pages,
        "files": {name: {"bytes": len(content), "sha256": sha256(content).hexdigest()}
                  for name, content in (("source-index.html", index), ("source.pdf", pdf))},
        "parsed_prices": False, "approved_for_ingestion": False,
    }
    _require_new_destination(target)
    target.mkdir(mode=0o700)
    for name, content in (("source-index.html", index), ("source.pdf", pdf),
                          ("receipt.json", (json.dumps(manifest, indent=2, sort_keys=True) + "\n").encode())):
        # A valid final receipt plus matching hashes indicate a complete capture.
        with (target / name).open("xb") as output:
            output.write(content)
    return manifest


@contextmanager
def _quarantine_target(destination):
    # Anchor every part to a directory handle; don't follow aliases or replace an existing file.
    # On Windows even a drive letter can denote a network share: refuse before path probes.
    if os.name != "posix" or not hasattr(os, "O_NOFOLLOW") or not hasattr(os, "O_DIRECTORY"):
        raise ValueError("Raw capture requires a private local POSIX directory; offline plans work on all platforms")
    raw = os.fspath(destination)
    if (not isinstance(raw, str) or not raw.startswith("/") or raw.startswith("//")
            or "\\" in raw or ":" in raw or ".." in raw.split("/") or not raw.endswith(".quarantine.zip")):
        raise ValueError("Choose a new absolute .quarantine.zip path in a private local POSIX directory")
    target = Path(raw)
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    parent = os.open("/", flags)
    try:
        for part in (*target.parent.parts[1:], None):
            try:
                os.stat(".git", dir_fd=parent, follow_symlinks=False)
            except FileNotFoundError:
                pass
            else:
                raise ValueError("Keep raw captures outside Git worktrees")
            if part is not None:
                child = os.open(part, flags, dir_fd=parent)
                os.close(parent)
                parent = child
        info = os.fstat(parent)
        if info.st_uid != os.geteuid() or info.st_mode & 0o077:
            raise ValueError("Choose a private local parent directory you own (mode 0700)")
        try:
            os.stat(target.name, dir_fd=parent, follow_symlinks=False)
        except FileNotFoundError:
            pass
        else:
            raise ValueError("Quarantine destination already exists; nothing was replaced")
        yield parent, target.name
    finally:
        os.close(parent)


def quarantine(requested, destination, *, fetch=None):
    """Retain unreviewed original bytes without invoking PDF or price parsing or creating a staging receipt."""
    with _quarantine_target(destination) as (parent, filename):
        index, listing_url, listed_url, pdf, downloaded_url = _download_exact(
            requested, _fetch if fetch is None else fetch, quarantine_only=True)
        retrieved = datetime.now(timezone.utc).isoformat()
        if not pdf.startswith(b"%PDF-"):
            raise ValueError("Downloaded bytes do not have a PDF signature")
        sources = {"source-index.bin": index, "source-pdf.bin": pdf}
        record = {
            "format": "da-dpi-raw-quarantine-v1", "status": "quarantined_unverified",
            "requested_report_date": requested.isoformat(), "date_evidence": "listing_filename_only",
            "printed_report_date": None, "published_at": None, "retrieved_at_utc": retrieved,
            "listing_url": listing_url, "listed_pdf_url": listed_url, "download_url": downloaded_url,
            "files": {name: {"bytes": len(body), "sha256": sha256(body).hexdigest()}
                      for name, body in sources.items()},
            "checked_cells_or_units": False, "parsed_prices": False, "approved_for_ingestion": False,
        }
        # Inert members and a separate schema keep this out of strict receipt/price consumers.
        # Build before claiming the filename. A truncated file is not a complete record.
        with BytesIO() as bundle:
            with ZipFile(bundle, "w", compression=ZIP_STORED) as archive:
                for name, body in sources.items():
                    archive.writestr(name, body)
                archive.writestr("QUARANTINE.json", json.dumps(record, indent=2, sort_keys=True) + "\n")
            flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
            with os.fdopen(os.open(filename, flags, 0o600, dir_fd=parent), "wb") as out:
                out.write(bundle.getbuffer())
        return record


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--report-date", required=True, metavar="YYYY-MM-DD")
    cli.add_argument("--destination", required=True,
                     help="new strict staging directory, or new .quarantine.zip for raw-only capture")
    cli.add_argument("--collect", action="store_true", help="explicitly authorize this one official download and local staging")
    cli.add_argument("--quarantine-only", action="store_true", help="raw evidence only; never validates or admits prices")
    args = cli.parse_args()
    try:
        requested = date.fromisoformat(args.report_date)
        if requested.isoformat() != args.report_date:
            raise ValueError("Provide one ISO report date (YYYY-MM-DD)")
        if args.collect:
            capture = quarantine if args.quarantine_only else collect
            result = capture(requested, args.destination)
        else:
            result = {"status": "plan_only", "requested_report_date": requested.isoformat(),
                      "source_index": DA_PRICE_MONITORING_PAGE, "network_requests": 0, "writes": 0}
            if args.quarantine_only:
                result["mode"] = "raw_quarantine_only"
    except (ValueError, OSError, RuntimeError, HTTPException) as error:
        cli.exit(1, f"DA staging stopped: {error}\n")
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
