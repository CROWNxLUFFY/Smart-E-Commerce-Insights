import io
import os
import pathlib
import secrets
import sys
import unittest
from unittest.mock import patch

import numpy as np
import pandas as pd

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from forecasting import generate_forecast, monthly_sales, normalize_settings


def seasonal_data(months):
    dates = pd.date_range("2020-01-01", periods=months, freq="MS")
    rng = np.random.default_rng(42)
    sales = 10000 + np.arange(months) * 200 + 2200 * np.sin(np.arange(months) * np.pi / 6) + rng.normal(0, 200, months)
    return pd.DataFrame({"CustomerID": [f"C{i%5}" for i in range(months)],
                         "Product": "Product A", "Quantity": 1,
                         "Price": sales, "Date": dates})


class ForecastTests(unittest.TestCase):
    def test_manual_arima(self):
        result = generate_forecast(seasonal_data(18), "Date", "Quantity", "Price", "arima", 3)
        self.assertEqual(result["model"], "ARIMA", result)
        self.assertEqual(result["horizon"], 3)
        self.assertIn("95% prediction interval", result["chart"])
        self.assertEqual(result["scores"][0]["observations"], 6)

    def test_automatic_selection(self):
        result = generate_forecast(seasonal_data(48), "Date", "Quantity", "Price", "auto", 12)
        self.assertEqual({s["model"] for s in result["scores"]}, {"ARIMA", "SARIMA", "Naive baseline", "Seasonal naive"}, result["notes"])
        self.assertEqual(result["model"], result["scores"][0]["model"], result["notes"])
        self.assertEqual(result["horizon"], 12)
        self.assertTrue(all(s["observations"] == 6 for s in result["scores"]))
        print("MODEL COMPARISON", result["model"], result["scores"])

    def test_baselines_and_matched_windows(self):
        data = seasonal_data(27)
        res = generate_forecast(data, "Date", "Quantity", "Price", "sarima")
        self.assertTrue(all(s["observations"] == 3 for s in res["scores"]))
        res = generate_forecast(data, "Date", "Quantity", "Price", "seasonal_naive", 12)
        self.assertEqual(res["model"], "Seasonal naive")
        self.assertNotIn("95% prediction interval", res["chart"])

    def test_baseline_can_beat_statistical_model(self):
        from forecasting import _baseline
        series = pd.Series(np.arange(1,13))
        self.assertEqual(list(_baseline(series,"seasonal_naive",15)), list(range(1,13))+[1,2,3])
        self.assertEqual(list(_baseline(series,"naive",3)), [12,12,12])

    def test_sarima_manual(self):
        result = generate_forecast(seasonal_data(48), "Date", "Quantity", "Price", "sarima", 6)
        self.assertEqual(result["model"], "SARIMA", result["notes"])
        self.assertTrue(result["chart"])

    def test_short_history(self):
        res = generate_forecast(seasonal_data(5), "Date", "Quantity", "Price")
        self.assertIsNone(res["chart"])
        self.assertIn("6 consecutive months", res["message"])
        res = generate_forecast(seasonal_data(18), "Date", "Quantity", "Price", "sarima")
        self.assertIsNone(res["chart"])
        self.assertIn("24 consecutive months", res["message"])

    def test_missing_period_and_price(self):
        d = seasonal_data(18).drop(index=4)
        self.assertIn("missing months", generate_forecast(d, "Date", "Quantity", "Price")["message"])
        self.assertIn("unit-price column", generate_forecast(d, "Date", "Quantity", None)["message"])

    def test_sales_calc(self):
        d = pd.DataFrame({"Date":["2024-01-01","2024-01-20"], "Quantity":[2,3], "Price":[10,20]})
        series, _ = monthly_sales(d, "Date", "Quantity", "Price")
        self.assertEqual(series.iloc[0], 80)

    def test_settings(self):
        self.assertEqual(normalize_settings("bad", "999"), ("auto", 6))

    def test_fallback(self):
        with patch("forecasting._fit", side_effect=ValueError("failed")):
            r = generate_forecast(seasonal_data(12), "Date", "Quantity", "Price")
        self.assertEqual(r["model"], "Naive baseline")
        self.assertNotIn("95% prediction interval", r["chart"])


