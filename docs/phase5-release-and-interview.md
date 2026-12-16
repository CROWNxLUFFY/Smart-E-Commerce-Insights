# Release checklist and interview quick guide

## Release safety
- Keep production and preview on different Supabase projects. The production
  app uses a new **private** `market-insights-managed` bucket. It never falls back
  to the original public `datasets` bucket. Leave historical files untouched.
- In the production Supabase project, create the new private bucket through the
  Storage dashboard (no public access policies). Apply the versioned SQL
  migration; verify the registry/rate-limit tables use RLS with only service-role
  access and that the RPC executes only as service role.
- In Vercel Production only, configure `MI_SUPABASE_URL`, `MI_SUPABASE_KEY`
  (the production project's server-only secret key, not a publishable key),
  `DATASET_BUCKET` (`market-insights-managed`), `FLASK_SECRET_KEY` and
  `CRON_SECRET`. Do not overwrite legacy credentials. Preview continues to use
  `SUPABASE_URL`, `SUPABASE_KEY`, and its own Flask secret. Production startup
  fails if new settings are absent or fall back to the legacy bucket.
- Upload checks that the actual bucket is private before storing data.
  Do not add public/anon access policies to the new bucket.
- The production cron invokes the authenticated maintenance route daily at
  03:00 UTC (08:30 IST). Cleanup is bounded and best-effort; expired datasets
  cannot be accessed via the app after 24 hours, but bytes might remain until
  successful cleanup. The free Supabase plan may pause with inactivity; the
  public read-only sample report does not require a database call.
- Preserve the existing production deployment and Git commit as rollback
  points. Check CI, preview health, sample download/report, upload, customer
  segmentation, recommendation, SARIMA, filters/export, clear, and errors
  before merging. Smoke-test the same flows on the upgraded production site.
  If health or essential flows fail, restore the last working deployment and
  repair the branch; don't delete old storage or rewrite Git history.
- Review the original legacy public bucket separately after successful release.
  It is **not** protected by the new app controls. Do not upload sensitive data
  into this public demo or remove existing objects without owner approval.

## Interview pitch (under one minute)

I built Market Insights as a low-code e-commerce analytics platform. A user uploads
a transaction CSV and the Flask backend validates and maps the columns, then
produces sales KPIs and a filterable dashboard. I use RFM-style behavioral features
and K-Means to segment customers, association rules to recommend complementary
products, and ARIMA/SARIMA with historical backtesting and simple baseline models
to forecast monthly sales. The frontend uses HTML, CSS, JavaScript and Plotly.
I deployed it on Vercel with Supabase for temporary private dataset storage.
I used data quality checks, automated tests, rate limiting, separate preview and
production environments, and short-lived dataset sessions for reliability.
It is a public portfolio demo rather than a multi-user production SaaS.

## Questions to prepare
| Question | Short answer |
|---|---|
| Why SARIMA instead of always using ARIMA? | ARIMA captures non-seasonal time-series patterns; SARIMA adds seasonal components. Compare both against naive baselines on a held-out period. |
| What is backtesting? | Fit using earlier observations, predict a later known period, compare actual versus predicted sales. Avoid using future observations during fitting. |
| Why RFM and K-Means? | Recency, frequency and monetary behavior describe customers; standardized features make distances more comparable. Silhouette and cluster size help interpret results. |
| How do recommendations work? | Association rules use product co-occurrence, with support, confidence and lift; seen products are excluded. Recommendation validation is historical, not guaranteed live relevance. |
| Why no login? | It's an accessible demo; a signed session associates a visitor with a temporary private dataset. This is not a full identity/access-management solution. |
| What's the database used for? | Supabase Storage temporarily holds uploaded CSV bytes; PostgreSQL registry tracks expiration and implements shared rate limits. |
| Why separate preview and production? | Validate changes without affecting the live site or mixing experimental uploads with production data. |
| What's one limitation? | Sparse or poor-quality data limits forecasting and recommendations; free hosting quotas and inactivity pauses apply. |
