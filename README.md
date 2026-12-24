# FOODCAST

FOODCAST is a thesis project for exploring **retail commodity prices in the Philippine National Capital Region (NCR)**. It brings together Department of Agriculture (DA) market reports, a bilingual market dashboard, and research on forecasting the price of a specific commodity on a future date.

**Does the forecast use news?** The saved research model does: it combines past prices with counts of official DA articles. The reviewed local snapshot does not: its price-only pipeline explicitly disables news. Seeing a story on the website does not mean it influenced a forecast. The results below compare LightGBM, LSTM and their 50:50 blend on the **same historical price-plus-news inputs**. They do not establish that adding news helped, or that the archived model should replace the price-only forecast.

**In this README:** [How the system works](#how-the-system-works) · [Components](#components) · [Local setup](#local-setup) · [Model inputs and horizons](#model-inputs-and-horizons) · [Historical results](#historical-results) · [Reproduce the results](#reproduce-the-results) · [What would justify a new forecast?](#before-a-new-forecast)

## How the system works

1. **Collect the source.** The [DA price-monitoring page](https://www.da.gov.ph/price-monitoring/) links to dated price reports. The [DA news archive](https://www.da.gov.ph/category/news/) is the first-party research source for article counts. Keep the report or article version and the time it was obtained; a publication date alone does not tell us what was available at forecast time.
2. **Identify the observation.** A price belongs to an exact category, commodity, variant, origin and unit. Use the right row and the **NCR Average** column. The average and prevailing prices can differ even in the same row. The neighboring prevailing-price column is not the model target. A downloaded PDF is evidence, not a model-ready price.
3. **Make a dated forecast outside the web request.** Each forecast has an issue date (when the prediction was made) and a target date (the day whose price it predicts). The local price-only snapshot and the archived price-plus-news experiment are different paths. The latter has six saved models, not a live training job triggered by a page view.
4. **Serve prices, news and forecasts separately.** In the local design, visitors can search in English or Filipino, inspect a commodity, open market locations and browse news. The local forecast API reads saved forecasts. A missing forecast for an exact variant is not permission to show another variant or use a different issue date. Missing data should look different from a real zero.

## Components

| Component | What it does |
| --- | --- |
| Web app | A Next.js application in [`foodcast/`](./foodcast/README.md). The updated **local working frontend** is the design reference. It is not assumed to match whichever version is online. |
| Tracked data and API code | The [price writer](./scraper/db.py) upserts extracted rows into the `food_prices` table. The repository also contains a [Supabase Edge Function](./supabase/functions/foodcast/index.ts) for dashboard data and saved forecast selection. These are code paths, not evidence that a particular deployment or job ran. |
| Local snapshot | The inspected local workflow runs `prospective_snapshot_cli` with `use_news=False` and loads `calendar_lead_v2`. Its local `/api/forecast/latest` route reads saved outputs. News displayed by the separate news route is not a numeric input to that snapshot. These local pieces need not be present in a fresh clone. |
| Archived price-plus-news study | A LightGBM tree ensemble and an LSTM neural network make separate predictions for each forecast horizon. The study saves both component predictions and their 50:50 average for each eligible case. The table compares those three outputs, not a live application run. |
| Repository trainer | [`model_trainer/README.md`](./model_trainer/README.md) documents a separate trainer and its own evaluation and promotion rules. Do not use its scores or ensemble settings to describe the archived article-count experiment. |

## Local setup

Start from a clone of the repository. For the web app, the [project CI](./.github/workflows/validate.yml) uses **Node.js 22.19.0 and pnpm 10**. From the repository root:

```sh
cd foodcast
pnpm install --frozen-lockfile
pnpm exec tsc --noEmit --incremental false
pnpm run dev
```

Open `http://localhost:3000`. The dev script reads the project root’s `.env`; use an authorized development configuration for data-backed pages, not a production or service-role credential in the browser. A fresh clone does not contain private captures, research weights or the uncommitted frontend. The [frontend guide](./foodcast/README.md) is still available. To check the model tools without private data, skip to [Reproduce the results](#reproduce-the-results). None of these steps requires publishing a forecast.

## Model inputs and horizons

Each example identifies a category, commodity, variant, origin and unit, plus a forecast issue date, target date, horizon and lead. The target is the **price on the target date in pesos per recorded unit**, never a weekly or monthly average.

- **Daily-7:** each of the next seven calendar days.
- **Weekly-4:** the Sunday closing each of the next four full Monday–Sunday weeks. Week 1 starts on the first Monday **strictly after** issue, even when issue itself is a Monday.
- **Monthly-1:** the last calendar day of the following month.

There are six saved checkpoints: one **LightGBM** and one **LSTM** for each of the three horizons. For the saved candidate, training used targets **before July 1, 2025**. The archived report identifies no separate development population or development scores for this candidate; unavailable training/development metrics should not be read as zero. The tree receives 21 values: 14 prior observed prices for the exact series, three counts of distinct archived DA article IDs over 7/14/30 days, and four timing fields (lead, days to target, latest report date, report age). The LSTM reads those 14 prices in sequence, repeating the seven context fields at each step. The two outputs are returned to pesos and averaged:

```text
hybrid price = 0.50 × LightGBM price + 0.50 × LSTM price
```

The historic feature construction used the publisher date plus one Manila day as an availability assumption and windows `[issue date − window, issue date)` (start included, issue date excluded). All series issued on the same date see the same article counts. These inputs are **not sentiment, article text, product-specific stories, or a guarantee of what was available in real time**. The frozen inventory contained 2,326 distinct article IDs with first-party DA URLs; an official URL does not establish which version was available on a past forecast date.

## Historical results

Which model performed best when given the same prices and DA news counts? Each table scores the three saved predictions against the **same actual prices** for that forecast horizon. Lower is better for all three measures.

### Daily

| Model | MAE (PHP) | RMSE (PHP) | MAPE (%) |
| --- | ---: | ---: | ---: |
| LightGBM | 5.2731 | 12.2471 | 5.3251 |
| LSTM | 6.4042 | 12.8311 | 5.6953 |
| Hybrid (50:50) | 5.3869 | 12.3217 | 4.0574 |

### Weekly

| Model | MAE (PHP) | RMSE (PHP) | MAPE (%) |
| --- | ---: | ---: | ---: |
| LightGBM | 13.8862 | 32.8120 | 10.6062 |
| LSTM | 16.3526 | 34.7414 | 10.8106 |
| Hybrid (50:50) | 14.3284 | 33.1188 | 8.3839 |

### Monthly

| Model | MAE (PHP) | RMSE (PHP) | MAPE (%) |
| --- | ---: | ---: | ---: |
| LightGBM | 21.4474 | 44.9246 | 16.1500 |
| LSTM | 23.3375 | 45.9135 | 14.5205 |
| Hybrid (50:50) | 21.3364 | 44.7326 | 13.0630 |

Daily scores were independently recalculated; weekly and monthly scores are from the archived metrics report and await a fresh recalculation.

The hybrid had the lowest percentage error at all three horizons. LightGBM had the lowest MAE and RMSE for daily and weekly forecasts; the hybrid had the lowest values on all three measures for monthly forecasts. These are retrospective results, not a test on new data or proof that the news features caused an improvement.

**How to read the measures.** MAE is the average absolute miss in pesos per recorded unit. RMSE is the square root of the mean squared miss in those same units; large errors matter more. MAPE is the average absolute miss divided by the absolute actual price, expressed as a percentage. An actual price of zero is excluded from MAPE only; there were no zero actuals in this saved population.

## Reproduce the results

From the repository root, these synthetic regression tests require no private data:

```sh
python -IB -m unittest discover -s model_trainer/tests -p test_price_news_replay_cli.py -v
python -IB -m unittest discover -s model_trainer/tests -p test_capture_audit_cli.py -v
```

If you already have the authorized local `article_context` evidence bundle and the CPU environment in the [replay guide](./model_trainer/tools/PRICE_NEWS_REPLAY.md), run:

```sh
python -IB model_trainer/tools/replay_price_news.py --bundle "<local path to article_context>" --rows-per-horizon 32
```

This verifies pinned inputs, six checkpoints and stored predictions, then recomputes 32 cases per horizon (96 total). It tests inference parity, **not** the accuracy table or the full 220,400-key population.

**To reproduce the three tables**, use the authorized local checkpoint-review archive at `artifacts/price_news_checkpoint_review_20261202/` (relative to the research checkout; it is not included in a fresh clone). `REPORT.txt` records the study scope and fit cutoff; `metrics.json` pins the three prediction files. Each CSV stores `actual`, `lightgbm`, `lstm` and `hybrid` on the same rows. This comparison covers **all 220,400 eligible historical keys**: 133,708 daily, 71,200 weekly and 15,492 monthly. It does not filter on whether an older price-only prediction was available. That separate historical comparison remains in the archived reports, not in these tables.

<details>
<summary>Archived scope and verification</summary>

Each pair below gives the issue-date range, followed by its target-date range, both in 2026: **Daily**, Apr 1–Nov 15 → Apr 2–Nov 16; **Weekly**, Apr 1–Nov 8 → Apr 12–Nov 15; **Monthly**, Apr 1–Sep 30 → May 31–Oct 31. These are dates of already studied records, not dates for a new prospective comparison.

The source for the recorded scores is the archived `metrics.json` (SHA-256 `3f25e644289090a55d3713540c6b4b4f9803774a232a491831f9b7c09a7f7888`), which records the three CSV checksums. The daily scores have been independently reproduced from the pinned prediction export. A local file-reading failure prevented independent weekly and monthly recalculation for this README revision; both tables retain the archived scores, not newly verified results. The complete three-horizon run below remains pending.

</details>

Run this read-only Python snippet from the research checkout. It does not train a model or generate a forecast.

```python
import csv
import hashlib
import json
from math import fsum, isclose, isfinite, sqrt
from pathlib import Path

root = Path("artifacts/price_news_checkpoint_review_20261202")
pins = json.loads((root / "metrics.json").read_text(encoding="utf-8-sig"))["horizons"]
columns = ("actual", "lightgbm", "lstm", "hybrid")

for horizon, size in (("daily", 133708), ("weekly", 71200), ("monthly", 15492)):
    path = root / f"{horizon}_historical_predictions.csv"
    if hashlib.sha256(path.read_bytes()).hexdigest() != pins[horizon]["csv_sha256"]:
        raise ValueError(f"{horizon}: not the frozen prediction export")
    with path.open(encoding="utf-8-sig", newline="") as f:
        rows = [tuple(float(r[k]) for k in columns) for r in csv.DictReader(f)]
    if len(rows) != size or not all(isfinite(x) for row in rows for x in row):
        raise ValueError(f"{horizon}: incomplete or non-finite records")
    if not all(isclose(h, (g + l) / 2, rel_tol=1e-12, abs_tol=1e-10)
               for _, g, l, h in rows):
        raise ValueError(f"{horizon}: hybrid does not match the 50:50 blend")

    for i, name in enumerate(("LightGBM", "LSTM", "Hybrid (50:50)"), 1):
        errors = [(abs(row[i] - row[0]), abs(row[0])) for row in rows]
        pct = [e / a for e, a in errors if a != 0]
        mae = fsum(e for e, _ in errors) / size
        rmse = sqrt(fsum(e * e for e, _ in errors) / size)
        mape = 100 * fsum(pct) / len(pct)
        print(horizon, name, f"MAE={mae:.4f} RMSE={rmse:.4f} MAPE={mape:.4f}%")
```

No checkpoints, raw captures or per-record predictions are distributed here. See the [capture audit contract](./model_trainer/tools/PRICE_NEWS_CAPTURE_AUDIT.md) for what an offline timestamp or checksum can and cannot show.

## Before a new forecast

The inspected December 21 paired capture contained seven DA price-report PDFs and 32 saved articles across four listing pages, **not** 14 reviewed prices per series or verified model-ready news features. An unknown news window is **missing**, not a zero. Keep the current forecast path unchanged unless a new, independently reviewed prospective comparison establishes all of the following:

1. **Source readiness by issue time.** Verify exact NCR Average cells, series identity and report availability; require the 14 admissible prior observations and supported report age. Restrict news to official DA article versions. A general news feed, a DA index page, or a later revision is not evidence of an eligible article at the original cutoff.
2. **A fresh precommitted study.** Sign off on future Manila issue dates, identities, horizons, issue deadline, exact frozen models and scoring rules before seeing outcomes. Do not reuse the already-inspected period. For scale, 133 identities × 30 origins × (7 + 4 + 1) targets yields **47,880 scheduled slots**, not 47,880 verified observations.
3. **Honest evaluation.** Record missing, late and withheld slots in the full denominator; only score paired forecasts after target prices mature. Report both coverage and error against the fixed comparator. A technically reproducible run or lower MAPE alone is insufficient for promotion.
