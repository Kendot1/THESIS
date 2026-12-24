# FOODCAST

FOODCAST is a thesis project for exploring **retail commodity prices in the Philippine National Capital Region (NCR)**. It brings together Department of Agriculture (DA) market reports, a bilingual market dashboard, and research on forecasting the price of a specific commodity on a future date.

**Does the forecast use news?** The saved research model does: it combines past prices with counts of official DA articles. The reviewed local snapshot does not: its price-only pipeline explicitly disables news. Seeing a story on the website does not mean it influenced a forecast. See the [price-and-news model guide](./PRICE_NEWS_MODEL.md) for the historical comparison, feature definitions, and reproduction steps.

## Follow one price from source to screen

1. **Collect the source.** The [DA price-monitoring page](https://www.da.gov.ph/price-monitoring/) links to dated price reports. The [DA news archive](https://www.da.gov.ph/category/news/) is the first-party research source for article counts. Keep the report or article version and the time it was obtained; a publication date alone does not tell us what was available at forecast time.
2. **Identify the observation.** A price belongs to an exact category, commodity, variant, origin and unit. Use the right row and the **NCR Average** column. For example, one Local Round Scad row in the December 18, 2026 report has an average of ₱298.78 and a prevailing price of ₱300.00. Reading the neighboring column would change the target while still producing a plausible number. A downloaded PDF is evidence, not a model-ready price.
3. **Make a dated forecast outside the web request.** Each forecast has an issue date (when the prediction was made) and a target date (the day whose price it predicts). The local price-only snapshot and the archived price-plus-news experiment are different paths. The latter has six saved models, not a live training job triggered by a page view.
4. **Serve prices, news and forecasts separately.** In the local design, visitors can search in English or Filipino, inspect a commodity, open market locations and browse news. The local forecast API reads saved forecasts. A missing forecast for an exact variant is not permission to show another variant or use a different issue date. Missing data should look different from a real zero.

## Which implementation is this?

| Component | What it does |
| --- | --- |
| Web app | A Next.js application in [`foodcast/`](./foodcast/README.md). The updated **local working frontend** is the design reference. It is not assumed to match whichever version is online. |
| Local snapshot | The inspected local workflow runs `prospective_snapshot_cli` with `use_news=False` and loads `calendar_lead_v2`. Its local `/api/forecast/latest` route reads saved outputs. News displayed by the separate news route is not a numeric input to that snapshot. These local pieces need not be present in a fresh clone. |
| Archived price-plus-news study | A LightGBM tree ensemble and an LSTM neural network make separate predictions for each forecast horizon. Their average is evaluated against a **fixed historical price-only comparator**, not against the local snapshot above. |
| Repository trainer | [`model_trainer/README.md`](./model_trainer/README.md) documents a separate trainer and its own evaluation and promotion rules. Do not use its scores or ensemble settings to describe the archived article-count experiment. |

## Start here

- **Explore the interface:** follow the [frontend development guide](./foodcast/README.md). With the project's declared dependencies and development configuration available, run `npm run dev` from `foodcast/` and open `http://localhost:3000`. A frontend-only checkout does not include the private research archive. Do not commit credentials or captured data.
- **Understand the thesis result:** read [PRICE_NEWS_MODEL.md](./PRICE_NEWS_MODEL.md). On matched historical cases the news candidate lowered percentage error but increased average error in pesos at every horizon. The evidence does not support replacing the incumbent.
- **Repeat an offline check:** use the [saved-checkpoint replay](./model_trainer/tools/PRICE_NEWS_REPLAY.md) or [paired DA capture audit](./model_trainer/tools/PRICE_NEWS_CAPTURE_AUDIT.md). Neither command trains or promotes a model. Both guides also provide synthetic tests for a checkout without private data.

This is a description of the inspected code and archived evidence, not a claim about the live deployment. The local design can move forward independently of a new forecasting study.
