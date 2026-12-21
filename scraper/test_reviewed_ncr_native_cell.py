"""Self-contained generated PDFs; never use a downloaded report or private evidence."""
import copy
from datetime import date
from hashlib import sha256
import json
import unittest
from unittest.mock import patch

from scraper.quarantined_ncr_dpi import inspect_quarantined_ncr_dpi
from scraper.reviewed_ncr_native_cell import ObservationHold, inspect_reviewed_ncr_cell


DAY = date(2024, 2, 8)
URL = "https://www.da.gov.ph/wp-content/uploads/2024/02/February-8-2024-DPI-AFC.pdf"
TITLE = ("DAILY PRICE INDEX", "National Capital Region (NCR)", "(Thursday, February 8, 2024)",
         "Prevailing Retail Price of Agri-fishery Commodities in Selected Wet Markets")
COLUMNS = ("COMMODITY", "SPECIFICATION", ("PREVAILING RETAIL", "PRICE PER UNIT", "(P/UNIT)"))
CLAUSE = "Agri-fishery commodities except egg: Peso per Kilogram"
LABELS = ("Fixture harvest", "Sample squash", "Local, fresh")
def digest_bytes(content):
    return sha256(content).hexdigest()


def page(rows, *, title=(), footer=(), columns=COLUMNS):
    height, start, step = 795, 112, 40
    xs, ops = (45, 257, 450, 575), []

    def line(a, b, c, d):
        ops.append(f"{a} {height-b} m {c} {height-d} l S")

    def text(x, y, v):
        safe = v.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        ops.append(f"BT /F1 8 Tf 1 0 0 1 {x} {height-y} Tm ({safe}) Tj ET")

    for i, v in enumerate(title):
        text(xs[0], 23 + 15*i, v)
    for i in range(len(rows)+2):
        line(xs[0], start + i*step, xs[-1], start + i*step)
    for i, row in enumerate((columns, *rows)):
        y = start + i*step
        for x in (xs[0], xs[-1]) if isinstance(row, str) else xs:
            line(x, y, x, y+step)
        if isinstance(row, str):
            text(xs[0]+5, y+15, row)
        else:
            for k, value in enumerate(row):
                for j, v in enumerate(value if isinstance(value, tuple) else (value,)):
                    if v:
                        text(xs[k]+5, y+9+j*10, v)
    foot_top = start + (len(rows)+1)*step + 20
    for i, v in enumerate(footer):
        text(xs[0], foot_top + i*13, v)
    return ("\n".join(ops)+"\n").encode("ascii")


def pdf(*, section=LABELS[0], commodity=LABELS[1], spec=LABELS[2], price="123.45",
        before=None, footer=None, title=TITLE, extra_page=False, change_roles=False):
    rows = [section, before or ("Other fixture", "Sample only", "55.55"),
            (commodity, spec, price), ("Neighbor", "Sample only", "99.99")]
    frames = [page([("Day title control", "", "")], title=title),
              page(rows, columns=("COMMODITY", "SPECIFICATION", "WRONG PRICE") if change_roles else COLUMNS),
              page([("Notes page", "", "")], footer=("(c) Price per Unit", CLAUSE) if footer is None else footer)]
    if extra_page:
        frames.append(page([("Extra", "", "")]))
    kids = " ".join(f"{4+2*i} 0 R" for i in range(len(frames)))
    objs = [b"<< /Type /Catalog /Pages 2 0 R >>",
            f"<< /Type /Pages /Kids [{kids}] /Count {len(frames)} >>".encode(),
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    for i, body in enumerate(frames):
        objs.extend([f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 625 795] /Contents {5+2*i} 0 R /Resources << /Font << /F1 3 0 R >> >> >>".encode(),
                     b"<< /Length "+str(len(body)).encode()+b" >>\nstream\n"+body+b"endstream"])
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for n, obj in enumerate(objs, 1):
        offsets.append(len(out))
        out += f"{n} 0 obj\n".encode()+obj+b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objs)+1}\n0000000000 65535 f \n".encode()
    for off in offsets:
        out += f"{off:010d} 00000 n \n".encode()
    out += f"trailer\n<< /Size {len(objs)+1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return bytes(out)


