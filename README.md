# FOODCAST

FOODCAST is a thesis project for exploring **retail commodity prices in the Philippine National Capital Region (NCR)**. It brings together Department of Agriculture (DA) market reports, a bilingual market dashboard, and research on forecasting the price of a specific commodity on a future date.

**Does the forecast use news?** The saved research model does: it combines past prices with counts of official DA articles. The reviewed local snapshot does not: its price-only pipeline explicitly disables news. Seeing a story on the website does not mean it influenced a forecast. On the historical matched cases, the news model reduced percentage error but increased error in pesos at all three horizons. The evidence does not support switching to it.

**In this README:** [How the system works](#how-the-system-works) · [Components](#components) · [Local setup](#local-setup) · [Model inputs and horizons](#model-inputs-and-horizons) · [Historical results](#historical-results) · [Reproduce the results](#reproduce-the-results) · [What would justify a new forecast?](#before-a-new-forecast)

## How the system works

1. **Collect the source.** The [DA price-monitoring page](https://www.da.gov.ph/price-monitoring/) links to dated price reports. The [DA news archive](https://www.da.gov.ph/category/news/) is the first-party research source for article counts. Keep the report or article version and the time it was obtained; a publication date alone does not tell us what was available at forecast time.
2. **Identify the observation.** A price belongs to an exact category, commodity, variant, origin and unit. Use the right row and the **NCR Average** column. For example, one Local Round Scad row in the December 18, 2026 report has an average of ₱298.78 and a prevailing price of ₱300.00. Reading the neighboring column would change the target while still producing a plausible number. A downloaded PDF is evidence, not a model-ready price.
3. **Make a dated forecast outside the web request.** Each forecast has an issue date (when the prediction was made) and a target date (the day whose price it predicts). The local price-only snapshot and the archived price-plus-news experiment are different paths. The latter has six saved models, not a live training job triggered by a page view.
4. **Serve prices, news and forecasts separately.** In the local design, visitors can search in English or Filipino, inspect a commodity, open market locations and browse news. The local forecast API reads saved forecasts. A missing forecast for an exact variant is not permission to show another variant or use a different issue date. Missing data should look different from a real zero.

## Components

| Component | What it does |
| --- | --- |
| Web app | A Next.js application in [`foodcast/`](./foodcast/README.md). The updated **local working frontend** is the design reference. It is not assumed to match whichever version is online. |
| Tracked data and API code | The [price writer](./scraper/db.py) upserts extracted rows into the `food_prices` table. The repository also contains a [Supabase Edge Function](./supabase/functions/foodcast/index.ts) for dashboard data and saved forecast selection. These are code paths, not evidence that a particular deployment or job ran. |
| Local snapshot | The inspected local workflow runs `prospective_snapshot_cli` with `use_news=False` and loads `calendar_lead_v2`. Its local `/api/forecast/latest` route reads saved outputs. News displayed by the separate news route is not a numeric input to that snapshot. These local pieces need not be present in a fresh clone. |
| Archived price-plus-news study | A LightGBM tree ensemble and an LSTM neural network make separate predictions for each forecast horizon. Their average is evaluated against a **fixed historical price-only comparator**, not against the local snapshot above. |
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

| Horizon | Target for an issue date |
| --- | --- |
| Daily-7 | Each individual day from 1 through 7 calendar days after issue. |
| Weekly-4 | The Sunday closing each of the next four full Monday–Sunday weeks. Week 1 starts on the first Monday **strictly after** issue, even if issue itself is a Monday. |
| Monthly-1 | The last calendar day of the following month. |

There are six saved checkpoints: one **LightGBM** and one **LSTM** for each of the three horizons. For the saved candidate, training used targets **before July 1, 2025**. The archived report identifies no separate development population or development scores for this candidate; unavailable training/development metrics should not be read as zero. The tree receives 21 values: 14 prior observed prices for the exact series, three counts of distinct archived DA article IDs over 7/14/30 days, and four timing fields (lead, days to target, latest report date, report age). The LSTM reads those 14 prices in sequence, repeating the seven context fields at each step. The two outputs are returned to pesos and averaged:

```text
hybrid price = 0.50 × LightGBM price + 0.50 × LSTM price
```

The historic feature construction used the publisher date plus one Manila day as an availability assumption and windows `[issue date − window, issue date)` (start included, issue date excluded). All series issued on the same date see the same article counts. These inputs are **not sentiment, article text, product-specific stories, or a guarantee of what was available in real time**. The frozen inventory contained 2,326 distinct article IDs with first-party DA URLs; an official URL does not establish which version was available on a past forecast date.

## Historical results

The historical price-plus-news predictions span **220,400** candidate keys. Exactly **213,404** had matching keys for the frozen price-only research comparator (96.83% of candidate keys, **not** 96.83% market coverage). Both arms were compared on the same matched keys and actual prices. This comparator is neither the site's local `calendar_lead_v2` snapshot nor a simple last-price benchmark.

| Horizon | Candidate / matched keys | Issue dates in 2026 | Matched target dates in 2026 |
| --- | ---: | --- | --- |
| Daily | 133,708 / 129,721 | Apr 1 – Nov 15 | Apr 2 – Nov 16 |
| Weekly | 71,200 / 68,791 | Apr 1 – Nov 8 | Apr 12 – Nov 15 |
| Monthly | 15,492 / 14,892 | Apr 1 – Sep 30 | May 31 – Oct 31 |

| Horizon | Model | MAE (₱) ↓ | RMSE (₱) ↓ | MAPE (%) ↓ | Within ₱5 (%) ↑ | Hits / matched |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| Daily | Price + DA news | 5.3769 | 12.0836 | 4.0439 | 75.2808 | 97,655 / 129,721 |
| Daily | Fixed price only | 5.3073 | 11.8606 | 5.8920 | 75.8713 | 98,421 / 129,721 |
| Weekly | Price + DA news | 14.4624 | 33.3666 | 8.4117 | 52.6871 | 36,244 / 68,791 |
| Weekly | Fixed price only | 13.0076 | 31.6759 | 9.3031 | 60.7303 | 41,777 / 68,791 |
| Monthly | Price + DA news | 21.7393 | 45.4091 | 13.0285 | 46.7902 | 6,968 / 14,892 |
| Monthly | Fixed price only | 20.7794 | 44.3585 | 13.8180 | 46.3403 | 6,901 / 14,892 |

For each matched key let `e` be the predicted price minus the actual price. **MAE** is the mean of absolute errors; **RMSE** is the square root of the mean squared error and penalizes large misses. Both are in pesos per recorded unit. **MAPE** is 100 times the mean of absolute error divided by absolute actual price, excluding zero actuals (none here). **Within ₱5** is the share with absolute error **at most** ₱5, including exact ₱5 misses. Rates are not probabilities attached to individual forecasts.

For example, the weekly news model was within ₱5 in **5,533 fewer cases** than the comparator despite lower MAPE. Monthly, it had 67 more hits but still worse average and squared peso errors. Percentage error and peso error answer different questions. Since training populations and configurations also differed, the comparison cannot isolate the effect of news alone.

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

**To reproduce the full table**, use the local research export at `artifacts/price_news_historical_results_20261202/` (relative to the research checkout, not included in a fresh GitHub clone). `REPORT.txt` records the study scope and training cutoff. `metrics.json` records the metrics and CSV checksums. Each `*_historical_predictions.csv` contains `actual`, `hybrid` and `baseline` already joined by exact series, issue date, target date, horizon and lead. A blank `baseline` means there is no matched comparator for that key, **not** a zero prediction. Verify the source checksums before comparing. The following read-only Python snippet recomputes each displayed measure from the three joined files; run it with the research checkout as the working directory.

```python
from csv import DictReader
from math import fsum, sqrt
from pathlib import Path

base = Path("artifacts/price_news_historical_results_20261202")
files = sorted(base.glob("*_historical_predictions.csv"))
if len(files) != 3:
    raise SystemExit("Expected the three frozen horizon CSVs in the research checkout.")
for path in files:
    with path.open(encoding="utf-8-sig", newline="") as f:
        paired = [(float(r["actual"]), float(r["hybrid"]), float(r["baseline"]))
                  for r in DictReader(f) if r["baseline"].strip()]
    for col, arm in ((1, "news hybrid"), (2, "fixed price only")):
        errors = [(abs(r[col] - r[0]), abs(r[0])) for r in paired]
        n = len(errors)
        pct = [e / a for e, a in errors if a != 0]
        hits = sum(e <= 5 for e, _ in errors)
        mae = fsum(e for e, _ in errors) / n
        rmse = sqrt(fsum(e * e for e, _ in errors) / n)
        mape = 100 * fsum(pct) / len(pct)
        print(path.stem, arm, f"MAE={mae:.4f} RMSE={rmse:.4f} MAPE={mape:.4f}%",
              f"within ₱5={100 * hits / n:.4f}% ({hits}/{n})")
```

No checkpoints, raw captures or per-record predictions are distributed here. See the [capture audit contract](./model_trainer/tools/PRICE_NEWS_CAPTURE_AUDIT.md) for what an offline timestamp or checksum can and cannot show.

## Before a new forecast

The inspected December 21 paired capture contained seven DA price-report PDFs and 32 saved articles across four listing pages, **not** 14 reviewed prices per series or verified model-ready news features. An unknown news window is **missing**, not a zero. Keep the current forecast path unchanged unless a new, independently reviewed prospective comparison establishes all of the following:

1. **Source readiness by issue time.** Verify exact NCR Average cells, series identity and report availability; require the 14 admissible prior observations and supported report age. Restrict news to official DA article versions. A general news feed, a DA index page, or a later revision is not evidence of an eligible article at the original cutoff.
2. **A fresh precommitted study.** Sign off on future Manila issue dates, identities, horizons, issue deadline, exact frozen models and scoring rules before seeing outcomes. Do not reuse the already-inspected period. For scale, 133 identities × 30 origins × (7 + 4 + 1) targets yields **47,880 scheduled slots**, not 47,880 verified observations.
3. **Honest evaluation.** Record missing, late and withheld slots in the full denominator; only score paired forecasts after target prices mature. Report both coverage and error against the fixed comparator. A technically reproducible run or lower MAPE alone is insufficient for promotion.
