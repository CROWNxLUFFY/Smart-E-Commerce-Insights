# Phase 3 — Sales Explorer and reports

## Interview-ready explanation

I built a business intelligence layer on top of the validated e-commerce dataset. Users filter sales by inclusive dates and product, and the application recalculates transaction counts, distinct customers, net units and net sales. Pandas performs the filter, aggregation and period comparison; Plotly displays observed monthly values. Users can export the filtered descriptive report as a CSV, use their browser to print/save a report as PDF, or download a separate customer segmentation CSV. The ML models still use the full dataset so a narrow date selection does not accidentally destroy training history.

## Scope and behavior

- **Sales Explorer:** date inputs and a product dropdown; blank dates include all rows. Active dates exclude undated rows. The dropdown lists up to 200 products by row frequency for very large catalogs. The selections persist in the signed browser session as a product index and dates; changing the uploaded dataset resets them.
- **KPI:** net sales = sum(quantity × unit price); negative quantities (returns) reduce net units and sales. Counts represent transaction rows and distinct values, not orders. If price is absent, monthly values and top products use net quantity. Missing dates disable date filters.
- **Comparison:** both dates selected = immediately preceding equal-length inclusive window, subject to available history; no dates = latest observed month versus the immediately preceding calendar month. A prior positive net sales value is required. The formula is (current − previous) / previous × 100. Missing periods are not treated as zero; observed periods may be incomplete.
- **Visualization:** monthly values for up to 60 most recent observed months, top 10 products ranked by net sales or units. The complete selected rows are used for KPIs, not just chart rows.
- **Exports:** filtered CSV contains summary, comparison, recent monthly values, ranked products and filter scope. Print/Save PDF opens a printer-friendly HTML report; choose the browser's PDF destination. Segmentation export covers the full dataset (up to 3 MB output), not filtered sales. The dashboard displays the first 1,000 segment rows and supports exact customer-ID entry if there are over 1,000 customers.
- **Security:** CSRF protection, signed session object ownership, expiry check, shared request quotas, no-store for private reports, and formula-like string escaping for spreadsheet CSV exports. No user authentication, additional database schema, paid service or dependency.
- **Public sample report:** generated from the bundled 48-month synthetic CSV with `python scripts/generate_sample_report.py`. It is read-only, served as a static file, and doesn't query Supabase. A fresh landing page also no longer calls Supabase before a dataset is selected. Custom upload analysis still uses Supabase; free-project inactivity pausing is not eliminated.
- **Maintenance:** cleanup continues on active analytics requests (and the protected maintenance endpoint), not public landing/demo visits.

## Interview questions

- Why separate BI filters from the ML training data? Because BI is a descriptive slice; a date filter might leave SARIMA without sufficient seasonality history.
- Why CSV rather than an external reporting service? It is portable, inexpensive and easily opened in Excel or Power BI. Browser printing provides a lightweight PDF workflow.
- Why avoid treating missing monthly rows as zero? Missing data and zero sales are different observations; imputing zero can distort results.
- Why use a fixed top 10 and 60-month chart? Keep UI, response sizes and free-tier server resources predictable. The scope and limits are shown instead of pretending the report is a complete transaction export.
