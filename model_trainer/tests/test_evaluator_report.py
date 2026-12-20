"""Scoring-only regression tests for sparse and unavailable evaluation metrics."""

import json
import unittest

import numpy as np
import pandas as pd

from pipeline.evaluator import ModelEvaluator


class EvaluatorReportTests(unittest.TestCase):
    def setUp(self):
        self.evaluator = ModelEvaluator()

    @staticmethod
    def frame(categories, actuals, predictions):
        return pd.DataFrame({
            "product_category": categories,
            "product_name": [f"Product {category}" for category in categories],
            "price_index": actuals,
            "predicted_price": predictions,
        })

    def test_no_categories_with_two_rows_preserves_overall_report(self):
        fixture = self.frame(["Rice", "Fish"], [10.0, 20.0], [12.0, 17.0])
        self.assertTrue(self.evaluator.evaluate_per_category(fixture).empty)
        report = self.evaluator.generate_report(fixture)
        self.assertEqual(set(report), {
            "overall", "per_product", "per_category", "n_total_samples", "n_products",
        })
        self.assertEqual(report["per_category"], [])
        self.assertEqual(report["per_product"], [])
        self.assertEqual(report["n_total_samples"], 2)
        self.assertEqual(report["n_products"], 2)
        self.assertEqual(report["overall"]["n"], 2)
        self.assertAlmostEqual(report["overall"]["rmse"], np.sqrt(6.5))
        self.assertAlmostEqual(report["overall"]["mae"], 2.5)
        self.assertAlmostEqual(report["overall"]["mape"], 17.5)

    def test_empty_category_frame_keeps_no_breakdown_rows(self):
        fixture = self.frame([], [], [])
        self.assertTrue(self.evaluator.evaluate_per_category(fixture).empty)
        with self.assertRaisesRegex(ValueError, "nonempty aligned"):
            self.evaluator.generate_report(fixture)

    def test_invalid_pairs_produce_null_scores_without_losing_counts(self):
        fixture = self.frame(["Fish"] * 2, [np.nan, -1.0], [12.0, np.inf])
        with self.assertLogs("pipeline.evaluator", level="INFO") as logs:
            report = self.evaluator.generate_report(fixture)
        self.assertIn("Overall RMSE=N/A, MAE=N/A, MAPE=N/A", logs.output[0])
        self.assertEqual(report["n_total_samples"], 2)
        for metrics in (report["overall"], report["per_product"][0], report["per_category"][0]):
            self.assertIsNone(metrics["mae"])
            self.assertIsNone(metrics["rmse"])
            self.assertIsNone(metrics["mape"])
            self.assertEqual(metrics["n"], 0)
            self.assertEqual(metrics["invalid_sample_count"], 2)
        self.assertEqual(report["per_category"][0]["n_samples"], 2)
        self.assertIn('"rmse": null', json.dumps(report, allow_nan=False))

    def test_true_zero_errors_do_not_hide_undefined_percentage_metrics(self):
        fixture = self.frame(["Rice"] * 2, [0.0, 0.0], [0.0, 0.0])
        with self.assertLogs("pipeline.evaluator", level="INFO") as logs:
            report = self.evaluator.generate_report(fixture)
        self.assertIn("RMSE=0.0000, MAE=0.0000, MAPE=N/A", logs.output[0])
        self.assertEqual(report["overall"]["rmse"], 0.0)
        self.assertEqual(report["overall"]["mae"], 0.0)
        self.assertIsNone(report["overall"]["mape"])
        self.assertEqual(report["overall"]["forecast_accuracy_sample_count"], 0)
        self.assertEqual(report["overall"]["forecast_accuracy_excluded_zero_or_near_zero"], 2)

    def test_mixed_groups_keep_rank_labels_and_missing_scores_as_json_null(self):
        fixture = self.frame(
            ["Fish", "Fish", "Rice", "Rice", "Corn", "Corn"],
            [0.0, 0.0, 20.0, 30.0, 10.0, 20.0],
            [2.0, 3.0, 18.0, 33.0, 14.0, 24.0],
        ).rename(columns={"price_index": "truth", "predicted_price": "prediction"})
        report = self.evaluator.generate_report(fixture, pred_col="prediction", actual_col="truth")
        cats = report["per_category"]
        products = report["per_product"]
        self.assertEqual([row["product_category"] for row in cats], ["Rice", "Corn", "Fish"])
        self.assertEqual([row["product_name"] for row in products], [
            "Product Rice", "Product Corn", "Product Fish",
        ])
        self.assertAlmostEqual(cats[0]["mape"], 10.0)
        self.assertAlmostEqual(cats[1]["mape"], 30.0)
        for scores in (cats[2], products[2]):
            self.assertIsNone(scores["mape"])
            self.assertIsNone(scores["r2"])
            self.assertEqual(scores["n_samples"], 2)
        self.assertEqual(report["overall"]["n"], 6)
        self.assertEqual(report["n_products"], 3)
        self.assertEqual(json.loads(json.dumps(report, allow_nan=False)), report)

    def test_nonfinite_derived_scores_are_null_not_zero_or_invalid_json(self):
        fixture = self.frame(["Fish"] * 2, [1e154, 2e154], [-1e154, -1e154])
        with np.errstate(over="ignore", invalid="ignore"):
            with self.assertLogs("pipeline.evaluator", level="INFO") as logs:
                report = self.evaluator.generate_report(fixture)
        self.assertIn("RMSE=N/A", logs.output[0])
        for scores in (report["overall"], report["per_product"][0], report["per_category"][0]):
            self.assertIsNone(scores["rmse"])
            self.assertIsNone(scores["r2"])
            self.assertAlmostEqual(scores["mae"] / 1e154, 2.5)
            self.assertEqual(scores["n"], 2)
            self.assertEqual(scores["invalid_sample_count"], 0)
        self.assertEqual(json.loads(json.dumps(report, allow_nan=False)), report)
