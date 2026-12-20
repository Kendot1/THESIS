"""Stage one exact ABS-CBN article for local review; the default is an offline plan."""
from __future__ import annotations

import argparse
from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
from html.parser import HTMLParser
from http.client import HTTPException, HTTPSConnection
from io import BytesIO
import json
import os
from pathlib import Path
import re
import stat
import time
from zipfile import ZIP_STORED, ZipFile

from .publication_time import publication_metadata

HOST = "www.abs-cbn.com"
ARTICLE = re.compile(r"https://www\.abs-cbn\.com(/news/[a-z][a-z0-9-]*/"
                     r"([0-9]{4})/([0-9]{1,2})/([0-9]{1,2})/[a-z0-9]+(?:-[a-z0-9]+)*)")
MAX_BYTES = 4 * 1024 * 1024
SOCKET_SECONDS, BODY_SECONDS = 8, 30


def article_path(url):
    match = ARTICLE.fullmatch(url) if isinstance(url, str) and len(url) <= 2048 else None
    if not match:
        raise ValueError("Provide the exact https://www.abs-cbn.com/news/ article permalink; no query or fragment")
    # A date-shaped path identifies a permalink. It is never evidence of publication time.
    date(*(int(value) for value in match.groups()[1:]))
    return match[1]


def _get(url):
    path = article_path(url)
    connection = HTTPSConnection(HOST, timeout=SOCKET_SECONDS)
    try:
        connection.request("GET", path, headers={"Accept": "text/html", "Accept-Encoding": "identity",
                                "User-Agent": "FOODCAST/1.0 (single article evidence review)"})
        response = connection.getresponse()
        if response.status != 200:
            raise ValueError(f"Publisher returned HTTP {response.status}; redirects and retries are disabled")
        media = response.getheader("Content-Type", "").split(";", 1)[0].strip().lower()
        encoding = response.getheader("Content-Encoding", "identity").strip().lower()
        size = response.getheader("Content-Length")
        transfer = response.getheader("Transfer-Encoding", "").strip().lower()
        if media != "text/html" or encoding != "identity" or transfer not in ("", "chunked") or (transfer and size is not None):
            raise ValueError("Expected one uncompressed HTML response with unambiguous framing")
        if size is not None and (not re.fullmatch(r"[0-9]{1,12}", size) or not 0 < int(size) <= MAX_BYTES):
            raise ValueError("Invalid Content-Length or article exceeds the capture limit")
        deadline = time.monotonic() + BODY_SECONDS
        body = bytearray()
        while True:
            if time.monotonic() >= deadline:
                raise TimeoutError("Article body read timed out")
            chunk = response.read1(min(65536, MAX_BYTES + 1 - len(body)))
            if not chunk:
                break
            body.extend(chunk)
            if len(body) > MAX_BYTES:
                raise ValueError("Article exceeds the capture limit")
        if not body or (size is not None and len(body) != int(size)):
            raise ValueError("Empty or truncated article")
        # Record completed retrieval, before parsing and before any human review.
        return bytes(body), datetime.now(timezone.utc).isoformat()
    finally:
        connection.close()


_META_VOID = {"base", "link", "meta"}
_META_CONTAINER = {"title", "script", "style", "noscript", "template", "noframes"}
_MANILA = timezone(timedelta(hours=8))
# Python normalizes signed zero to UTC. Retain the input contract's distinction
# between a known UTC offset ("Z"/"+00:00") and an unknown source-local offset.
_UNKNOWN_OFFSET = re.compile(r"-00(?::?00)?(?::?00(?:[.,]0+)?)?(?:\s*\([^()\r\n]*\))?$")


class _Head(HTMLParser):
    """Accept an explicit, ordered html/head/body, not repaired or inferred markup."""
    def __init__(self):
        super().__init__()
        self.phase = "start"
        self.stack = []
        self.canonicals = []
        self.stamps = []
        self.ld = None

    def _invalid(self):
        raise ValueError("Malformed or unsupported publisher metadata head")

    def handle_starttag(self, tag, attrs):
        phase = self.phase
        if tag in {"html", "head", "body"}:
            expected, following = {"html": ("start", "before_head"), "head": ("before_head", "head"),
                                   "body": ("after_head", "body")}[tag]
            if phase != expected or self.stack:
                self._invalid()
            self.phase = following
            return
        if phase == "body":
            return
        if phase != "head" or tag not in _META_VOID | _META_CONTAINER:
            self._invalid()
        # A strict metadata grammar: no ambiguous nested markup inside raw text,
        # nor body/foreign elements that could implicitly terminate the real head.
        if self.stack and self.stack[-1] not in {"template", "noscript"}:
            self._invalid()
        fields = dict(attrs)
        if len(fields) != len(attrs):
            self._invalid()
        if not self.stack:
            if tag == "link" and "canonical" in (fields.get("rel") or "").lower().split():
                self.canonicals.append(fields.get("href"))
            if tag == "meta" and (fields.get("property") or "").lower() == "article:published_time":
                self.stamps.append(("article_published_meta", fields.get("content")))
            if tag == "script" and (fields.get("type") or "").strip().lower() == "application/ld+json":
                self.ld = []
        if tag in _META_CONTAINER:
            self.stack.append(tag)

    def handle_startendtag(self, tag, attrs):
        # On HTML non-void elements "/>" does not close the element.
        if tag in {"html", "head", "body"} or (self.phase == "head" and tag not in _META_VOID):
            self._invalid()
        self.handle_starttag(tag, attrs)

    def handle_data(self, data):
        if self.ld is not None:
            self.ld.append(data)
        elif self.phase != "body" and not self.stack and data.strip():
            self._invalid()

    def handle_endtag(self, tag):
        phase = self.phase
        if tag in {"html", "head", "body"}:
            expected, following = {"head": ("head", "after_head"), "body": ("body", "after_body"),
                                   "html": ("after_body", "done")}[tag]
            if self.stack or phase != expected:
                self._invalid()
            self.phase = following
            return
        if phase == "body":
            return
        if phase != "head" or not self.stack or self.stack.pop() != tag:
            self._invalid()
        if tag == "script" and self.ld is not None:
            # Inspect only direct-head JSON-LD. Keep duplicate fields rather than
            # silently accepting the first/last. None flags malformed JSON for review.
            batch = []
            def fields(pairs):
                batch.extend(("json_ld_date_published", v) for k, v in pairs if k == "datePublished")
                return None
            try:
                json.loads("".join(self.ld), object_pairs_hook=fields)
            except (ValueError, RecursionError):
                batch = [("json_ld_date_published", None)]
            self.stamps.extend(batch)
            self.ld = None

    def close(self):
        super().close()
        if self.phase != "done" or self.stack:
            self._invalid()


