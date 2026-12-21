"""Synthetic, offline weekly model-input integration. No estimator is imported."""
from copy import deepcopy
from datetime import date, timedelta
from hashlib import sha256
import unittest

import pandas as pd

from evaluation import development_price_snapshot as dev
from evaluation import verified_weekly_news as news
from evaluation import weekly_price_news_receipt as combined
from evaluation import weekly_experiment_frames as exp
from test_development_price_snapshot import SERIES, fake_day
from test_verified_price_inputs import preprocessor_from_checked_source
from test_verified_weekly_news import receipt as fake_news

T1, T2, V = "2026-01-16", "2026-01-30", "2026-03-06"
HISTORY, RESERVE, LABEL_TIME = "2026-01-08", "2026-09-06", "2026-03-02T12:00:00+08:00"


def story(origin):
    day = (date.fromisoformat(origin) - timedelta(days=1)).isoformat()
    return fake_news(canonical_url="https://news.abs-cbn.com/business/fictional-"+origin,
                     source_content_sha256=sha256(("body"+origin).encode()).hexdigest(),
                     review_sha256=sha256(("proof"+origin).encode()).hexdigest(),
                     mapped_series=[tuple(SERIES.split("||"))], published_at=day+"T08:00:00+08:00",
                     published_date=day, captured_at=day+"T09:00:00+08:00",
                     reviewed_at=day+"T10:00:00+08:00")


def snapshot(pre, raw, cells, origin):
    cutoff = origin+"T22:00:00+08:00"
    tomorrow = (date.fromisoformat(origin)+timedelta(days=1)).isoformat()
    return dev.prepare_development_snapshot(
        pre,raw,cells,origins=[{"origin":origin,"feature_cutoff":cutoff}],
        declared_series=[SERIES],history_start=HISTORY,development_start=origin,
        development_through=origin,label_cutoff=tomorrow+"T00:00:00+08:00",reserved_from=RESERVE)


def bind(panels_and_report, origin, articles, absence):
    receipt, _ = combined.prepare_combined_weekly_receipt(
        *panels_and_report,origin=origin,frozen_at=origin+"T21:00:00+08:00",
        news_receipts=articles,absence_receipts=absence)
    return receipt


def make_pins(pre, raw, cells, articles, absences):
    plans = []
    for origin in (T1,T2,V):
        r = bind(snapshot(pre,raw,cells,origin),origin,articles,absences)
        plans.append({"origin":origin,"feature_cutoff":origin+"T22:00:00+08:00",
                      "frozen_at":origin+"T21:00:00+08:00","combined_input_sha256":r["combined_input_sha256"]})
    return plans


def label_pin(pre, raw, cells, plans):
    _, report = dev.prepare_development_snapshot(
        pre,raw,cells,origins=[{"origin":p["origin"],"feature_cutoff":p["feature_cutoff"]} for p in plans],
        declared_series=[SERIES],history_start=HISTORY,development_start=T1,development_through="2026-03-01",
        label_cutoff=LABEL_TIME,reserved_from=RESERVE,include_label_panel_sha256=True)
    return report["label_panel"]["label_panel_sha256"]


class NeverInspectPrice:
    def __float__(self):
        raise AssertionError("a blind target or reserved price was touched")
    def __str__(self):
        raise AssertionError("a blind target or reserved price was touched")


class PairedWeeklyFramesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pre = preprocessor_from_checked_source()
        first, last = date.fromisoformat(HISTORY), date.fromisoformat(V)
        raw, cells = [], []
        for i in range((last-first).days+1):
            a,b = fake_day(first+timedelta(days=i))
            a["price_index"] = b["price_index"] = str(100+2*(i%7))
            raw.append(a); cells.append(b)
        cls.raw,cls.cells = pd.DataFrame(raw),pd.DataFrame(cells)
        cls.news = [story(T1),story(V)]
        base = bind(snapshot(cls.pre,cls.raw,cls.cells,T2),T2,cls.news,[])
        cls.absence = [{
            "series":SERIES,"forecast_origin_manila":T2,"policy":combined.COVERAGE_POLICY,
            "news_freeze_policy":news.FREEZE_POLICY, "complete_for_declared_archive":True,
            "independent_review_verified":True,"publication_window_start_manila":"2026-01-23",
            "publication_window_end_manila":"2026-01-29",
            "series_evidence_sha256":base["news_by_series"][0]["series_evidence_sha256"],
            "qualifying_mapped_article_count":0,"archive_manifest_sha256":"d"*64,
            "coverage_review_sha256":"e"*64,"capture_complete_at":T2+"T01:00:00+08:00",
            "reviewed_at":T2+"T18:00:00+08:00",
        }]
        cls.pins = make_pins(cls.pre,cls.raw,cls.cells,cls.news,cls.absence)
        cls.train_label_pin = label_pin(cls.pre,cls.raw,cls.cells,cls.pins[:2])

    def run_frames(self, *, raw=None, cells=None, articles=None, absences=None, repin=False, **kw):
        raw = self.raw if raw is None else raw
        cells = self.cells if cells is None else cells
        articles = self.news if articles is None else articles
        absences = self.absence if absences is None else absences
        p = make_pins(self.pre,raw,cells,articles,absences) if repin else self.pins
        opts = dict(declared_series=[SERIES],history_start=HISTORY,training_origins=p[:2],
                    validation_origins=p[2:],training_labels_as_of=LABEL_TIME,
                    training_label_panel_sha256=label_pin(self.pre,raw,cells,p[:2]) if repin else self.train_label_pin,
                    reserved_from=RESERVE,
                    news_receipts=articles,absence_receipts=absences)
        return exp.prepare_paired_weekly_frames(self.pre,raw,cells,**dict(opts,**kw))

    def test_exact_paired_arms_known_movement_and_no_validation_labels(self):
        out = self.run_frames()
        self.assertEqual(out["status"],"paired_development_frames_for_review")
        self.assertEqual(out["expected_keys"],{"training":8,"validation":4})
        self.assertEqual(out["eligible_keys"],out["expected_keys"])
        self.assertFalse(out["training_authorized"] or out["publication_authorized"] or out["prospective_result"])
        self.assertEqual(out["feature_columns"]["price_news"],out["feature_columns"]["price_only"]+exp.NEWS)
        series = out["by_series"][SERIES]
        self.assertNotIn("labels",series["validation"])
        t = series["training"]
        self.assertEqual(t["keys"][0],(SERIES,T1,"weekly",1,"2026-01-19","2026-01-25"))
        self.assertEqual(t["labels"][:4],[106.0]*4)
        self.assertEqual(len(set(t["keys"])),8)
        self.assertEqual([x[-1] for x in t["price_news"]],[1]*4+[0]*4)
        # Jan 10-16 observed: 104,106,108,110,112,100,102. No invented movement.
        self.assertEqual(t["price_only"][0][:3],(102.0,0,-2.0))
        self.assertAlmostEqual(t["price_only"][0][3],22/6)
        for arm in series.values():
            self.assertEqual([x[:-1] for x in arm["price_news"]],arm["price_only"])
        self.assertEqual(out["training_news_support_by_series"][SERIES],
                         {"archive_absence_origins":1,"presence_origins":1})

    def test_validation_future_and_reserved_truth_do_not_enter_inputs(self):
        rows, cells = [], []
        for day in ("2026-03-09", RESERVE):
            a,b = fake_day(day); a["price_index"] = b["price_index"] = NeverInspectPrice()
            rows.append(a); cells.append(b)
        blind = self.run_frames(raw=pd.concat([self.raw,pd.DataFrame(rows)],ignore_index=True),
                                cells=pd.concat([self.cells,pd.DataFrame(cells)],ignore_index=True))
        self.assertEqual(blind["frames_sha256"],self.run_frames()["frames_sha256"])

    def test_unknown_and_constant_news_withhold_both_arms(self):
        unknown = self.run_frames(absences=[],repin=True)
        self.assertIsNone(unknown["by_series"])
        self.assertEqual(unknown["first_blocking_reason_counts"],{"training:unknown_news_not_an_archived_zero":4})
        constant = self.run_frames(articles=self.news+[story(T2)],absences=[],repin=True)
        self.assertEqual(constant["eligible_keys"],constant["expected_keys"])
        self.assertIsNone(constant["by_series"])
        self.assertEqual(constant["series_without_training_news_contrast"],[SERIES])
        self.assertEqual(constant["training_news_support_by_series"][SERIES]["presence_origins"],2)

    def test_missing_observed_history_or_target_never_selects_an_easier_cohort(self):
        for removed,problem in (("2026-01-12","training:seven_consecutive_observed_anchor_days_required"),
                                ("2026-02-05","training:all_seven_reviewed_target_days_required")):
            with self.subTest(removed=removed):
                out = self.run_frames(raw=self.raw[self.raw.report_date.ne(removed)],
                                      cells=self.cells[self.cells.report_date.ne(removed)],repin=True)
                self.assertGreater(out["first_blocking_reason_counts"][problem],0)
                self.assertIsNone(out["frames_sha256"])
                self.assertIsNone(out["by_series"])

    def test_news_input_does_not_count_as_training_support_without_the_full_label_cohort(self):
        # T1 has news, T2 a separately reviewed absence. The first removal
        # leaves T1 with three labels; the second leaves it with none.
        for missing, eligible, absence_complete in (
            ({"2026-01-19"}, 7, 1),
            ({"2026-01-19", "2026-01-31", "2026-02-02", "2026-02-09"}, 2, 0),
        ):
            with self.subTest(missing=missing):
                out = self.run_frames(raw=self.raw[~self.raw.report_date.isin(missing)],
                                      cells=self.cells[~self.cells.report_date.isin(missing)],repin=True)
                self.assertEqual(out["eligible_keys"], {"training":eligible, "validation":4})
                self.assertEqual(out["training_news_support_by_series"][SERIES],
                                 {"archive_absence_origins":absence_complete, "presence_origins":0})
                self.assertEqual(out["training_news_input_support_by_series"][SERIES],
                                 {"archive_absence_origins":1, "presence_origins":1})
                self.assertEqual(out["series_without_training_news_contrast"], [SERIES])
                self.assertIsNone(out["by_series"])
                self.assertIsNone(out["frames_sha256"])
                self.assertFalse(out["training_authorized"] or out["publication_authorized"])

    def test_wrong_origin_pin_and_reservation_fail_closed(self):
        p = deepcopy(self.pins[:2]); p[0]["combined_input_sha256"] = "0"*64
        with self.assertRaisesRegex(ValueError,"retained origin digest"):
            self.run_frames(training_origins=p)
        with self.assertRaisesRegex(ValueError,"holdout-crossing"):
            self.run_frames(reserved_from="2026-03-31")

    def test_changed_label_proof_rejected_even_with_identical_prices_and_labels(self):
        cells = self.cells.copy()
        cells.loc[cells.report_date.eq("2026-02-10"),"mapping_ref"] = "another-fictional-reviewed-map"
        with self.assertRaisesRegex(ValueError,"training label evidence differs"):
            self.run_frames(cells=cells)
        with self.assertRaisesRegex(ValueError,"label-panel digest is required"):
            self.run_frames(training_label_panel_sha256="")
        unpinned = snapshot(self.pre,self.raw,self.cells,T1)[1]
        self.assertNotIn("label_panel_sha256",unpinned["label_panel"])  # prior callers unchanged

    def test_training_review_boundary_and_overlapping_four_week_labels_are_rejected(self):
        for opts in ({"training_labels_as_of":V+"T21:00:00+08:00"},
                     {"training_labels_as_of":"2026-03-01T23:59:00+08:00"},
                     {"validation_origins":[self.pins[1]]}):
            with self.subTest(opts=opts), self.assertRaisesRegex(ValueError,"precede validation freeze"):
                self.run_frames(**opts)

    def test_order_not_part_of_feature_content(self):
        r = self.run_frames(training_origins=list(reversed(self.pins[:2])),
                            raw=self.raw.iloc[::-1], cells=self.cells.iloc[::-1],
                            articles=list(reversed(self.news)))
        self.assertEqual(r["frames_sha256"],self.run_frames()["frames_sha256"])


if __name__ == "__main__":
    unittest.main()
