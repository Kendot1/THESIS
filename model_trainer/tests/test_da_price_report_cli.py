"""Synthetic held-only DA price lane tests; no captured PDFs, URLs contacted or model rows."""
from contextlib import redirect_stdout
from decimal import Decimal
import importlib.util
import io
import json
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

import test_capture_audit_cli as fixture

_spec = importlib.util.spec_from_file_location("held_da_price", Path(__file__).resolve().parents[1] / "tools" / "review_da_price_report.py")
tool = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(tool)

LOCAL = ["Fish", "Round Scad", "Standard", "kg", "Local", "1", "1", "2", "left"]
IMPORTED = ["Fish", "Round Scad", "Standard", "kg", "Imported", "1", "1", "3", "left"]
UNSUPPORTED = ["Vegetables", "Lettuce", "Romaine", "kg", "Local", "1", "1", "2", "right"]
HEADER = "COMMODITIES LOW HIGH PREVAILING AVERAGE"


def grid_row(label="", average="163.25", prev="160.00"):
    fields = [None] * 19
    if not label:
        fields[1] = fields[10] = HEADER
    else:
        fields[0], fields[2], fields[3], fields[4], fields[6], fields[8] = label, "150.00", "-", "180.00", prev, average
    return fields


class Document:
    def __init__(self, rows, date_text="January 14, 2026", ambiguous=False):
        self.rows = rows
        self.page_number = 1
        self.pages = [self]
        self.date_text = date_text
        self.bbox = (0, 0, 500, 600)
        self._grid = types.SimpleNamespace(
            extract=lambda: self.rows, bbox=self.bbox,
            rows=[types.SimpleNamespace(cells=[(x * 20, i * 15, x * 20 + 20, (i + 1) * 15)
                                                 for x in range(19)]) for i in range(len(rows))])
        self._ambiguous = ambiguous

    def extract_text(self):
        return "DA NCR report at NCR Markets " + self.date_text

    def find_tables(self):
        return [self._grid, self._grid] if self._ambiguous else [self._grid]

    def crop(self, box):
        return types.SimpleNamespace(extract_text=lambda: "Fish\n(per kg)\n")

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return None


class HeldPriceTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.fx = fixture.Fixture(self.root)
        self.doc = Document([grid_row(), grid_row("Local Round Scad (Galunggong)"),
                             grid_row("Imported Round Scad (Galunggong)", average="178.50", prev="175.00"), grid_row()])
        self.fake = types.ModuleType("pdfplumber")
        self.fake.open = lambda *_: self.doc
        p = patch.dict(sys.modules, {"pdfplumber": self.fake})
        p.start()
        self.addCleanup(p.stop)

    def pin(self):
        return fixture.hexdigest((self.root / "manifest.json").read_bytes())

    def call(self, cells=None, pin=None, cutoff=fixture.AS_OF, report_date="2026-01-14", report_id="report-001", statistic="average"):
        return tool.review(self.root, self.pin() if pin is None else pin, cutoff, report_id, report_date,
                           [LOCAL, IMPORTED] if cells is None else cells, statistic=statistic)

    def assert_held(self, result, count):
        self.assertEqual((result["held_count"], result["reviewed_count"], result["model_ready_count"]), (count, 0, 0))
        self.assertIs(result["issue_eligible"], False)
        for row in result["candidates"]:
            self.assertEqual((row["status"], row["review_status"]), ("held", "not_reviewed"))
            for key in ("source_authenticated", "identity_authenticated", "time_authenticated", "model_eligible", "issue_eligible"):
                self.assertIs(row[key], False, key)
            self.assertIsNone(row["feature_ready_at"])

    def reject(self, reason, **kwargs):
        with self.assertRaisesRegex(tool._base.Rejected, "^"+reason+"$"):
            self.call(**kwargs)

    def test_exact_actual_parser_via_synthetic_geometry_always_uses_average(self):
        before = {p: p.read_bytes() for p in self.root.rglob("*") if p.is_file()}
        result = self.call()
        self.assert_held(result, 2)
        self.assertEqual([r["candidate_average_transcription"] for r in result["candidates"]], ["163.25", "178.50"])
        self.assertNotIn("160.00", json.dumps(result))
        self.assertNotIn("175.00", json.dumps(result))
        self.assertEqual(result["report"]["capture_manifest_sha256"], self.pin())
        self.assertEqual(result["report"]["parser_lf_sha256"], tool.PARSER_SHA256)
        r = result["candidates"][0]
        self.assertLess(r["label_bbox"][2], r["average_bbox"][0])
        self.assertEqual(r["requested_cell"], {"page":1,"table":1,"table_row":2,"side":"left"})
        self.assertEqual(before, {p: p.read_bytes() for p in self.root.rglob("*") if p.is_file()})

    def test_unsupported_identity_is_held_without_a_value(self):
        result = self.call(cells=[LOCAL, UNSUPPORTED])
        self.assert_held(result, 2)
        row = result["candidates"][1]
        self.assertEqual(row["reason"], "unsupported_identity")
        self.assertNotIn("candidate_average_transcription", row)
        self.assertNotIn("label_bbox", row)

    def test_wrong_side_and_row_do_not_return_another_cell(self):
        for idx, replacement in [(8, "right"), (7, "3")]:
            with self.subTest(idx=idx):
                req=LOCAL.copy(); req[idx]=replacement
                result=self.call(cells=[req])
                self.assert_held(result, 1)
                r=result["candidates"][0]
                self.assertEqual(r["reason"], "locator_mismatch")
                self.assertNotIn("candidate_average_transcription", r)

    def test_ambiguous_identity_is_explicitly_held(self):
        self.doc._ambiguous = True
        result=self.call(cells=[LOCAL])
        self.assert_held(result, 1)
        self.assertEqual(result["candidates"][0]["reason"], "missing_or_ambiguous_identity")
        self.assertNotIn("candidate_average_transcription", result["candidates"][0])

    def test_wrong_statistic_is_rejected_before_a_read(self):
        with patch.object(tool._base, "audit", side_effect=AssertionError):
            self.reject("unsupported_statistic", statistic="prevailing")

    def test_tampered_manifest_and_pdf_fail_closed(self):
        self.reject("manifest_digest_mismatch", pin="0"*64)
        next((self.root/"da").glob("*.pdf")).write_bytes(b"changed")
        self.reject("file_digest_or_reference_mismatch")

    def test_wrong_and_ambiguous_physical_report_date_fail_closed(self):
        self.reject("report_listing_date_mismatch", report_date="2026-01-13")
        for date_text in ["January 13, 2026", "January 14, 2026 January 15, 2026"]:
            self.doc.date_text = date_text
            self.reject("narrow_parser_rejected_report")

    def test_late_and_wrong_report_id_rejected(self):
        self.reject("capture_not_available_at_cutoff", cutoff=fixture.T+"54+08:00")
        self.reject("invalid_report_id", report_id="../elsewhere")
        self.reject("missing_or_ambiguous_report", report_id="report-999")

    def test_invalid_and_duplicate_requests_rejected(self):
        self.reject("duplicate_cell_request", cells=[LOCAL, LOCAL])
        self.reject("duplicate_cell_request", cells=[LOCAL, UNSUPPORTED[:5]+LOCAL[5:]])
        bad=LOCAL.copy(); bad[7]="00"
        self.reject("invalid_cell_locator", cells=[bad])
        bad=LOCAL.copy(); bad[0]="Fish\nInjected"
        self.reject("invalid_identity", cells=[bad])

    def test_pin_is_rechecked_after_full_audit(self):
        real = tool._base.audit
        original = (self.root/"manifest.json").read_bytes()
        pin=fixture.hexdigest(original)
        def replace_after(*args):
            result=real(*args)
            (self.root/"manifest.json").write_bytes(original+b" ")
            return result
        with patch.object(tool._base,"audit",side_effect=replace_after):
            self.reject("manifest_digest_mismatch", pin=pin)

    def test_cli_rejection_never_prints_partial_rows_or_paths(self):
        # Two requests could otherwise tempt a consumer to accept the first when
        # the second fails. Integrity failure rejects the whole batch.
        next((self.root/"da").glob("*.pdf")).write_bytes(b"changed")
        out=io.StringIO()
        with redirect_stdout(out):
            code=tool.main(["--capture",str(self.root),"--manifest-sha256",self.pin(),"--as-of",fixture.AS_OF,
                            "--report-id","report-001","--report-date","2026-01-14","--cell",*LOCAL,"--cell",*IMPORTED])
        self.assertEqual(code,1)
        self.assertEqual(json.loads(out.getvalue()), {"schema":tool.SCHEMA,"status":"rejected",
                         "reason":"file_digest_or_reference_mismatch","model_ready_count":0,"issue_eligible":False})
        self.assertNotIn(str(self.root),out.getvalue())


if __name__=="__main__":
    unittest.main()
