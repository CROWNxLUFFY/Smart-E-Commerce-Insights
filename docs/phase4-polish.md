# Phase 4 — performance, data quality and UX

## Why these changes

A professional data application should expose problems in its input, avoid repeating costly model work, and explain exactly what its outputs mean. These updates preserve the Phase 2 modeling and Phase 3 report semantics.

### Data quality

- Every accepted upload reports source-column count, detected standard fields, blank values in mapped fields, additional exactly duplicated CSV rows, missing and nonblank invalid dates, negative quantities (returns) and zero-quantity rows.
- Required customer/product identifiers and numeric quantity/price checks remain strict. Ambiguous malformed rows that lead pandas to infer an index are rejected. Optional missing Price/Date columns remain supported with limitations.
- Repeated rows are retained: without a trusted unique transaction identifier, apparently identical rows can still be different purchases. There is no artificial data-quality score or automatic imputation.
- Diagnostics describe the whole dataset rather than the current BI filter.

### Performance

- Recommendation validation prepares one common held-out training basket index and mines frequent pairs **once**, then ranks for each held-out customer. The original ranking thresholds, candidate limits, support, confidence, lift and popularity baseline remain unchanged. Set membership avoids quadratic list searches in large catalogs.
- The warm-worker analytics cache reuses full-history segmentation HTML (first 1,000 rows), metadata, descriptive insights, diagnostic summaries, selected-customer recommendation outputs, validation and forecasts. It retains no raw CSV or DataFrame. Cache keys include originating storage object, SHA-256 content fingerprint and analysis parameters. The existing five-minute TTL, eight-entry limit and 4 MiB estimated representation budget remain shared across results.
- Every active request checks authoritative expiry and downloads/validates the stored file before using cached results. An expired, removed or unavailable file cannot serve a cached report. Deleting/replacing a dataset invalidates the local result cache. Different dataset objects cannot reuse each other's results. Cold workers still compute; this is not persistent caching or a guaranteed response-time SLA.
- The browser loads the Plotly JavaScript bundle only once on chart pages, at the version required by the pinned Python library, not on the landing page. Purchased-product previews are capped at 200 entries; total is shown, ranking still uses all candidate data subject to documented model limits.

### UX and accessibility

- Sticky navigation, a collapsed menu below the desktop breakpoint, native fragment anchors and retained post-submit section links.
- More explicit full-dataset scope, responsive filters, data-quality panel and accessible export status.
- Selected customer persists as a numeric index in the signed session; an unknown exact ID is reported instead of silently selecting a different customer.
- CSV download buttons use same-origin fetch, verify a successful CSV response, and prepare a browser download while keeping the current dashboard on screen. Native POST attachment fallback still works without JavaScript. The printer-friendly report remains a browser Print / Save PDF workflow.

### Test strategy

Unit tests cover missing/invalid fields, exact duplicates, legitimate returns, prepared recommendation ranking, cached result reuse and content changes, session ownership/expiry, client selection, chart asset loading and report exports. Run `python -m unittest discover -s tests -v`; GitHub Actions separately checks JavaScript syntax and reproducibility of the sample report. Local benchmark times exclude Supabase network latency and Vercel cold-start time; evaluate deployment performance separately.

### Measured local benchmark

Using the 3,564-row seasonal synthetic sample, the same pinned dependencies, mocked Supabase and eight warm filter POST requests (one CPU thread for NumPy/OpenMP):

| Metric | Phase 3 | Phase 4 |
| --- | ---: | ---: |
| Initial dashboard | 620.8 ms | 531.4 ms |
| Median warm filter request | 70.4 ms | 29.0 ms |
| Held-out association Hit@5 | 12/12 | 12/12 |
| Held-out popularity Hit@5 | 4/12 | 4/12 |

All 40 customers' ranked outputs, including confidence, lift and fallback labels, matched the previous implementation (same SHA-256 of sorted JSON output). The small synthetic sample is not representative of production accuracy or hosting speed. To rerun the Phase 4 measurement locally: `python scripts/benchmark_dashboard.py`.

### In interviews

- Why not remove every duplicate? There may be multiple identical order lines. Flag first; deduplicate only with a reliable business key.
- Why cache derived results? Filters shouldn't retrain full-history models. Bounded, short-lived caching lowers repeated work while authoritative expiry and dataset-specific keys protect isolation.
- Why mine recommendation rules once? The held-out training baskets are identical across evaluated customers; only the customer and ranking change.
- Why not claim 100% accuracy? Historical validation, sparse data and seasonality affect generalization. The project shows transparent metrics and fallbacks.

No new database migration, paid API, login or new ML dependency was added in Phase 4.
