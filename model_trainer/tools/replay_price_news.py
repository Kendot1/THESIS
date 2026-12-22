"""Run the archived FOODCAST price + article-count models on frozen historical cases.

This is a no-fit, CPU-only, retrospective diagnostic. It never issues a forecast.
"""
from __future__ import annotations

import argparse
import calendar
import hashlib
import json
import math
import os
from datetime import date, timedelta
from itertools import islice
from pathlib import Path

HORIZONS = ("daily", "weekly", "monthly")
FEATURES = ([f"price_{i}" for i in range(1, 15)] +
            [f"article_count_{d}d" for d in (7, 14, 30)] +
            ["lead", "lead_days", "report_date", "report_age_days"])
MANIFEST = "b7c4727e41b15323f8b729b086bcbc09569f039de98bad71f7aaafee03ed8ac1"
FREEZE = "f10dbd7a2e9ca9d45568b68560b2f9b82422c144dd879f14c55f3bf3d4e27645"
CHECKPOINTS = {
    "daily": ("f260079325aa57dbc545c0a06c9c22ed30bb386a9cb635bb17ccaf333f50ece4",
              "e500aee466578d17a23080be8a3258210dd19369f7555fd08bce6288389f5b0e"),
    "weekly": ("ff70c6af88d7314cb728c6b99e993f9e7515b80d5dd5c779b033045768c9ca8a",
               "899f26c0341ff898022003d63cd2a2b4cb3dffd1da9737687c23e7c22a57eef2"),
    "monthly": ("15256ff01eb3e2f8b0ed17a5dce9f1b282c7cdbc6bcc36d74f172240669cdc6d",
                "76e594f364b1b85fcf4976714275a8b2a1584020a9115ed844d9a03714299ab3"),
}
PREDICTIONS = {
    "daily": "9bec56816de15e4f2f27febe582db1efeda7d7728773db21b43f1ceceebfe229",
    "weekly": "e458b553352051ffb8864916dfe27ad288237bbe19f1f78aa4455d2acdcff2ec",
    "monthly": "bb1b57412708a139d8be9e7b0f16f9fd41cad8b109d22201a128e0c233537b3a"
}
EPOCH = date(1970, 1, 1)


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def verified(path, expected):
    with path.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    require(digest == expected, f"{path.name}: unexpected artifact digest")


def key(row, horizon):
    ident, issue, target, family, lead = row["key"]
    require(isinstance(ident, list) and len(ident) == 5 and
            all(isinstance(v, str) and v.strip() for v in ident), "invalid series identity")
    require(family == horizon and type(lead) is int, "invalid horizon/lead")
    start, stop = date.fromisoformat(issue), date.fromisoformat(target)
    if horizon == "daily":
        valid = 1 <= lead <= 7 and stop == start + timedelta(days=lead)
    elif horizon == "weekly":
        first_monday = start + timedelta(days=7-start.weekday())
        valid = 1 <= lead <= 4 and stop == first_monday + timedelta(days=6+7*(lead-1))
    else:
        y, m = start.year + int(start.month == 12), start.month % 12 + 1
        valid = lead == 1 and stop == date(y, m, calendar.monthrange(y, m)[1])
    require(valid, "target does not match the frozen calendar contract")
    return tuple(ident), issue, target, horizon, lead


def validate_input(row, horizon):
    identity = key(row, horizon)
    x = row["x"]
    require(len(x) == len(FEATURES) and all(type(v) in (int, float) and math.isfinite(v) for v in x),
            "invalid feature order, width or value")
    counts = x[14:17]
    require(all(v >= 0 and v == int(v) for v in counts) and counts == sorted(counts),
            "inconsistent archive-observed counts")
    issue, target, report = map(date.fromisoformat, (identity[1], identity[2], row["latest_report_date"]))
    require(report <= issue and x[17:] == [identity[4], (target-issue).days,
            (report-EPOCH).days, (issue-report).days] and x[20] == row["report_age_days"],
            "price report/lead is inconsistent with the issue date")
    return identity


def take(path, count):
    with path.open(encoding="utf8") as stream:
        rows = [json.loads(line) for line in islice(stream, count)]
    require(len(rows) == count, f"{path.name}: truncated replay window")
    return rows


def pair_rows(inputs, outputs, horizon):
    left = [validate_input(row, horizon) for row in inputs]
    right = {key(row, horizon): row for row in outputs}
    require(len(set(left)) == len(left) and len(right) == len(outputs) and set(left) == set(right),
            "duplicate, missing or unexpected replay keys")
    require(left == sorted(left), "unexpected frozen input order")
    expected = [right[k] for k in left]
    require(all(i["actual"] == e["actual"] for i, e in zip(inputs, expected)),
            "verification target does not match on the exact key")
    return expected


