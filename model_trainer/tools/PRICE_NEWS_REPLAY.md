# Run the archived price + news model locally

This command produces **retrospective price predictions**, not a current forecast. It runs the six saved December 1 article-context checkpoints: LightGBM and LSTM for each of the Daily-7, Weekly-4 and Monthly-1 point-price contracts, with an equal-weight blend. It does not fit a model, contact a database, publish results or change the serving model.

Use the existing local `article_context` evidence directory (its `freeze_observed` and `runner/attempt_001` subdirectories are required). The archive, checkpoints and private data are **not** distributed in this repository. Use the recorded CPU environment: Python 3.11, NumPy 2.4.4, LightGBM 4.6.0, PyTorch 2.11.0+cpu; no GPU is needed. From the repository root:

```sh
python -IB model_trainer/tools/replay_price_news.py --bundle "<local path to article_context>" --rows-per-horizon 32
```

The command prints one JSON object after all checks pass, with the exact identity and target of each row, article counts, component predictions, blend (PHP), and maximum difference from the saved predictions. The window is the first 32–1,024 frozen verification rows per horizon, in multiples of 32 to preserve the candidate's batch size. It is intentionally bounded: it is **not** a substitute for full-population scoring. A missing checkpoint, changed frozen input, wrong series key, nonfinite value or replay mismatch trips the check and emits no predictions.

The 21 frozen inputs are the previous 14 recorded prices; the global distinct archive-observed article counts for 7, 14 and 30 days; lead, days to target, latest report date, and report age. These are archive counts, **not proof of complete news coverage, historical publication readiness, causality, or product-specific news**. The price values have an issue date; this tool does not independently authenticate their original availability. The archived holdout was already examined. Reproducing it measures software parity, not accuracy improvement.

The published model, hyperparameters, checkpoints, data and schedules are untouched. A current prediction would separately require adequate product/price and news availability receipts at issue time. No such claim or live mode is provided here.

Regression checks (standard library only; also discovered by model CI):

    python -IB -m unittest discover -s model_trainer/tests -p test_price_news_replay_cli.py -v
