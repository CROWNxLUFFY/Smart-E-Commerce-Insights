# Sample datasets

Two public, entirely synthetic demonstration CSVs are bundled in the repository under `static/datasets/`. No personal data, real sales, passwords or database keys are included.

| File | Rows | History | Use |
|---|---:|---|---|
| market_insights_sample_12_months.csv | 891 | January–December 2024 | Fast trial of customer segmentation, recommendations and ARIMA |
| market_insights_sample_48_months.csv | 3,564 | January 2021–December 2024 | All analytics and annual SARIMA/model comparison |

Both have 40 fictitious customer IDs, 10 products and five columns: CustomerID, Product, Quantity, Price, Date. The quick demo is the last 12 months of the larger demo. The data intentionally contain patterns suitable for showcasing analytics and should not be used as evidence of real-world model accuracy.

Visitors can open the Sample datasets dropdown beside the upload form, download either CSV, then upload it for analysis. The files are served directly by the application and do not use Supabase. Running an uploaded CSV still requires active Supabase storage and request protection. No extra service, account, or database schema is introduced.
