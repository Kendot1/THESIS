"""Select one untrusted DA daily-index source for raw quarantine, never a price or receipt."""
from datetime import date
from html.parser import HTMLParser
import re
from urllib.parse import urljoin, urlsplit

from .pdf_detector import DA_PRICE_MONITORING_PAGE, _DA_HOSTS

_MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August",
           "September", "October", "November", "December")
_MONTH_NO = {name.casefold(): i for i, name in enumerate(_MONTHS, 1)}
_DAY_TEXT = re.compile(r"(" + "|".join(_MONTHS) + r")\s+([0-9]{1,2}),?\s+([0-9]{4})", re.I | re.ASCII)
_HEADINGS = {"h1", "h2", "h3", "h4", "h5", "h6"}
_VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta",
         "param", "source", "track", "wbr"}
_NEVER_LABEL = {"template", "script", "style", "noscript", "head", "title", "desc", "metadata"}
# These HTML controls expose text, not a report link in the directory.
# Do not change legacy raw quarantine behavior.
_NONLINK_REVIEW_CONTAINERS = {"datalist", "select", "optgroup", "option", "textarea"}
_HIDDEN_STYLE = re.compile(r"(?:^|;)\s*(?:display\s*:\s*none|visibility\s*:\s*(?:hidden|collapse))"
                           r"\s*(?:!important\s*)?(?:;|$)", re.I)


def _hidden_here(tag, attrs):
    amap = {k.casefold(): (v or "").strip().casefold() for k, v in attrs}
    return (tag in _NEVER_LABEL or "hidden" in amap or "inert" in amap
            or amap.get("aria-hidden") == "true" or bool(_HIDDEN_STYLE.search(amap.get("style", ""))))


def _mentions_requested_day(requested):
    # A broad detector only for competing evidence; never use it to select/construct a report.
    month = _MONTHS[requested.month - 1]
    name = rf"(?:{month}|{month[:3]}\.?)"
    d, m, y = rf"0?{requested.day}", rf"0?{requested.month}", str(requested.year)
    sep = r"[\s,._/-]+"
    day = rf"{d}(?:st|nd|rd|th)?"
    variants = (rf"{name}{sep}{day}{sep}{y}", rf"{day}{sep}{name}{sep}{y}",
                rf"{y}{sep}{m}{sep}{d}", rf"{m}{sep}{d}{sep}{y}", rf"{d}{sep}{m}{sep}{y}")
    return re.compile(r"(?<![a-z0-9])(?:" + "|".join(variants) + r")(?![a-z0-9])", re.I | re.ASCII)


class _ExactIndexSection(HTMLParser):
    """Bind each raw href to its own anchor text and a single requested-year heading."""
    def __init__(self, year, *, review_listing_url=None):
        super().__init__(convert_charrefs=True)
        self.wanted = f"{year} daily price index"
        self.review_listing_url = review_listing_url
        self.outline = {}  # at most six visible heading ranks; only needed for listing-bound review
        self.heading = self.anchor = None
        self.section = False
        self.section_rank = None
        self.section_count = 0
        self.links = []
        self.stack = []  # retain ancestor visibility, including a template around the entire heading/link

    def handle_starttag(self, tag, attrs):
        if self.review_listing_url is not None and tag == "base" and any(k == "href" for k, _ in attrs):
            # A saved page with an alternate document base would resolve relative
            # URLs differently; never guess a browser's base in header review.
            raise ValueError("Explicit HTML base URL is outside listing-bound review")
        hidden = (bool(self.stack and self.stack[-1][1]) or _hidden_here(tag, attrs)
                  or (self.review_listing_url is not None and tag in _NONLINK_REVIEW_CONTAINERS))
        if tag not in _VOID:
            self.stack.append((tag, hidden))
        if tag in _HEADINGS:
            if self.anchor is not None or self.heading is not None:
                raise ValueError("Malformed DA source index heading or anchor")
            self.heading = [tag, [], hidden, self.section, self.section_rank]
            self.section = False  # an anchor inside a heading is not a report row
        elif tag == "a" and self.section:
            if self.anchor is not None:
                raise ValueError("Overlapping links in the DA Daily Price Index section")
            hrefs = [v for k, v in attrs if k == "href"]
            if len(hrefs) > 1:
                raise ValueError("Conflicting hrefs in the DA Daily Price Index section")
            self.anchor = [str(hrefs[0] or "") if hrefs else "", [], hidden]

    def handle_data(self, text):
        hidden = bool(self.stack and self.stack[-1][1])
        for node in (self.heading, self.anchor):
            if node is not None:
                node[1].append(text)
                # Do not disqualify an empty decorative aria-hidden icon beside visible text.
                if hidden and text.strip():
                    node[2] = True

    def handle_endtag(self, tag):
        if tag == "a" and self.anchor is not None:
            href, chunks, tainted = self.anchor
            self.links.append((href, " ".join("".join(chunks).split()), tainted))
            self.anchor = None
        if self.heading is not None and self.heading[0] == tag:
            _, chunks, tainted, previous_section, previous_rank = self.heading
            heading_text = " ".join("".join(chunks).casefold().split())
            wanted = heading_text == self.wanted
            rank = int(tag[1])
            known_report = re.fullmatch(r"(?:[0-9]{4} )?(?:daily price index|daily retail price range|"
                                        r"daily cigarette price monitoring|noche buena price guide|weekly average prices)",
                                        heading_text) is not None
            if self.review_listing_url is not None and not tainted:
                # The stricter header review binds the year to the nearest
                # visible ancestor heading, not to a similarly named category.
                self.outline = {r: title for r, title in self.outline.items() if r < rank}
                if wanted and (not self.outline or self.outline[max(self.outline)] != "daily price index"):
                    raise ValueError("The requested year is not under the official Daily Price Index heading")
                self.outline[rank] = heading_text
            if wanted and tainted:
                raise ValueError("The requested DA index heading is hidden or contains hidden evidence")
            if tainted:
                # Hidden help/template markup cannot terminate a visible source section.
                self.section, self.section_rank = previous_section, previous_rank
            elif wanted:
                self.section, self.section_rank = True, rank
                self.section_count += 1
            elif previous_section and rank > previous_rank and not known_report:
                # A visible subsection (e.g. Revised reports) still belongs to the current index.
                self.section, self.section_rank = True, previous_rank
            else:
                self.section, self.section_rank = False, None
            self.heading = None
        if tag not in _VOID:
            for i in range(len(self.stack)-1, -1, -1):
                if self.stack[i][0] == tag:
                    del self.stack[i:]
                    break


