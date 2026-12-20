"""Discover DA daily price reports from the official price-monitoring page."""
from __future__ import annotations

import re
from datetime import date, datetime
from html.parser import HTMLParser
from urllib.parse import urljoin, urlparse

try:
    from .utils import extract_date_from_url
except ImportError:  # Script execution from the scraper directory.
    from utils import extract_date_from_url


DA_PRICE_MONITORING_PAGE = "https://www.da.gov.ph/price-monitoring/"
USER_AGENT = "FOODCAST-DA-price-monitor/1.0 (+https://www.da.gov.ph/)"
_HEADING_TAGS = {"h1", "h2", "h3", "h4", "h5", "h6"}
_INDEX_HEADING = re.compile(r"^(?P<year>\d{4})\s+Daily\s+Price\s+Index$", re.IGNORECASE)
_DA_HOSTS = {"www.da.gov.ph", "da.gov.ph"}


class _DailyIndexListing(HTMLParser):
    """Collect official listing links without a network or database import."""

    def __init__(self, years: set[int]):
        super().__init__(convert_charrefs=True)
        self.years = years
        self.seen_years: set[int] = set()
        self.links: list[tuple[int, str]] = []
        self._heading: str | None = None
        self._parts: list[str] = []
        self._year: int | None = None

    def handle_starttag(self, tag, attrs):
        if tag in _HEADING_TAGS:
            self._year = None
            self._heading = tag
            self._parts = []
        elif tag == "a" and self._year is not None:
            href = dict(attrs).get("href")
            if href:
                self.links.append((self._year, href))

    def handle_data(self, data):
        if self._heading is not None:
            self._parts.append(data)

    def handle_endtag(self, tag):
        if tag != self._heading:
            return
        text = " ".join(" ".join(self._parts).split())
        match = _INDEX_HEADING.fullmatch(text)
        if match:
            year = int(match["year"])
            if year in self.years and year not in self.seen_years:
                self.seen_years.add(year)
                self._year = year
        self._heading = None
        self._parts = []


def extract_daily_index_links(
    html: str, start_date: date, end_date: date
) -> list[str]:
    """Return only official Daily Price Index links for the inclusive date range."""
    if end_date < start_date:
        raise ValueError("end date must be on or after start date")

    years = set(range(start_date.year, end_date.year + 1))
    listing = _DailyIndexListing(years)
    listing.feed(html)
    listing.close()
    missing = sorted(years - listing.seen_years)
    if missing:
        headings = ", ".join(repr(f"{year} Daily Price Index") for year in missing)
        raise RuntimeError(f"DA page is missing the {headings} section(s)")

    links_by_date = {}
    for section_year, href in listing.links:
        try:
            url = urljoin(DA_PRICE_MONITORING_PAGE, href)
            parsed_url = urlparse(url)
            if (parsed_url.scheme != "https" or parsed_url.hostname not in _DA_HOSTS
                    or parsed_url.username is not None or parsed_url.port not in (None, 443)
                    or not parsed_url.path.lower().startswith("/wp-content/uploads/")
                    or not parsed_url.path.lower().endswith(".pdf")):
                continue
            report_date = extract_date_from_url(url)
        except ValueError:
            continue
        if (report_date is None or report_date.year != section_year
                or not start_date <= report_date <= end_date):
            continue
        # Keep first listed when revised links coexist; never infer issue-time
        # availability from order or from the filename.
        links_by_date.setdefault(report_date, url)

    return [links_by_date[day] for day in sorted(links_by_date)]


def fetch_official(url):
    """Bounded HTTPS fetch; only the two official DA host spellings allowed."""
    import requests

    parsed = urlparse(url)
    if parsed.scheme != 'https' or parsed.hostname not in {'www.da.gov.ph', 'da.gov.ph'}:
        raise ValueError(f'Not an official DA HTTPS URL: {url}')
    alternate = parsed._replace(netloc='da.gov.ph' if parsed.hostname == 'www.da.gov.ph' else 'www.da.gov.ph').geturl()
    errors = []
    for candidate in (url, alternate):
        try:
            response = requests.get(candidate, headers={'User-Agent': USER_AGENT}, timeout=(20, 45))
            response.raise_for_status()
            final = urlparse(getattr(response, 'url', candidate))
            if final.scheme != 'https' or final.hostname not in {'www.da.gov.ph', 'da.gov.ph'}:
                raise RuntimeError('DA source redirected outside official HTTPS hosts')
            return response
        except requests.RequestException as exc:
            errors.append(f'{candidate}: {exc}')
    raise RuntimeError('Official DA sources unavailable: ' + '; '.join(errors))


def get_pdf_links(start_date: date, end_date: date) -> list[str]:
    """Fetch official DA listing and return available daily price index PDFs.

    Missing dates remain missing. The caller must not fill them with copied
    prices; each returned link's filename carries its own report date.
    """
    if isinstance(start_date, datetime):
        start_date = start_date.date()
    if isinstance(end_date, datetime):
        end_date = end_date.date()
    response = fetch_official(DA_PRICE_MONITORING_PAGE)
    links = extract_daily_index_links(response.text, start_date, end_date)
    print(
        f"Found {len(links)} DA Daily Price Index PDF(s) listed for "
        f"{start_date.isoformat()} through {end_date.isoformat()}."
    )
    return links
