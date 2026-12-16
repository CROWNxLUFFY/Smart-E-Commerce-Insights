import unittest
from unittest.mock import patch

import pandas as pd

from intelligence import business_insights, customer_analysis, recommendation_evaluation


def frame():
    rows = [
        ("A","Tea",1,10,"2024-01-01"),("A","Cup",1,15,"2024-02-01"),
        ("B","Tea",2,10,"2024-05-01"),("B","Cup",1,15,"2024-05-03"),
        ("C","Tea",3,10,"2024-05-02"),("C","Cup",1,15,"2024-05-04"),
        ("D","Tea",1,10,"2024-01-01"),("D","Cup",1,15,"2024-01-01"),
        ("E","Tea",3,10,"2024-05-02"),("E","Cup",2,15,"2024-05-05"),
        ("F","Tea",4,10,"2024-05-05"),("F","Cup",4,15,"2024-05-05"),
        ("A","Cup",-1,15,"2024-05-05")]
    return pd.DataFrame(rows,columns=["CustomerID","Product","Quantity","Price","Date"])


class IntelligenceTests(unittest.TestCase):
    def test_rfm_recency_ignores_returns_and_uses_dataset_date(self):
        rows, meta, activity = customer_analysis(frame())
        self.assertTrue(meta["rfm"])
        self.assertEqual(meta["reference"],"2024-05-05")
        self.assertEqual(rows.loc[rows.CustomerID=="A","Recency (days)"].item(),94)
        self.assertEqual(rows.loc[rows.CustomerID=="A","Purchase rows"].item(),2)
        self.assertEqual(rows.loc[rows.CustomerID=="A","Revenue"].item(),10)
        self.assertEqual(activity["inactive"],2)
        self.assertGreaterEqual(meta["k"],2)
        self.assertEqual(meta["score"],max(s["score"] for s in meta["scores"]))

    def test_missing_or_bad_dates_and_price(self):
        for d in (frame().drop(columns="Date"), frame().drop(columns="Price"), frame().assign(Date="garbage")):
            rows, meta, _ = customer_analysis(d)
            self.assertFalse(meta["rfm"])
            self.assertEqual(len(rows),6)
            self.assertTrue(rows.Segment.notna().all())

    def test_two_customers_no_silhouette(self):
        d=frame().query("CustomerID in ['A','B']")
        _,meta,_=customer_analysis(d)
        self.assertEqual(meta["k"],2)
        self.assertIsNone(meta["score"])

    def test_identical_customers(self):
        d=pd.DataFrame({"CustomerID":["A","B"],"Quantity":[1,1]})
        _,meta,_=customer_analysis(d)
        self.assertEqual(meta["k"],1)
        self.assertIsNone(meta["score"])

    def test_rec_validation_removes_target_rows(self):
        d=frame()
        calls=[]
        from analytics import prepare_baskets, rank_recommendations
        training_calls=[]
        def prepare(training):
            training_calls.append(training.copy())
            return prepare_baskets(training)
        def verify(prepared,customer,limit):
            training = training_calls[0]
            calls.append(customer)
            seen=set(training.loc[training.CustomerID==customer,"Product"])
            self.assertEqual(len(seen),1)
            target=({"Tea","Cup"}-seen).pop()
            return list(seen),[{"product":target}],None
        with patch("intelligence.prepare_baskets",side_effect=prepare) as build, patch("intelligence.rank_recommendations",side_effect=verify):
            result=recommendation_evaluation(d)
        self.assertEqual(result["tested"],5)
        self.assertEqual(result["hit_rate"],1)
        self.assertEqual(len(calls),5)
        build.assert_called_once()

    def test_real_rec_validation_and_small_dataset(self):
        result=recommendation_evaluation(frame())
        self.assertEqual(result["tested"],5)
        self.assertTrue(0<=result["hit_rate"]<=1)
        self.assertTrue(0<=result["baseline_rate"]<=1)
        self.assertIn("at least five",recommendation_evaluation(frame().iloc[:2])["message"])

    def test_anomaly_and_revenue(self):
        d=pd.DataFrame({"CustomerID":["A"]*12,"Product":["Tea"]*12,"Quantity":[1]*12,
                        "Price":[10]*11+[1000],"Date":pd.date_range("2024-01-01",periods=12,freq="MS")})
        result=business_insights(d,None)
        self.assertEqual(result["anomaly_count"],1)
        self.assertEqual(result["anomalies"][0]["month"],"2024-12")
        self.assertEqual(result["customer_value"],1110)
        self.assertEqual(result["repeat"]["count"],1)

    def test_anomaly_not_assuming_missing_month_zero(self):
        d=pd.DataFrame({"CustomerID":["A"]*12,"Product":["Tea"]*12,"Quantity":[1]*12,
                        "Price":[10]*12,"Date":pd.date_range("2024-01-01",periods=12,freq="2MS")})
        self.assertIn("consecutive months",business_insights(d,None)["anomaly_message"])
