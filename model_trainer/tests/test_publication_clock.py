"""The live publisher must not turn a report date or a replay into its issue clock."""
import io
import json
import sys
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pandas as pd

from main import main
from pipeline.prediction_writer import PredictionWriter


class PublicationClockTests(unittest.TestCase):
    def setUp(self):
        # 16:00 UTC is already midnight on the next day in Manila.
        self.now = datetime(2026, 12, 19, 16, 0, tzinfo=timezone.utc)
        self.day = "2026-12-20"
        clock = self.enterContext(patch("pipeline.prediction_writer.datetime"))
        clock.now.side_effect = lambda tz: self.now.astimezone(tz)
        self.registry = self.enterContext(patch("pipeline.prediction_writer.ModelRegistry.get"))
        engine = self.registry.return_value.load_all.return_value.engine
        self.registry.return_value.load_all.return_value.run_id = "fixture-model"
        self.forecast = SimpleNamespace(
            dates=pd.date_range("2026-12-21", periods=30), point=[50.] * 30)
        engine.forecast_many.return_value = [self.forecast]
        self.engine = engine
        w = self.writer = object.__new__(PredictionWriter)
        w.cfg = SimpleNamespace(max_fill_days=7)
        w.fetcher, w.preprocessor, w.db = Mock(), Mock(), Mock()
        w.fetcher.fetch_latest_date.return_value = self.day
        w.fetcher.fetch_all.return_value = pd.DataFrame([{
            "product_category": "Fixture", "product_name": "Example",
            "product_variant": "Test", "origin": "Fixture", "unit": "kg",
            "report_date": self.day, "price_index": 50., "observed_price": 50.,
            "is_observed": True,
        }])
        w.preprocessor.validate.side_effect = lambda raw: raw.copy()
        w._product_ids = Mock(return_value={("Fixture", "Example", "Test", "Fixture", "kg"): "p"})
        w.check_schema, w._quality_metrics = Mock(), Mock(return_value={})
        w.sync_model_confidence_evaluations = Mock(return_value=0)
        w.db.rpc.return_value.execute.return_value = SimpleNamespace(data=12)

    def test_cli_rejects_future_or_historical_publication_before_reading_data(self):
        for requested in ("2026-12-21", "2026-12-19"):
            self.writer.fetcher.fetch_all.return_value.loc[0, "report_date"] = min(self.day, requested)
            self.forecast.dates = pd.date_range(pd.Timestamp(requested) + timedelta(days=1), periods=30)
            with (
                self.subTest(requested=requested),
                patch.object(PredictionWriter, "__init__", lambda w: w.__dict__.update(self.writer.__dict__)),
                patch.object(sys, "argv", ["foodcast-trainer", "predict", "--origin", requested]),
                redirect_stdout(io.StringIO()),
            ):
                with self.assertRaisesRegex(ValueError, "must match today's Manila issue date"):
                    main()
                self.writer.fetcher.fetch_latest_date.assert_not_called()
                self.registry.assert_not_called()
                self.writer.db.rpc.assert_not_called()

    def test_a_future_report_never_advances_default_or_explicit_today(self):
        self.writer.fetcher.fetch_latest_date.return_value = "2026-12-22"
        for requested in (None, self.day):
            with self.subTest(requested=requested):
                with self.assertRaisesRegex(ValueError, "after Manila issue date"):
                    self.writer.run(origin_date=requested)
                self.writer.fetcher.fetch_all.assert_not_called()
                self.registry.assert_not_called()
                self.writer.db.rpc.assert_not_called()

    def test_missing_or_malformed_latest_date_is_not_substituted_with_today(self):
        for latest in (None, "20261220", "2026-02-30"):
            with self.subTest(latest=latest):
                self.writer.fetcher.reset_mock()
                self.registry.reset_mock()
                self.writer.fetcher.fetch_latest_date.return_value = latest
                with self.assertRaises((ValueError, RuntimeError)):
                    self.writer.run()
                self.writer.fetcher.fetch_all.assert_not_called()
                self.registry.assert_not_called()

    def test_raw_price_reader_must_respect_the_issue_date(self):
        for bad_date in ("2026-12-21", None, "not-a-date"):
            with self.subTest(bad_date=bad_date):
                self.writer.fetcher.fetch_all.return_value.loc[0, "report_date"] = bad_date
                with self.assertRaisesRegex(ValueError, "on or before the Manila issue date"):
                    self.writer.run()
                self.registry.assert_not_called()
                self.writer.preprocessor.validate.assert_not_called()
                self.writer.db.rpc.assert_not_called()

    def test_valid_vintage_uses_manila_today_not_old_observation_or_utc_day(self):
        for latest, requested in (("2026-12-19", None), (self.day, self.day)):
            with self.subTest(latest=latest, requested=requested):
                self.writer.fetcher.fetch_latest_date.return_value = latest
                self.writer.fetcher.fetch_all.return_value.loc[0, "report_date"] = latest
                result = self.writer.run(origin_date=requested)
                self.writer.fetcher.fetch_all.assert_called_with(through_date=self.day)
                self.assertEqual(result["forecast_origin_date"], self.day)
                rpc, payload = self.writer.db.rpc.call_args.args
                self.assertEqual(rpc, "publish_forecast_run_with_metrics")
                self.assertEqual(payload["p_generated_at"], self.now.isoformat())
                self.assertEqual(len(payload["p_rows"]), 12)
                self.assertEqual({r["forecast_origin_date"] for r in payload["p_rows"]}, {self.day})

    def test_same_day_retry_or_fallback_retains_the_first_submission_timestamp(self):
        for failure, second_rpc in (("57014 statement timeout", "publish_forecast_run_with_metrics"),
                                    ("publish_forecast_run_with_metrics does not exist", "publish_forecast_run")):
            with self.subTest(failure=failure):
                self.now = started = datetime(2026, 12, 20, 3, 0, tzinfo=timezone.utc)
                self.writer.db.rpc.reset_mock()
                responses = iter([RuntimeError(failure), SimpleNamespace(data=12)])

                def retry_once():
                    response = next(responses)
                    if isinstance(response, Exception):
                        self.now += timedelta(minutes=1)
                        raise response
                    return response

                self.writer.db.rpc.return_value.execute.side_effect = retry_once
                with patch("time.sleep"):
                    self.writer.run()
                calls = self.writer.db.rpc.call_args_list
                self.assertEqual([c.args[0] for c in calls],
                                 ["publish_forecast_run_with_metrics", second_rpc])
                self.assertEqual([c.args[1]["p_generated_at"] for c in calls],
                                 [started.isoformat()] * 2)
                self.assertEqual("p_metrics" in calls[1].args[1],
                                 second_rpc == "publish_forecast_run_with_metrics")

    def test_predict_cli_reports_metrics_only_if_the_successful_rpc_sent_them(self):
        primary = "publish_forecast_run_with_metrics"
        legacy = "publish_forecast_run"
        missing = f"{primary} does not exist"
        timeout = "57014 statement timeout"
        for failures, final_rpc in (
            ((), primary), ((timeout,), primary),
            ((missing,), legacy), ((timeout, missing), legacy),
        ):
            with self.subTest(failures=failures):
                rpc = self.writer.db.rpc
                rpc.reset_mock()
                rpc.return_value.execute.side_effect = [
                    *(RuntimeError(msg) for msg in failures), SimpleNamespace(data=12)]
                out = io.StringIO()
                with (
                    patch.object(PredictionWriter, "__init__",
                                 lambda w: w.__dict__.update(self.writer.__dict__)),
                    patch.object(sys, "argv", ["foodcast-trainer", "predict"]),
                    patch("time.sleep"),
                    redirect_stdout(out),
                ):
                    main()
                result = json.loads(out.getvalue())
                calls = rpc.call_args_list
                self.assertEqual([call.args[0] for call in calls],
                                 [primary] * len(failures) + [final_rpc])
                payload = calls[-1].args[1]
                self.assertEqual("p_metrics" in payload, final_rpc == primary)
                self.assertIs(result["quality_metrics_published"], final_rpc == primary)
                self.assertEqual(result["database_result"], 12)
                if final_rpc == legacy:
                    self.assertEqual(payload, {k: v for k, v in calls[-2].args[1].items()
                                               if k != "p_metrics"})

    def test_failed_legacy_publication_does_not_produce_a_success_report(self):
        self.writer.db.rpc.return_value.execute.side_effect = [
            RuntimeError("publish_forecast_run_with_metrics does not exist"),
            RuntimeError("fixture legacy write failed"),
        ]
        with self.assertRaisesRegex(RuntimeError, "fixture legacy write failed"):
            self.writer.run()
        self.writer.sync_model_confidence_evaluations.assert_not_called()

    def test_midnight_during_forecasting_does_not_publish_yesterdays_vintage(self):
        self.now += timedelta(hours=23, minutes=59)

        def cross_midnight(*_args):
            self.now += timedelta(minutes=1)
            return [self.forecast]

        self.engine.forecast_many.side_effect = cross_midnight
        with self.assertRaisesRegex(RuntimeError, "Manila issue date changed"):
            self.writer.run()
        self.writer.db.rpc.assert_not_called()

    def test_a_retry_or_legacy_fallback_cannot_submit_after_midnight(self):
        for failure in ("57014 statement timeout", "publish_forecast_run_with_metrics does not exist"):
            with self.subTest(failure=failure):
                self.now = datetime(2026, 12, 20, 15, 59, tzinfo=timezone.utc)
                self.writer.db.rpc.reset_mock()

                def first_attempt():
                    self.now += timedelta(minutes=1)
                    raise RuntimeError(failure)

                self.writer.db.rpc.return_value.execute.side_effect = first_attempt
                with patch("time.sleep"), self.assertRaisesRegex(RuntimeError, "Manila issue date changed"):
                    self.writer.run()
                self.assertEqual([c.args[0] for c in self.writer.db.rpc.call_args_list],
                                 ["publish_forecast_run_with_metrics"])
