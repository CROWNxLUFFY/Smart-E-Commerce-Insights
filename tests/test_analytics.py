import io
import os
import pathlib
import secrets
import sys
import unittest
from unittest.mock import patch, MagicMock
from types import SimpleNamespace

import pandas as pd

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from analytics import DataValidationError, parse_csv, recommend_products, segment_customers, MAX_FILE_BYTES


def sample():
    rows = [("001", "Keyboard", 1, 100, "2024-01-01")]
    for c in range(2, 11):
        rows += [(str(c), "Keyboard", 1, 100, "2024-01-01"),
                 (str(c), "Mouse", 1, 50, "2024-01-01")]
    rows += [("11", "Monitor", 2, 300, "2024-01-01")]
    return pd.DataFrame(rows, columns=["CustomerID", "Product", "Quantity", "Price", "Date"])


class AnalyticsTests(unittest.TestCase):
    def test_ranked_association(self):
        purchased, recs, message = recommend_products(sample(), "001")
        self.assertEqual(purchased, ["Keyboard"])
        self.assertEqual(recs[0]["product"], "Mouse")
        self.assertEqual(recs[0]["method"], "Association rule")
        self.assertAlmostEqual(recs[0]["confidence"], .9)
        self.assertIsNone(message)
        self.assertNotIn("Keyboard", [x["product"] for x in recs])

    def test_popular_fallback(self):
        _, recs, _ = recommend_products(sample(), "11")
        self.assertTrue(recs)
        self.assertEqual(recs[0]["method"], "Popular product")
        self.assertIsNone(recs[0]["confidence"])

    def test_all_catalog_no_fake_recommendation(self):
        frame = pd.DataFrame({"CustomerID":["a","a"],"Product":["x","y"],"Quantity":[1,1]})
        purchased, recs, message = recommend_products(frame,"a")
        self.assertEqual(purchased, ["x","y"])
        self.assertEqual(recs, [])
        self.assertIn("every product",message)

    def test_low_evidence_label(self):
        frame = pd.DataFrame({"CustomerID":["a","b","b","c","c","d"],"Product":["x","x","y","x","z","z"],"Quantity":[1]*6})
        _, recs, _ = recommend_products(frame,"a")
        self.assertEqual(recs[0]["tier"],1)
        self.assertIn("limited evidence", recs[0]["method"])

    def test_returned_item_is_not_positive_purchase(self):
        frame = pd.DataFrame({"CustomerID":["a","a","b"],"Product":["x","x","y"],"Quantity":[1,-1,1]})
        purchased, recs, _ = recommend_products(frame,"a")
        self.assertEqual(purchased, [])
        self.assertEqual(recs[0]["product"],"y")

    def test_column_detection_and_ids(self):
        frame, _, mapping, _ = parse_csv(b"customer_id,product_name,qty,Unit Price,Order Date\n001,Mouse,2,100,2024-01-01\n")
        self.assertEqual(frame["CustomerID"].iloc[0],"001")
        self.assertEqual(mapping["Price"],"Unit Price")

    def test_missing_fields_and_invalid_number(self):
        for content in (b"CustomerID,Product\n0,x", b"CustomerID,Product,Quantity\n0,x,NaN",
                        b"CustomerID,Product,Quantity,Price\n0,x,1,-5", b"CustomerID,Product,Quantity\n,x,1"):
            with self.subTest(content=content), self.assertRaises(DataValidationError):
                parse_csv(content)

    def test_total_amount_is_not_unit_price(self):
        _, _, mapping, notes = parse_csv(b"CustomerID,Product,Quantity,Total Amount\n0,x,2,10\n")
        self.assertNotIn("Price", mapping)
        self.assertTrue(notes)

    def test_file_size_rejected(self):
        with self.assertRaises(DataValidationError):
            parse_csv(b"a" * (MAX_FILE_BYTES + 1))

    def test_scaled_revenue_segmentation(self):
        frame = sample()
        result = segment_customers(frame)
        self.assertEqual(len(result),11)
        self.assertAlmostEqual(result.loc[result.CustomerID=="11","Revenue"].iloc[0],600)
        self.assertTrue(result.Segment.notna().all())

    def test_identical_customers_single_segment(self):
        frame = pd.DataFrame({"CustomerID":["a","b"],"Product":["x","x"],"Quantity":[1,1]})
        self.assertEqual(segment_customers(frame).Segment.tolist(), ["Single segment", "Single segment"])