def bundle(raw):
    digest = digest_bytes(raw)
    source = {"sha256": digest, "url": URL, "printed_date": DAY.isoformat()}
    header = inspect_quarantined_ncr_dpi(raw, DAY, URL, digest)
    row = {"source": source, "page": 2, "table": 1, "row": 4, "section_row": 2,
           "section": LABELS[0], "commodity": LABELS[1], "specification": LABELS[2]}
    return {"schema": "foodcast-ncr-native-row-review/v1", "source": source, "header": header,
            "row": row, "unit": {"source": source, "applies_to": copy.deepcopy(row),
                                 "basis": "reviewed_final_note_applies_to_this_row", "unit": "PHP/kg",
                                 "note_page": 3, "note_text": CLAUSE, "exceptions_reviewed": True}}


def run(raw, record, *, source_pin=None, review_pin=None, day=DAY, url=URL):
    blob = record if isinstance(record, bytes) else json.dumps(record).encode()
    # Tests manufacture and pin trusted synthetic input. Production callers must
    # obtain both pins independently, not calculate trust from arbitrary input.
    return inspect_reviewed_ncr_cell(raw, report_date=day, source_url=url,
                                     expected_source_sha256=source_pin or digest_bytes(raw),
                                     review_bytes=blob, expected_review_sha256=review_pin or digest_bytes(blob))


