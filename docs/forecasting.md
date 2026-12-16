# Sales forecasting

Market Insights supports monthly ARIMA, annual SARIMA and automatic model
selection. Select a 3-, 6- or 12-month forecast after uploading a CSV.

## Model policy

- ARIMA (1,1,1): minimum six consecutive months.
- SARIMA (1,1,1)(0,1,1,12): minimum 24 consecutive months. At least three
  years of observations is preferable. SARIMA is implemented using SARIMAX
  without external regressors.
- Automatic mode compares both models only when 30+ months are available,
  with at least 24 training months and two non-overlapping three-month
  validation windows. Lower RMSE ranks comparable candidates; MAE is also
  shown. The orders are fixed to limit serverless fit cost.
- Model convergence is checked. Unstable fits and limited validation history
  are disclosed. Automatic mode uses a labelled naive baseline if eligible
  statistical models cannot fit; that fallback has no prediction interval.
- The forecast uses quantity multiplied by unit price. Invalid numeric or
  dated records are excluded and reported. Missing months are not assumed
  to be zero. Prediction intervals and holdout metrics are not guarantees.

## Local tests

Install the repository dependencies, then run:

    python -m unittest discover -s tests -v

The tests inject a fresh random session secret and exercise the actual statistical models and Flask flows using
in-memory Supabase storage. No database credentials are needed for the tests.
The synthetic seasonal benchmark is illustrative; it is not a guarantee
that SARIMA outperforms ARIMA on real sales.

## Release

Before building this branch on Vercel, generate a cryptographically random
session secret (for example, run `python -c "import secrets; print(secrets.token_hex(32))"`
locally) and configure it as the **FLASK_SECRET_KEY** environment variable
for Preview in the Vercel project settings. Never commit the value. The app
fails closed without a secret of at least 32 characters. Existing
SUPABASE_URL and SUPABASE_KEY variables are still required.

Test on a Vercel preview before merging. Use a non-production Supabase
bucket/project for integration checks. Configure a separate random
FLASK_SECRET_KEY for Production before merging; rotating the session secret
invalidates old Flask sessions. Storage access restrictions need separate
security remediation before production.