class UploadTests(unittest.TestCase):
    def setUp(self):
        from unittest.mock import MagicMock
        self.bucket = MagicMock()
        self.bucket.from_.return_value = self.bucket
        self.bucket.get_bucket.return_value.public = False
        self.bucket.download.return_value = sample().to_csv(index=False).encode()
        with patch.dict(os.environ, {"FLASK_SECRET_KEY": secrets.token_hex(32)}), patch("supabase.create_client", return_value=SimpleNamespace(storage=self.bucket)):
            import app
        self.app_module = app
        self.patcher = patch.object(app, "supabase", SimpleNamespace(storage=self.bucket))
        self.patcher.start()
        self.addCleanup(self.patcher.stop)
        self.quota = self.enterContext(patch.object(app, "quota", return_value=(True, 60)))
        self.enterContext(patch.object(app, "register"))
        self.active = self.enterContext(patch.object(app, "active", return_value=True))
        self.enterContext(patch.object(app, "run_cleanup"))
        from reliability import AnalyticsCache
        self.enterContext(patch.object(app, "analytics_cache", AnalyticsCache()))
        self.app = app.app
        self.app.config.update(TESTING=True)

    def token(self, client):
        client.get("/")
        with client.session_transaction() as sess: return sess["csrf_token"]

    def test_csrf_and_invalid_upload_not_stored(self):
        with self.app.test_client() as client:
            token = self.token(client)
            result = client.post("/", data={"csv_file":(io.BytesIO(b"invalid"),"bad.csv")})
            self.assertEqual(result.status_code,400)
            result = client.post("/", data={"csrf_token":token,"csv_file":(io.BytesIO(b"invalid"),"bad.csv")})
            self.assertEqual(result.status_code,400)
            self.bucket.upload.assert_not_called()

    def test_uppercase_csv_and_redirect_refresh(self):
        with self.app.test_client() as client:
            token = self.token(client)
            result = client.post("/",data={"csrf_token":token,"csv_file":(io.BytesIO(sample().to_csv(index=False).encode()),"DEMO.CSV")})
            self.assertEqual(result.status_code,303)
            result = client.get("/")
            self.assertEqual(result.status_code,200)
            self.assertIn(b"Mouse", result.data)
            self.assertIn(b"Association rule", result.data)
            client.get("/")
            self.bucket.upload.assert_called_once()

    def test_public_bucket_blocks_upload(self):
        self.bucket.get_bucket.return_value.public = True
        with self.app.test_client() as client:
            token = self.token(client)
            result = client.post("/", data={"csrf_token":token,"csv_file":(io.BytesIO(sample().to_csv(index=False).encode()),"demo.csv")})
            self.assertEqual(result.status_code,503)
            self.bucket.upload.assert_not_called()

    def test_production_bucket_routing(self):
        with patch.object(self.app_module, "DATASET_BUCKET", "market-insights-managed"):
            with self.app.test_client() as client:
                token = self.token(client)
                result = client.post("/", data={"csrf_token":token,"csv_file":(io.BytesIO(sample().to_csv(index=False).encode()),"demo.csv")})
                self.assertEqual(result.status_code,303)
                self.bucket.get_bucket.assert_called_once_with("market-insights-managed")
                self.bucket.from_.assert_called_with("market-insights-managed")
                self.assertEqual(client.get("/").status_code,200)
                self.bucket.from_.assert_called_with("market-insights-managed")

    def test_storage_error_is_actionable(self):
        self.bucket.upload.side_effect = RuntimeError("secret internal detail")
        with self.app.test_client() as client:
            token = self.token(client)
            result = client.post("/",data={"csrf_token":token,"csv_file":(io.BytesIO(sample().to_csv(index=False).encode()),"demo.csv")})
            self.assertEqual(result.status_code,503)
            self.assertIn(b"storage service",result.data)
            self.assertNotIn(b"secret internal detail",result.data)

    def test_rate_limit_blocks_before_upload(self):
        self.quota.return_value = (False, 42)
        with self.app.test_client() as client:
            token = self.token(client)
            res = client.post("/", data={"csrf_token":token, "csv_file":(io.BytesIO(sample().to_csv(index=False).encode()),"demo.csv")})
            self.assertEqual(res.status_code, 429)
            self.assertEqual(res.headers["Retry-After"], "42")
            self.bucket.upload.assert_not_called()

    def test_expired_session_never_downloads(self):
        self.active.return_value = False
        with self.app.test_client() as client:
            with client.session_transaction() as sess:
                sess["csv_file"] = "managed/00000000-0000-0000-0000-000000000001.csv"
            res = client.get("/")
            self.assertIn(b"expired or was removed", res.data)
            self.bucket.download.assert_not_called()
            with client.session_transaction() as sess:
                self.assertNotIn("csv_file", sess)

    def test_clear_removes_only_session_object(self):
        with self.app.test_client() as client:
            token = self.token(client)
            name = "managed/00000000-0000-0000-0000-000000000001.csv"
            with client.session_transaction() as sess:
                sess["csv_file"] = name
            with patch.object(self.app_module, "remove_dataset") as remove:
                res = client.post("/", data={"csrf_token":token,"action":"clear","object_name":"other.csv"})
                self.assertEqual(res.status_code,303)
                remove.assert_called_once_with(self.app_module.supabase, name, self.app_module.DATASET_BUCKET)
            with client.session_transaction() as sess:
                self.assertNotIn("csv_file", sess)

    def test_no_unauthenticated_maintenance(self):
        res = self.app.test_client().get("/api/maintenance")
        self.assertEqual(res.status_code, 401)
        self.assertEqual(res.headers["Cache-Control"], "no-store")

    def test_csp_nonce_changes(self):
        client = self.app.test_client()
        first = client.get("/")
        second = client.get("/")
        self.assertIn("object-src 'none'", first.headers["Content-Security-Policy"])
        self.assertNotEqual(first.headers["Content-Security-Policy"], second.headers["Content-Security-Policy"])
        self.assertIn("camera=()", first.headers["Permissions-Policy"])
        self.assertEqual(client.get("/static/js/script.js").headers["Cache-Control"], "public, max-age=3600")

    def test_sample_dropdown_and_public_csvs(self):
        from forecasting import monthly_sales
        with self.app.test_client() as client:
            page = client.get("/")
            self.assertIn(b"Sample datasets", page.data)
            for months, rows in [(12,891),(48,3564)]:
                path = f"/static/datasets/market_insights_sample_{months}_months.csv"
                self.assertIn(path.encode(), page.data)
                with client.get(path) as response:
                    self.assertEqual(response.status_code,200)
                    self.assertIn("text/csv", response.content_type)
                    parsed,*_ = parse_csv(response.get_data())
                    self.assertEqual(len(parsed), rows)
                    self.assertEqual(parsed["CustomerID"].nunique(),40)
                    self.assertEqual(parsed["Product"].nunique(),10)
                    series,_ = monthly_sales(parsed,"Date","Quantity","Price")
                    self.assertEqual(len(series),months)
            self.bucket.download.assert_not_called()
            self.bucket.upload.assert_not_called()
            self.quota.assert_not_called()

    def test_filter_export_reset_and_keeps_ml_history(self):
        from test_reporting import transactions
        from reporting import filter_config
        import csv
        data=transactions()
        self.bucket.download.return_value=data.to_csv(index=False).encode()
        with self.app.test_client() as client:
            token=self.token(client)
            res=client.post("/",data={"csrf_token":token,"csv_file":(io.BytesIO(self.bucket.download.return_value),"trial.csv")},follow_redirects=True)
            self.assertEqual(res.status_code,200)
            self.assertIn(b"Sales Explorer",res.data)
            selection=str(filter_config(data)["products"].index("Keyboard"))
            res=client.post("/",data={"csrf_token":token,"action":"bi_filter","bi_start":"2024-01-03","bi_end":"2024-01-04","bi_product":selection})
            self.assertEqual(res.status_code,200)
            self.assertIn(b"2 of 7 transaction rows",res.data)
            self.assertIn(b"AI Customer Segmentation",res.data)
            self.assertIn(b"4</h2>",res.data)  # overall customer KPI stays on full history
            response=client.post("/",data={"csrf_token":token,"action":"bi_csv"})
            self.assertEqual(response.status_code,200)
            self.assertEqual(response.headers["Cache-Control"],"no-store")
            self.assertIn("attachment",response.headers["Content-Disposition"])
            rows=list(csv.reader(io.StringIO(response.data.decode("utf-8-sig"))))
            self.assertIn(["KPI","Filtered data","Transaction rows","2"],rows)
            self.assertIn(["KPI","Filtered data","Net sales (dataset currency)","150.0"],rows)
            paper=client.post("/",data={"csrf_token":token,"action":"bi_print"})
            self.assertEqual(paper.status_code,200)
            self.assertIn(b"Filtered report",paper.data)
            self.assertIn(b"2 of 7",paper.data)
            segments=client.post("/",data={"csrf_token":token,"action":"segment_csv"})
            self.assertEqual(segments.status_code,200)
            self.assertEqual(len(list(csv.reader(io.StringIO(segments.data.decode("utf-8-sig"))))),5)
            bad=client.post("/",data={"csrf_token":token,"action":"bi_filter","bi_start":"2024-01-04","bi_end":"2024-01-01"})
            self.assertEqual(bad.status_code,400)
            self.assertIn(b"start date must not be later",bad.data)
            self.assertIn(b"2 of 7 transaction rows",bad.data)
            response=client.post("/",data={"csrf_token":token,"action":"bi_reset"})
            self.assertEqual(response.status_code,200)
            self.assertIn(b"7 of 7 transaction rows",response.data)

    def test_exports_require_session_and_csrf(self):
        with self.app.test_client() as client:
            token=self.token(client)
            for action in ("bi_csv","bi_print","segment_csv"):
                self.assertEqual(client.post("/",data={"action":action}).status_code,400)
                res=client.post("/",data={"action":action,"csrf_token":token})
                self.assertEqual(res.status_code,400)
            self.bucket.download.assert_not_called()

    def test_expired_export_no_download(self):
        self.active.return_value=False
        with self.app.test_client() as client:
            token=self.token(client)
            with client.session_transaction() as sess:
                sess["csv_file"]="managed/00000000-0000-0000-0000-000000000001.csv"
            res=client.post("/",data={"csrf_token":token,"action":"bi_csv"})
            self.assertIn(b"expired or was removed",res.data)
            self.bucket.download.assert_not_called()
            self.assertNotIn("attachment",res.headers.get("Content-Disposition",""))

    def test_public_sample_report_without_database(self):
        with self.app.test_client() as client, patch.object(self.app_module,"supabase",None):
            self.assertEqual(client.get("/").status_code,200)
            with client.get("/static/datasets/sample-report.html") as response:
                self.assertEqual(response.status_code,200)
                self.assertIn(b"Synthetic sample",response.data)
                self.assertIn(b"3,564",response.data)
            self.quota.assert_not_called()
            self.bucket.download.assert_not_called()

    def test_quality_panel_and_required_validation(self):
        content = b"CustomerID,Product,Quantity,Price,Date,OrderID\nA,x,1,10,2024-01-01,01\nA,x,1,10,2024-01-01,01\nB,y,-1,10,,02\nC,z,0,2,bad,03\n"
        self.bucket.download.return_value=content
        with self.app.test_client() as client:
            token=self.token(client)
            res=client.post("/",data={"csrf_token":token,"csv_file":(io.BytesIO(content),"quality.csv")},follow_redirects=True)
            self.assertEqual(res.status_code,200)
            self.assertIn(b"Data Quality",res.data)
            self.assertIn(b"Review suggested",res.data)
            self.assertIn(b"Exact duplicate rows",res.data)
            self.assertIn(b"1 return rows; 1 zero-quantity rows",res.data)
            self.assertIn(b"4 of 4 transaction rows",res.data)
            self.assertIn(b"Detected columns and field checks",res.data)
            res=client.post("/",data={"csrf_token":token,"csv_file":(io.BytesIO(b"CustomerID,Product,Quantity\nA,x,bad"),"bad.csv")})
            self.assertEqual(res.status_code,400)
            self.assertIn(b"invalid Quantity",res.data)
            self.bucket.upload.assert_called_once()

    def test_cache_reuses_full_history_and_checks_expiry(self):
        name="managed/00000000-0000-0000-0000-000000000001.csv"
        with self.app.test_client() as client, patch.object(self.app_module,"full_dataset_analysis",wraps=self.app_module.full_dataset_analysis) as full:
            token=self.token(client)
            with client.session_transaction() as sess:
                sess["csv_file"]=name
                sess["dataset_name"]="test.csv"
            self.assertEqual(client.get("/").status_code,200)
            self.assertEqual(client.post("/",data={"csrf_token":token,"action":"bi_filter","bi_product":"0"}).status_code,200)
            self.assertEqual(client.post("/",data={"csrf_token":token,"selected_customer":"001"}).status_code,200)
            full.assert_called_once()
            self.assertEqual(self.bucket.download.call_count,3)
            self.active.return_value=False
            expired=client.get("/")
            self.assertIn(b"expired or was removed",expired.data)
            self.assertEqual(self.bucket.download.call_count,3)
            self.assertEqual(full.call_count,1)
            self.assertFalse(self.app_module.analytics_cache.entries)

    def test_cache_key_includes_dataset_and_content(self):
        with self.app.test_client() as client, patch.object(self.app_module,"full_dataset_analysis",wraps=self.app_module.full_dataset_analysis) as full:
            self.token(client)
            for name in ("managed/00000000-0000-0000-0000-000000000001.csv","managed/00000000-0000-0000-0000-000000000002.csv"):
                with client.session_transaction() as sess:
                    sess["csv_file"]=name
                    sess["dataset_name"]="test.csv"
                self.assertEqual(client.get("/").status_code,200)
            self.assertEqual(full.call_count,2)
            self.bucket.download.return_value=sample().assign(Quantity=3).to_csv(index=False).encode()
            self.assertEqual(client.get("/").status_code,200)
            self.assertEqual(full.call_count,3)

    def test_customer_selection_persists_and_unknown_id_is_explained(self):
        with self.app.test_client() as client:
            token=self.token(client)
            with client.session_transaction() as sess:
                sess["csv_file"]="managed/00000000-0000-0000-0000-000000000001.csv"
                sess["dataset_name"]="test.csv"
            self.assertEqual(client.post("/",data={"csrf_token":token,"selected_customer":"11"}).status_code,200)
            with client.session_transaction() as sess:
                self.assertIsInstance(sess["selected_customer_index"],int)
                self.assertNotIn("selected_customer",sess)
            res=client.get("/")
            self.assertIn(b'value="11" selected',res.data)
            res=client.post("/",data={"csrf_token":token,"selected_customer":"not-a-customer"})
            self.assertEqual(res.status_code,400)
            self.assertIn(b"Customer ID not found",res.data)
            self.assertIn(b'value="11" selected',res.data)

    def test_plotly_loaded_only_once_when_both_charts_present(self):
        from test_forecasting import seasonal_data
        self.bucket.download.return_value=seasonal_data(12).to_csv(index=False).encode()
        with self.app.test_client() as client:
            self.assertNotIn(b"https://cdn.plot.ly/plotly-",client.get("/").data)
            with client.session_transaction() as sess:
                sess["csv_file"]="managed/00000000-0000-0000-0000-000000000001.csv"
                sess["dataset_name"]="test.csv"
            res=client.get("/")
            self.assertEqual(res.status_code,200)
            self.assertEqual(res.data.count(b"https://cdn.plot.ly/plotly-"),1)
            self.assertEqual(res.data.count(b"Plotly.newPlot"),2)
            self.assertIn(b'data-download="market_insights_report.csv"',res.data)

    def test_health_and_security_headers(self):
        response = self.app.test_client().get("/healthz")
        self.assertEqual(response.json, {"status":"ok","check":"application"})
        self.assertEqual(response.headers["X-Content-Type-Options"],"nosniff")
        self.assertEqual(response.headers["Cache-Control"],"no-store")

if __name__ == "__main__":
    unittest.main()