def predict(inputs, tree_path, lstm_path):
    import lightgbm as lgb
    import numpy as np
    import torch
    from torch import nn

    # Exact frozen transform, not a fit on verification data.
    x = np.asarray([r["x"] for r in inputs], dtype=np.float32)
    x[:, :17] /= 100
    x[:, 18] /= 62
    x[:, 19] = (x[:, 19] - 18262) / 365.25
    x[:, 20] /= 30
    tree = lgb.Booster(model_file=str(tree_path))
    require(tree.num_feature() == 21, "unexpected LightGBM feature count")
    tree_pred = tree.predict(x, num_threads=1) * 100

    class Net(nn.Module):
        def __init__(self):
            super().__init__()
            self.lstm = nn.LSTM(8, 16, batch_first=True)
            self.head = nn.Linear(16, 1)

        def forward(self, seq):
            return self.head(self.lstm(seq)[0][:, -1, :]).squeeze(-1)

    torch.set_num_threads(1)
    net = Net().cpu()
    net.load_state_dict(torch.load(lstm_path, map_location="cpu", weights_only=True))
    net.eval()
    lstm_pred = []
    with torch.no_grad():
        for start in range(0, len(x), 32):
            batch = x[start:start+32]
            seq = np.concatenate((batch[:, :14, None],
                                  np.broadcast_to(batch[:, None, 14:], (len(batch), 14, 7))), axis=2)
            lstm_pred.extend((net(torch.from_numpy(seq)) * 100).tolist())
    require(len(tree_pred) == len(inputs) == len(lstm_pred), "model omitted rows")
    return [(float(t), float(l), (float(t)+float(l))/2) for t, l in zip(tree_pred, lstm_pred)]


def compare(result, expected):
    values = [expected[n] for n in ("lightgbm", "lstm", "prediction")]
    require(all(math.isfinite(v) for v in (*result, *values)), "nonfinite model output")
    require(all(math.isclose(a, b, rel_tol=0, abs_tol=1e-5) for a, b in zip(result, values)),
            "checkpoint output differs from saved verification output")
    return max(abs(a-b) for a, b in zip(result, values))


def replay(bundle, count):
    require(1 <= count <= 1024 and count % 32 == 0,
            "rows per horizon must be a multiple of 32 from 32 to 1024 (frozen LSTM batching)")
    freeze, run = bundle/"freeze_observed", bundle/"runner"/"attempt_001"
    verified(freeze/"manifest.json", MANIFEST)
    verified(run/"freeze.json", FREEZE)
    manifest = json.loads((freeze/"manifest.json").read_text(encoding="utf8"))
    config = json.loads((run/"freeze.json").read_text(encoding="utf8"))
    require(config["manifest_sha256"] == MANIFEST and config["feature_order"] == FEATURES,
            "unsupported frozen feature contract")
    rows, errors = {}, {}
    # Verify all six models, all three entire input files, and reference predictions before inference.
    for h in HORIZONS:
        for name, sha in zip(("lightgbm", "lstm"), CHECKPOINTS[h]):
            verified(run/f"{h}_{name}.checkpoint", sha)
        verified(freeze/f"{h}_verify.jsonl", manifest["outputs_sha256"][f"{h}_verify.jsonl"])
        verified(run/f"{h}_predictions.jsonl", PREDICTIONS[h])
    for h in HORIZONS:
        inputs = take(freeze/f"{h}_verify.jsonl", count)
        expected = pair_rows(inputs, take(run/f"{h}_predictions.jsonl", count), h)
        outputs = predict(inputs, run/f"{h}_lightgbm.checkpoint", run/f"{h}_lstm.checkpoint")
        rows[h], errors[h] = [], 0.0
        for original, actual, saved in zip(inputs, outputs, expected, strict=True):
            errors[h] = max(errors[h], compare(actual, saved))
            rows[h].append({"key": original["key"], "lightgbm_php": actual[0], "lstm_php": actual[1],
                            "predicted_price_php": actual[2], "archive_counts_7_14_30d": original["x"][14:17]})
    return {"scope": "retrospective_saved_case_replay_only", "current_forecast": False,
            "news_coverage": "archive lower bounds; publication and historical readiness unverified",
            "new_fits": 0, "candidate": "article_context/runner/attempt_001", "freeze_sha256": FREEZE,
            "n_per_horizon": count, "max_abs_replay_difference_php": errors, "predictions": rows}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bundle", type=Path, required=True, help="Dec 1 article_context directory")
    parser.add_argument("--rows-per-horizon", type=int, default=32, help="32..1024, multiple of 32")
    args = parser.parse_args()
    for name in ("OMP_NUM_THREADS", "MKL_NUM_THREADS", "OPENBLAS_NUM_THREADS"):
        os.environ[name] = "1"
    try:
        result = replay(args.bundle, args.rows_per_horizon)
        print(json.dumps(result, ensure_ascii=True, allow_nan=False, separators=(",", ":")))
    except (OSError, ValueError, KeyError, TypeError, RuntimeError, ImportError) as exc:
        parser.exit(2, f"Replay unavailable: {exc}\n")


if __name__ == "__main__":
    main()