class FakeBucket:
    def __init__(self):
        self.data = {}
    def upload(self, name, body, opts):
        self.data[name] = body
    def download(self, name):
        return self.data[name]
    def from_(self, name):
        return self
    def get_bucket(self, name):
        from types import SimpleNamespace
        return SimpleNamespace(public=False)


class FlaskTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from types import SimpleNamespace
        cls.bucket = FakeBucket()
        with patch.dict(os.environ, {"FLASK_SECRET_KEY": secrets.token_hex(32)}), patch(
            "supabase.create_client", return_value=SimpleNamespace(storage=cls.bucket)
        ):
            import app
        cls.storage_patch = patch.object(app, "supabase", SimpleNamespace(storage=cls.bucket))
        cls.storage_patch.start()
        cls.addClassCleanup(cls.storage_patch.stop)
        for name, options in [("quota", {"return_value": (True,60)}), ("register", {}), ("active", {"return_value": True}), ("run_cleanup", {})]:
            helper = patch.object(app, name, **options)
            helper.start()
            cls.addClassCleanup(helper.stop)
        app.app.config.update(TESTING=True)
        cls.app = app.app

    def csrf(self, client):
        client.get("/")
        with client.session_transaction() as sess:
            return sess["csrf_token"]

    def test_full_user_flow(self):
        with self.app.test_client() as client:
            resp = client.get("/")
            self.assertEqual(resp.status_code, 200)
            token = self.csrf(client)
            csv = seasonal_data(36).to_csv(index=False).encode()
            resp = client.post("/", data={"csv_file":(io.BytesIO(csv), "seasonal.csv"),"csrf_token":token}, follow_redirects=True)
            self.assertEqual(resp.status_code, 200)
            self.assertIn(b"Update Forecast", resp.data)
            self.assertIn(b"Forecast duration", resp.data)
            self.assertIn(b"Historical model validation", resp.data)
            self.assertIn(b"AI Customer Segmentation", resp.data)
            self.assertIn(b"Business Insights", resp.data)
            self.assertIn(b"Silhouette", resp.data)
            self.assertIn(b"Recommendation validation", resp.data)
            resp = client.post("/", data={"forecast_action":"1","forecast_model":"sarima","forecast_horizon":"3","csrf_token":token})
            self.assertEqual(resp.status_code, 200)
            self.assertIn("SARIMA · 3 months".encode(), resp.data)
            self.assertIn(b"AI Customer Segmentation", resp.data)
            resp = client.post("/", data={"selected_customer":"C1","forecast_model":"arima","forecast_horizon":"6","csrf_token":token})
            self.assertEqual(resp.status_code, 200)
            self.assertIn(b"Selected Customer", resp.data)
            self.assertIn("ARIMA · 6 months".encode(), resp.data)

    def test_missing_price(self):
        with self.app.test_client() as client:
            token = self.csrf(client)
            data = seasonal_data(12).drop(columns="Price").to_csv(index=False).encode()
            resp = client.post("/", data={"csv_file":(io.BytesIO(data),"missing.csv"),"csrf_token":token}, follow_redirects=True)
            self.assertEqual(resp.status_code, 200)
            self.assertIn(b"Price Column Missing", resp.data)
            self.assertIn(b"Forecasting requires a date, quantity and unit-price column.", resp.data)
            resp = client.post("/", data={"forecast_action":"1","forecast_model":"auto","csrf_token":token})
            self.assertEqual(resp.status_code, 200)
            self.assertIn(b"Forecasting requires", resp.data)


if __name__ == "__main__":
    unittest.main(verbosity=2)
