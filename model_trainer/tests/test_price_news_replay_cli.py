import importlib.util
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ENTRY = Path(__file__).resolve().parents[1] / "tools" / "replay_price_news.py"
SPEC = importlib.util.spec_from_file_location("archived_price_news_replay", ENTRY)
replay = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(replay)


class PriceNewsReplayTests(unittest.TestCase):
    @staticmethod
    def case(name="A", unit="kg", target="2026-04-02", h="daily", lead=1):
        from datetime import date
        issue = "2026-04-01"
        d, t = date.fromisoformat(issue), date.fromisoformat(target)
        return {"key": [["Test", name, "Plain", unit, "Local"], issue, target, h, lead],
                "latest_report_date": issue, "report_age_days": 0, "actual": 54.2,
                "x": [50.0]*14 + [0, 1, 3, lead, (t-d).days, (d-replay.EPOCH).days, 0]}

    def test_matches_full_key_not_position(self):
        a, b = self.case(), self.case("B")
        results = [dict(b, prediction=1), dict(a, prediction=2)]
        self.assertEqual([r["prediction"] for r in replay.pair_rows([a, b], results, "daily")], [2, 1])
        for wrong in [[a, a], [a, self.case("B", "piece")], [a], [a, dict(b, actual=9)]]:
            with self.assertRaises(ValueError):
                replay.pair_rows([a, b], wrong, "daily")

    def test_rejects_invalid_or_nonchronological_data(self):
        from copy import deepcopy
        base = self.case()
        for index, value in [(0, float("nan")), (14, -1), (15, 4), (18, 4), (19, 999)]:
            row = deepcopy(base)
            row["x"][index] = value
            with self.assertRaises(ValueError):
                replay.validate_input(row, "daily")
        with self.assertRaises(ValueError):
            replay.validate_input(dict(base, latest_report_date="2026-04-02"), "daily")
        with self.assertRaises(ValueError):
            replay.pair_rows([base, base], [base, base], "daily")
        with self.assertRaises(ValueError):
            replay.validate_input(self.case(target="2026-05-01", h="monthly"), "monthly")
        replay.validate_input(self.case(target="2026-04-12", h="weekly"), "weekly")
        replay.validate_input(self.case(target="2026-05-31", h="monthly"), "monthly")

    def test_rejects_invalid_predictions_and_digest(self):
        ref = dict(lightgbm=1, lstm=1, prediction=1)
        self.assertEqual(replay.compare((1,1,1), ref), 0)
        for bad in [(1,1,1.01), (float("nan"),1,1)]:
            with self.assertRaises(ValueError): replay.compare(bad, ref)
        with tempfile.TemporaryDirectory() as where:
            p=Path(where)/"checkpoint"
            p.write_bytes(b"wrong")
            with self.assertRaises(ValueError): replay.verified(p, "0"*64)

    def test_missing_bundle_and_invalid_window_fail_before_emitting_predictions(self):
        with tempfile.TemporaryDirectory() as dirname:
            for size in ("16", "32"):
                p = subprocess.run([sys.executable, "-IB", str(ENTRY),
                                    "--bundle", dirname, "--rows-per-horizon", size],
                                   text=True, capture_output=True)
                self.assertNotEqual(p.returncode, 0)
                self.assertEqual(p.stdout, "")
                self.assertIn("Replay unavailable:", p.stderr)


if __name__ == "__main__":
    unittest.main()
