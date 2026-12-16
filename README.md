# Market Insights AI

**Smart E-Commerce Insights** is a low-code analytics application for exploring transactional sales data. It combines business intelligence, explainable customer segmentation, product recommendations and time-series forecasting in a single dashboard.

Developed by **ANV Abhijit** as a Computer Science (Data Science) graduation project. The application is intentionally designed to be understandable, reproducible and demonstrable without a login or paid AI API.

## What the application does

| Module | Technique | Result |
| --- | --- | --- |
| Data quality | Pandas validation and column matching | Detected fields, blank cells, exact duplicate rows, invalid dates and return counts |
| Sales Explorer | Pandas filters and aggregation, Plotly | Revenue, units, customers, monthly trends, top products and period comparisons |
| Customer segmentation | RFM, StandardScaler, K-Means, Silhouette Score | Relative customer tiers and transparent cluster evaluation |
| Recommendations | Apriori, association-rule support, confidence and lift | Ranked unseen products; labeled related/popularity fallbacks; held-out Hit@5 |
| Sales forecasting | ARIMA, annual SARIMA and naive baselines | 3-, 6- or 12-month forecasts, historical MAE/RMSE and prediction intervals where supported |
| Business insights | Descriptive statistics, IQR | Historical customer value, repeat purchasing, inactivity and unusual monthly sales |
| Reporting | CSV and print-friendly HTML | Filtered sales report, full segmentation export and browser Save as PDF |

The analysis is based on the uploaded dataset, not an external generative AI model. Sales Explorer filters affect descriptive analytics and their exports, never the history used for ML models.

## Quick demo