class NativeReviewTests(unittest.TestCase):
    def test_one_review_only_observation_and_no_pipeline_permission(self):
        raw = pdf(price="1,234.56")
        result = run(raw, bundle(raw))
        self.assertEqual(result["reported_price"], "1234.56")
        self.assertEqual(result["row"]["commodity"], LABELS[1])
        self.assertEqual(result["unit"], "PHP/kg")
        self.assertEqual(result["unit_note_page"], 3)
        self.assertEqual(result["status"], "source_observation_review_only")
        self.assertIsNone(result["published_at"])
        self.assertIsNone(result["eligible_at_forecast_origin"])
        self.assertIs(result["approved_for_ingestion"], False)
        self.assertIs(result["approved_for_training"], False)
        self.assertNotIn("observations", result)

    def test_changed_pins_and_metadata_are_rejected(self):
        raw = pdf()
        record = bundle(raw)
        for override in ({"source_pin": "0"*64}, {"review_pin": "0"*64},
                         {"day": date(2024,2,9)}, {"url": URL+"?different=1"}):
            with self.subTest(override=override), self.assertRaises(ObservationHold):
                run(raw, record, **override)
        for path, value in ((("row","source","printed_date"), "2000-01-01"),
                            (("header","source_sha256"), "0"*64),
                            (("header","approved_for_ingestion"), True),
                            (("unit","applies_to","commodity"), "Other fixture"),
                            (("unit","applies_to","table"), True),
                            (("unit","source","sha256"), "1"*64),
                            (("unit","unit"), "PHP/piece"), (("unit","exceptions_reviewed"), False)):
            item = json.loads(json.dumps(record))
            obj = item
            for k in path[:-1]:
                obj = obj[k]
            obj[path[-1]] = value
            with self.subTest(path=path), self.assertRaises(ObservationHold):
                run(raw, item)

    def test_mandatory_prerequisites_before_native_reads(self):
        raw = pdf()
        record = bundle(raw)
        with patch("scraper.reviewed_ncr_native_cell.inspect_quarantined_ncr_dpi",
                   side_effect=AssertionError("must not parse the PDF")):
            for key in ("header", "row", "unit"):
                bad = {k:v for k,v in record.items() if k != key}
                with self.subTest(key=key), self.assertRaises(ObservationHold):
                    run(raw, bad)
            for bad in (b'{"schema":1,"schema":2}', b'{"value":NaN}', b'bad', b'null'):
                with self.subTest(value=bad), self.assertRaises(ObservationHold):
                    run(raw, bad)
            with self.assertRaises(ObservationHold):
                run(raw, record, source_pin="1"*64)
            with self.assertRaises(ObservationHold):
                run(raw, record, review_pin="2"*64)

    def test_wrong_labels_at_same_coordinates_and_intervening_group(self):
        for opts in ({"section": "Imported harvest"}, {"commodity": "Wrong product"},
                     {"spec": "Imported, frozen"}, {"before": "New section"},
                     {"change_roles": True},
                     {"before": (LABELS[1], LABELS[2], "88.03")}):
            raw = pdf(**opts)
            with self.subTest(opts=opts), self.assertRaises(ObservationHold):
                run(raw, bundle(raw))

    def test_native_note_is_terminal_and_specific_to_the_attestation(self):
        for opts in ({"extra_page": True}, {"footer": ()},
                     {"footer": ("(c) Price per Unit", "Agri-fishery commodities except egg: Peso per Piece")},
                     {"footer": ("(d) Price per Unit", CLAUSE)},
                     {"footer": ("(c) Price per Unit", CLAUSE, CLAUSE)},
                     {"footer": ("(c) Price per Unit", CLAUSE,
                                 "Agri-fishery commodities except egg: Peso per Piece")}):
            raw = pdf(**opts)
            with self.subTest(opts=opts), self.assertRaises(ObservationHold):
                run(raw, bundle(raw))
        raw = pdf()
        for n in (1, 2, 4, 100, False):
            record = bundle(raw)
            record["unit"]["note_page"] = n
            with self.subTest(page=n), self.assertRaises(ObservationHold):
                run(raw, record)

    def test_broader_unit_rule_does_not_override_exception_or_extra_rule(self):
        raw = pdf(commodity="Egg")
        record = bundle(raw)
        record["row"]["commodity"] = "Egg"
        record["unit"]["applies_to"] = copy.deepcopy(record["row"])
        with self.assertRaisesRegex(ObservationHold, "exceptional_unit_family"):
            run(raw, record)
        for additional in ("Sample squash: Peso per Piece", "Eggs: Peso per Kilogram"):
            raw = pdf(footer=("(c) Price per Unit", CLAUSE, additional))
            with self.subTest(additional=additional), self.assertRaises(ObservationHold):
                run(raw, bundle(raw))
        raw = pdf(footer=("(c) Price per Unit", CLAUSE, "Cooking oil: Peso per Liter",
                          "Eggs: Peso per Piece", "Salt and sugar: Peso per Kilogram"))
        self.assertEqual(run(raw, bundle(raw))["unit"], "PHP/kg")

    def test_numeric_cell_is_not_guessed_or_taken_from_neighbor(self):
        for amount in ("", "0.00", "01.00", "1,2.34", "9", "9.0", "4.56/kg", "-1.00",
                       "35.11-40.25", "11.11 12.12", "11.110", "NaN"):
            raw = pdf(price=amount)
            with self.subTest(amount=amount), self.assertRaises(ObservationHold):
                run(raw, bundle(raw))

    def test_different_reviewed_identity_is_not_mapped_to_fixed_product(self):
        raw = pdf(section="Fixture roots", commodity="Sample cassava", spec="Local purple")
        record = bundle(raw)
        record["row"].update(section="Fixture roots", commodity="Sample cassava", specification="Local purple")
        record["unit"]["applies_to"] = copy.deepcopy(record["row"])
        result = run(raw, record)
        self.assertEqual((result["row"]["section"],result["row"]["commodity"],
                          result["row"]["specification"]), ("Fixture roots","Sample cassava","Local purple"))
