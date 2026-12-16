"""Reproduce local dashboard timing using synthetic data and mocked Supabase."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import statistics
import sys
from time import perf_counter
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from analytics import parse_csv, recommend_products  # noqa: E402
from intelligence import recommendation_evaluation  # noqa: E402


def run(repeats):
    content = (ROOT / "static/datasets/market_insights_sample_48_months.csv").read_bytes()
    data, *_ = parse_csv(content)
    results = {c: recommend_products(data, c) for c in sorted(data.CustomerID.unique())}
    validation = recommendation_evaluation(data)
    checksum = hashlib.sha256(json.dumps([results, validation], sort_keys=True).encode()).hexdigest()
    bucket = SimpleNamespace(from_=lambda _: SimpleNamespace(download=lambda _: content))
    fake = SimpleNamespace(storage=bucket)
    # This process-only test configuration never accesses a live service.
    with patch.dict(os.environ, {"FLASK_SECRET_KEY": "benchmark-only-" + "x"*48, "VERCEL": ""}), \
         patch("supabase.create_client", return_value=fake):
        import app
    times = []
    with patch.object(app, "supabase", fake), patch.object(app, "quota", return_value=(True, 60)), \
         patch.object(app, "active", return_value=True), patch.object(app, "run_cleanup"):
        app.app.config.update(TESTING=True, SESSION_COOKIE_SECURE=False)
        with app.app.test_client() as client:
            client.get("/")
            with client.session_transaction() as sess:
                token = sess["csrf_token"]
                sess["csv_file"] = "managed/00000000-0000-0000-0000-000000000001.csv"
                sess["dataset_name"] = "benchmark.csv"
            start = perf_counter()
            assert client.get("/").status_code == 200
            initial_ms = (perf_counter() - start) * 1000
            for i in range(repeats):
                start = perf_counter()
                response = client.post("/", data={"csrf_token": token, "action": "bi_filter",
                    "bi_start": "2024-01-01", "bi_end": "2024-12-28", "bi_product": str(i % 10)})
                assert response.status_code == 200
                times.append((perf_counter() - start) * 1000)
    return {"dataset_rows": len(data), "recommendation_checksum": checksum,
            "basket_validation": validation, "initial_dashboard_ms": round(initial_ms, 1),
            "median_warm_filter_ms": round(statistics.median(times), 1),
            "warm_filter_runs": repeats}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runs", type=int, default=8)
    args = parser.parse_args()
    if not 1 <= args.runs <= 100:
        parser.error("--runs must be between 1 and 100")
    print(json.dumps(run(args.runs), indent=2))