def _publisher_hints(stamps):
    unknown = publication_metadata(None, None, None)
    candidates = []
    for source, raw in stamps:
        if isinstance(raw, str) and _UNKNOWN_OFFSET.search(raw.strip()):
            return unknown  # Raw publisher metadata remains in the retained bytes.
        # Reuse the unchanged ingestion timestamp parser on one field at a time.
        row = publication_metadata({"published_at": raw}, None, None)
        if row["publication_precision"] == "unknown":
            return unknown
        candidates.append({**row, "publication_source": source})
    if not candidates:
        return unknown
    exact = [r for r in candidates if r["published_at"] is not None]
    instants = {datetime.fromisoformat(r["published_at"]) for r in exact}
    days = {r["published_date"] for r in candidates if r["published_at"] is None}
    precise_days = {stamp.astimezone(_MANILA).date().isoformat() for stamp in instants}
    if len(instants) > 1 or len(days | precise_days) > 1:
        return {**unknown, "publication_conflict": True}
    return (exact or candidates)[0]


def _new_output(path):
    # Windows drive letters can point to a share; checking location with lstat,
    # resolve or GetDriveType would already touch it. Refuse before ANY probing.
    if os.name != "posix":
        raise ValueError("Explicit news collection is supported only on POSIX; the offline plan is available")
    raw = os.fspath(path)
    if not isinstance(raw, str) or "\\" in raw or ":" in raw or raw.startswith("//"):
        raise ValueError("Use a private local POSIX path, not Windows or network-path syntax")
    target = Path(raw).absolute()
    if target.suffix.lower() != ".zip" or ".." in target.parts:
        raise ValueError("Choose a new .zip in a trusted, existing staging directory")
    for parent in reversed(target.parents):
        info = parent.lstat()
        if os.path.lexists(parent / ".git"):
            raise ValueError("Stage publisher bytes outside Git worktrees; do not publish the capture")
        if not stat.S_ISDIR(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
            raise ValueError("Linked staging directories are not supported")
    if os.path.lexists(target):
        raise ValueError("Destination already exists; nothing was replaced")
    return target


def capture(url, output):
    article_path(url)
    target = _new_output(output)
    body, captured_at = _get(url)
    html = body.decode("utf-8-sig")
    head = _Head()
    head.feed(html)
    head.close()
    if head.canonicals != [url]:
        raise ValueError("The publisher HTML does not declare this one exact canonical article URL")
    # No URL-date fallback; these machine-extracted hints are NOT an independent review.
    hints = _publisher_hints(head.stamps)
    receipt = {"schema": "foodcast_abs_cbn_capture_v1", "status": "staged_for_review_only",
               "canonical_url": url, "captured_at": captured_at, "source_content_sha256": sha256(body).hexdigest(),
               "source_bytes": len(body), "publication_hints_unreviewed": hints,
               "availability_verified": False, "mapped_series": [], "reviewed_at": None}
    # Inert filename: don't open active publisher HTML in a browser. Build ZIP before touching disk.
    bundle = BytesIO()
    with ZipFile(bundle, "w", compression=ZIP_STORED) as archive:
        archive.writestr("publisher-body.bin", body)
        archive.writestr("receipt.json", json.dumps(receipt, sort_keys=True, indent=2) + "\n")
    _new_output(target)
    with os.fdopen(os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600), "wb") as stream:
        stream.write(bundle.getbuffer())
    return receipt


def main(argv=None):
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--url", required=True, help="One public, exact ABS-CBN news article")
    cli.add_argument("--output", required=True, help="New private local POSIX .zip outside Git (Windows: plan only)")
    cli.add_argument("--collect", action="store_true", help="Explicitly allow one GET and one new local capture")
    args = cli.parse_args(argv)
    try:
        article_path(args.url)
        result = capture(args.url, args.output) if args.collect else {
            "status": "plan_only", "url": args.url, "network_requests": 0, "writes": 0}
    except (ValueError, OSError, HTTPException) as error:
        cli.exit(1, f"News staging stopped: {error}\n")
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
