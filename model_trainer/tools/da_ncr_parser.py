"""Diagnostic DA NCR table transcription; neither source nor identity authenticated.

Explicit printed origins are required. The category, product, and variant mapping
follows the historical audit crosswalk and is not independent authentication.
Do not use this helper as an issuance/provenance gate.
"""
from datetime import date, datetime
from decimal import Decimal
from io import BytesIO
import hashlib
import re

import pdfplumber

# Origin is printed in each label; the audit crosswalk supplies the other fields.
CROSSWALK = {
    'Local Round Scad (Galunggong)': ('Fish', 'Round Scad', 'Standard', 'kg', 'Local'),
    'Imported Round Scad (Galunggong)': ('Fish', 'Round Scad', 'Standard', 'kg', 'Imported'),
}
HEADER = 'COMMODITIES LOW HIGH PREVAILING AVERAGE'
DATE = re.compile(r'\b(?:[A-Za-z]+ \d{1,2}, 20\d\d|\d{1,2} [A-Za-z]+ 20\d\d)\b')
NUMBER = re.compile(r'(?:\d+|\d{1,3}(?:,\d{3})+)\.\d{2}\**')


def parse_average(pdf, sha256, day, identity, *, page, table, row, side):
    """Resolve exact locator and crosswalk; return transcription, never authentication."""
    if not isinstance(sha256, str) or not re.fullmatch(r'[0-9a-f]{64}', sha256) or hashlib.sha256(pdf).hexdigest() != sha256:
        raise ValueError('PDF hash mismatch')
    if type(day) is not date or any(type(x) is not int or x < 1 for x in (page, table, row)) or side not in ('left', 'right'):
        raise ValueError('invalid locator or date')
    if not isinstance(identity, (tuple, list)) or tuple(identity) not in CROSSWALK.values():
        raise ValueError('unsupported identity')
    matches = []
    dates = set()
    with pdfplumber.open(BytesIO(pdf)) as doc:
        for pg in doc.pages:
            text = pg.extract_text() or ''
            if 'at NCR Markets' not in text[:500] or 'per Market' in text[:500]:
                continue
            stamps = DATE.findall(text[:500])
            if len(stamps) != 1:
                raise ValueError('ambiguous report date')
            try:
                dates.add(datetime.strptime(stamps[0], '%B %d, %Y' if ',' in stamps[0] else '%d %B %Y').date())
            except ValueError as exc:
                raise ValueError('invalid report date') from exc
            for tn, grid in enumerate(pg.find_tables(), 1):
                rows = grid.extract()
                if not rows or len(rows[0]) not in (19, 20):
                    continue
                clean = lambda x: ' '.join((x or '').split())
                if not all(any(clean(r[k]).upper() == HEADER for r in rows) for k in (1, 10)):
                    continue
                for rn, cells in enumerate(rows, 1):
                    for offset, which in ((0, 'left'), (9, 'right')):
                        label = clean(cells[offset])
                        if label not in CROSSWALK or CROSSWALK[label] != tuple(identity):
                            continue
                        low, dash, high, prev, avg = (clean(cells[offset+i]) for i in (2, 3, 4, 6, 8))
                        if any(clean(cells[offset+i]) for i in (5, 7)) or dash not in ('', '-', '–', '—') or not all(NUMBER.fullmatch(v) for v in (low, prev, avg)) or (high and not NUMBER.fullmatch(high)):
                            raise ValueError('ambiguous price cells')
                        if not high and dash:
                            raise ValueError('ambiguous price range')
                        boxes = grid.rows[rn-1].cells
                        label_box, avg_box = boxes[offset], boxes[offset+8]
                        if not label_box or not avg_box:
                            raise ValueError('missing geometry')
                        # Fish and its unit are printed in a merged cell spanning rows.
                        # Restrict the heading search to this side's current section.
                        start = max((i for i in range(rn) if clean(rows[i][offset+1]).upper() == HEADER), default=-1)
                        end = next((i for i in range(rn, len(rows)) if clean(rows[i][offset+1]).upper() == HEADER), len(rows))
                        if start < 0 or end >= len(rows):
                            raise ValueError('fish section boundary missing')
                        top = grid.rows[start].cells[offset+1]
                        bottom = grid.rows[end].cells[offset+1]
                        if not top or not bottom:
                            raise ValueError('fish section geometry missing')
                        region = pg.crop((grid.bbox[0] if not offset else label_box[0], top[3], label_box[2], bottom[1])).extract_text() or ''
                        if not re.search(r'(?m)^Fish\s*$', region) or not re.search(r'(?m)^\(per kg\)\s*$', region):
                            raise ValueError('unit or category not established')
                        matches.append((pg.page_number, tn, rn, which, label, avg, label_box, avg_box))
    if dates != {day}:
        raise ValueError('report date mismatch')
    if len(matches) != 1:
        raise ValueError('missing or ambiguous identity')
    p, t, r, s, label, avg, label_box, avg_box = matches[0]
    if (p, t, r, s) != (page, table, row, side):
        raise ValueError('locator mismatch')
    return {'average': Decimal(avg.rstrip('*').replace(',', '')), 'label': label,
            'identity': tuple(identity), 'page': p, 'table': t, 'row': r, 'side': s,
            'label_bbox': tuple(label_box), 'average_bbox': tuple(avg_box), 'pdf_sha256': sha256,
            'source_authenticated': False, 'identity_authenticated': False}