def _visible_day(label):
    match = _DAY_TEXT.fullmatch(label)
    if match:
        try:
            return date(int(match[3]), _MONTH_NO[match[1].casefold()], int(match[2]))
        except ValueError:
            pass
    return None


def select_quarantine_index_link(listing_html, requested, *, review_listing_url=None):
    """No HTTP/PDF parsing. Refuse conflicting revisions and cross-series/date substitutions."""
    if type(requested) is not date:
        raise ValueError("Provide exactly one DA report date")
    if review_listing_url is not None and review_listing_url not in (
            "https://www.da.gov.ph/price-monitoring/", "https://da.gov.ph/price-monitoring/"):
        raise ValueError("Listing-bound review requires its exact captured official listing URL")
    parser = _ExactIndexSection(requested.year, review_listing_url=review_listing_url)
    parser.feed(listing_html)
    parser.close()
    if parser.section_count != 1 or parser.heading is not None or parser.anchor is not None:
        raise ValueError("Missing, repeated, or unclosed DA Daily Price Index section/link")
    month = _MONTHS[requested.month - 1]
    folder = f"/wp-content/uploads/{requested:%Y/%m}/"
    mentioned = _mentions_requested_day(requested)
    observed, legacy = set(), set()
    for day in {f"{requested.day}", f"{requested.day:02}"}:
        stamp = f"{month}-{day}-{requested.year}"
        observed.update((folder + stamp + "-DPI-AFC.pdf", folder + "Daily-Price-Index-" + stamp + ".pdf"))
        # Older raw quarantine also accepted Month-Day-Year-DPI.pdf and filename-only labels.
        # This is never a fallback: two distinct URLs or a conflicting label abort selection.
        legacy.add(folder + stamp + "-DPI.pdf")
    selected = set()
    for href, label, tainted in parser.links:
        shown = _visible_day(label)
        try:
            link = urljoin(review_listing_url or DA_PRICE_MONITORING_PAGE, href)
            parts = urlsplit(link)
        except ValueError:
            if mentioned.search(label) or mentioned.search(href):
                raise ValueError("Invalid URL on the requested DA listing row") from None
            continue
        filename = parts.path.rsplit("/", 1)[-1].casefold()
        if not (mentioned.search(label) or mentioned.search(filename)):
            continue
        if review_listing_url is not None and href not in (link, parts.path):
            raise ValueError("A reviewed report link must be canonical absolute or root-relative")
        if tainted:
            raise ValueError("The requested DA row is hidden or its date evidence is not visible")
        if (parts.scheme != "https" or parts.netloc not in _DA_HOSTS or parts.query or parts.fragment
                or parts.path not in observed | legacy):
            raise ValueError("The requested DA row is not an exact official Daily Price Index file")
        if shown != requested:
            # For the two witnessed layouts, require the visible date as well as the path.
            # The legacy raw format may have a non-date label, but never contradictory digits.
            if parts.path not in legacy or shown is not None or re.search(r"[0-9]", label) or not label:
                raise ValueError("The requested DA filename and listing date do not agree")
        selected.add(link)
    if len(selected) != 1:
        raise ValueError("No single unambiguous Daily Price Index URL for the exact requested date")
    return next(iter(selected))
