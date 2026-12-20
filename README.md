# FOODCAST

FOODCAST is a thesis research project and web app for tracking and forecasting retail food prices in the Philippines. It helps readers compare recent prices with saved daily, weekly, and monthly forecasts and see the historical evaluation behind those forecasts.

The pipeline collects market price reports, prepares dated observations, and uses LightGBM and LSTM models to produce forecasts. News collection supports market context and research into whether news improves forecasts; it does not imply that the live forecasts use news or that news improves accuracy. Forecasts are point estimates, not guarantees. Historical validation scores are not probabilities for individual predictions.

## Where to start

| Directory | What it contains |
| --- | --- |
| [`foodcast/`](foodcast/) | Next.js and TypeScript dashboard, API routes, and frontend tests. |
| [`scraper/`](scraper/) | Python scripts for market price and news collection. |
| [`model_trainer/`](model_trainer/) | Python forecasting, evaluation, and model pipeline. See the [model trainer guide](model_trainer/README.md) and [frozen holdout scorer](model_trainer/evaluation/README.md). |
| [`supabase/`](supabase/) | Database migrations and Edge Functions for serving dashboard data. |
| [`audits/`](audits/) | Research checks and evaluation evidence. |
| [`.github/workflows/`](.github/workflows/) | CI and separate data-pipeline workflows. |

## Local development

Start with the frontend. The repository's [validation workflow](.github/workflows/validate.yml) uses Node.js 22.19.0 and pnpm 10. From the repository root:

```sh
cd foodcast
pnpm install --frozen-lockfile
pnpm exec tsc --noEmit --incremental false
```

To run the dashboard, use `pnpm dev` from `foodcast/`. The development script loads the repository-root `.env`; use approved development settings for features that read hosted data. Never commit credentials or point local tests at production. The Python pipeline uses Python 3.11; see the model trainer guide for dependencies and setup.

## Contributing

- Make focused changes on a separate branch and review the diff in a pull request. In the PR, list what you verified locally and what still needs validation.
- Start with type checks and targeted offline tests. The full Python suite includes tests that fit small models on synthetic data; coordinate before triggering the full workflow when a fit budget is in effect.
- Keep scraping, training, forecast publication, and deployment separate from routine code verification. Changing a model or showing a lower error on a reused evaluation set is not evidence that a candidate is ready for production.