1. Open the [live project](https://smart-e-commerce-insights.vercel.app/) (the main production deployment).
2. In the upgraded dashboard, expand **Sample datasets** to download one of the bundled synthetic CSV files:
   - [12-month quick demo](static/datasets/market_insights_sample_12_months.csv) — 891 rows.
   - [48-month seasonal demo](static/datasets/market_insights_sample_48_months.csv) — 3,564 rows. Recommended for SARIMA.
3. Upload the CSV, review Data Quality, and explore the dashboard.
4. Apply Sales Explorer filters or try the model and forecast-horizon selectors. Exports can be opened in Excel, Power BI or another spreadsheet tool.

[Read-only example report](static/datasets/sample-report.html) is generated from the synthetic seasonal dataset; when served with the app it does not require a database query. The live URL serves the most recent successfully released production deployment.

## Architecture

```mermaid
flowchart TD
    U["Browser · HTML/CSS/JS"] --> F["Flask · Vercel Python function"]
    F --> V["Validate CSV and detect columns"]
    V --> S[("Supabase private Storage")]
    F --> R[("Supabase dataset registry and rate limits")]
    S --> D["Validated pandas data"]
    R -. "Check active dataset and quota" .-> D
    D --> Q["Data quality profile"]
    D --> E["Sales Explorer"]
    D --> K["RFM / K-Means"]
    D --> A["Apriori recommendations"]
    D --> T["ARIMA / SARIMA"]
    D --> B["Business insights"]
    K --> C["Bounded warm-worker result cache"]
    A --> C
    T --> C
    Q --> U
    E --> U
    C --> U
    B --> U
    E --> X["Filtered CSV · Print / PDF"]
    K --> Y["Segmentation CSV"]
```

**Stack:** Flask, Jinja2, Bootstrap, Plotly, Pandas, NumPy, scikit-learn, mlxtend, statsmodels, Supabase and Vercel. GitHub Actions runs automated tests.

## Dataset format

| Field | Required | Example | Notes |
| --- | --- | --- | --- |
| CustomerID | Yes | C001 | Identifiers are preserved as text, including leading zeros. |
| Product | Yes | Keyboard | Product name, ID or SKU. |
| Quantity | Yes | 2 | Finite number; negative quantities represent returns. |
| Price | For revenue/forecasting | 1500.00 | Non-negative unit price, not total order value. Use one currency. |
| Date | For time-based analytics | 2024-01-15 | Use consistent, preferably ISO-formatted dates. |

```csv
CustomerID,Product,Quantity,Price,Date
C001,Keyboard,2,1500.00,2024-01-15
C002,Mouse,1,800.00,2024-01-16
C001,Keyboard,-1,1500.00,2024-01-20
```

Common aliases such as `customer_id`, `product_name`, `qty`, `unit_price` and `order_date` are automatically recognized. Standardize ambiguous headers before upload. Maximum **3 MB, 50,000 rows, 100 columns**. Missing or invalid required identifiers and numeric values cause actionable validation errors. Exact duplicates are flagged, not automatically deleted. Missing/invalid dates are excluded from time-based summaries; RFM falls back to available purchase features when its requirements are not met. Sales counts refer to transaction rows, not unique orders.

Forecasting requires at least six consecutive months; annual SARIMA requires at least 24, and automatic comparison at least 30 for annual seasonality. Missing months are not assumed to be zero.

## Run locally

Use Python 3.12. Clone the repository and use the feature branch while evaluating the upgrade.

```bash
git clone https://github.com/CROWNxLUFFY/Smart-E-Commerce-Insights.git
cd Smart-E-Commerce-Insights
git checkout feature/advanced-sales-forecasting
python -m venv .venv
```

Activate the virtual environment: Windows PowerShell ` .\.venv\Scripts\Activate.ps1 ` or macOS/Linux `source .venv/bin/activate`.

```bash
python -m pip install -r requirements.txt
```

Configure a dedicated development Supabase project with a **private** `datasets` bucket and apply the versioned [SQL migration](supabase/migrations/202612160001_phase1_reliability.sql). Set these environment variables in your shell or hosting configuration; never commit their actual values:

| Variable | Purpose |
| --- | --- |
| SUPABASE_URL | Development Supabase project URL |
| SUPABASE_KEY | Server-only secret key with Storage and registry access |
| FLASK_SECRET_KEY | Long random session-signing secret (at least 32 characters) |
| CRON_SECRET | Separate maintenance authorization secret (at least 32 characters); required for production scheduled cleanup |
| MI_SUPABASE_URL / MI_SUPABASE_KEY | Dedicated production URL and server-only secret; separate from legacy configuration |
| DATASET_BUCKET | Production private bucket; defaults to datasets only in preview/local development |

Generate a random Flask key locally with `python -c "import secrets; print(secrets.token_hex(32))"`. Set it as an environment variable (not in source code). On PowerShell use `$env:VARIABLE_NAME = "value"`; on Bash use `export VARIABLE_NAME="value"`.

Run:

```bash
python app.py
```

Open http://127.0.0.1:5000/. Automated tests use mocked Supabase clients, so they do not require real credentials:

```bash
python -m unittest discover -s tests -v
node --check static/js/script.js
```

Optional synthetic local benchmark: `python scripts/benchmark_dashboard.py`.

## Project structure

```text
app.py                 Flask routes, dataset lifecycle, response security
analytics.py           CSV validation and association rules
data_quality.py        Transparent data-quality diagnostics
intelligence.py        RFM clustering, recommendation evaluation and insights
forecasting.py         ARIMA/SARIMA, baselines and backtesting
reporting.py           Sales filters, charts and CSV exports
reliability.py         Request quotas, cache and storage lifecycle
templates/             Dashboard and printable report
static/                CSS, JavaScript and bundled synthetic data
supabase/migrations/   Versioned database migration
tests/                 Automated regression tests
docs/                  Technical and interview notes
.github/workflows/     Continuous integration
```

## Deployment and limitations

Vercel's preview environment uses a separate Supabase project. Follow the [release checklist](docs/phase5-release-and-interview.md) before promoting the upgraded app; production uses a dedicated private bucket, separate from legacy public storage. The demo uses no authentication accounts or paid service. Actual uploads require an active Supabase project and are private, session-owned and subject to expiration, quotas and validation. New data expires after 24 hours; deletion is best-effort through active visits and the authenticated daily production cleanup schedule. Free-tier quotas and inactivity pausing still apply. Never upload sensitive or real customer information to the public demonstration.

Forecast metrics and basket reconstruction are historical validation, not guaranteed future accuracy. Segment tiers, anomaly flags and inactivity measures are descriptive and not customer lifetime value/churn prediction. Results depend on dataset quality and representativeness.

## Technical notes

- [Security and reliability](docs/phase1-reliability.md)
- [Forecasting methods](docs/forecasting.md)
- [ML and interview guide](docs/phase2-interview-guide.md)
- [Business intelligence and reporting](docs/phase3-bi-dashboard.md)
- [Performance and quality improvements](docs/phase4-polish.md)
- [Synthetic sample datasets](docs/sample-datasets.md)
- [Release checklist and interview guide](docs/phase5-release-and-interview.md)
