import csv
import io
import unittest

import pandas as pd

from reporting import (EMPTY_FILTERS, FilterError, filter_config, validate_filters, build_report,
                       report_csv, segmentation_csv, monthly_chart)


def transactions():
    return pd.DataFrame([
        ("A","Keyboard",2,50,"2024-01-01"),
        ("A","Keyboard",1,50,"2024-01-02"),
        ("B","Mouse",2,25,"2024-01-02"),
        ("B","Keyboard",4,50,"2024-01-03"),
        ("C","Keyboard",-1,50,"2024-01-04 23:59:59"),
        ("C","Mouse",4,25,"2024-01-04"),
        ("D","Mouse",1,25,"not-a-date"),
    ],columns=["CustomerID","Product","Quantity","Price","Date"])


class ReportingTests(unittest.TestCase):
    def test_filter_metrics_comparison_and_inclusive_end(self):
        data=transactions()
        config=filter_config(data)
        selection=validate_filters({"start":"2024-01-03","end":"2024-01-04","product":"0"},config)
        report=build_report(data,config,selection)
        self.assertEqual(report["product"], "Keyboard")
        self.assertEqual(report["summary"], {"rows":2,"customers":2,"products":1,"net_units":3.0,"net_sales":150.0})
        self.assertEqual(report["comparison"]["previous"],150)
        self.assertEqual(report["comparison"]["change"],0)
        self.assertEqual(report["monthly"], [{"label":"2024-01","value":150}])

    def test_invalid_filters(self):
        config=filter_config(transactions())
        for selection in ({"start":"2024-13-01"}, {"start":"2024-01-04","end":"2024-01-01"},
                          {"product":"999"}, {"product":"-1"}, {"product":"xyz"}, {"end":"2025-01-01"}):
            with self.subTest(selection=selection), self.assertRaises(FilterError):
                validate_filters(selection,config)

    def test_no_dated_values_and_no_price(self):
        data=transactions().drop(columns=["Date","Price"])
        config=filter_config(data)
        report=build_report(data,config,EMPTY_FILTERS)
        self.assertEqual(report["metric"], "Net units")
        self.assertIsNone(report["summary"]["net_sales"])
        self.assertEqual(report["monthly"],[])
        self.assertEqual(report["undated"],7)
        self.assertIsNone(monthly_chart(report))
        with self.assertRaises(FilterError):
            validate_filters({"start":"2024-01-01"},config)

    def test_no_matching_rows(self):
        data=transactions()
        config=filter_config(data)
        filters=validate_filters({"start":"2024-01-01","end":"2024-01-01","product":"1"},config)
        report=build_report(data,config,filters)
        self.assertEqual(report["summary"]["rows"],0)
        self.assertEqual(report["summary"]["net_sales"],0)
        self.assertEqual(report["top"],[])
        self.assertIsNone(report["comparison"])

    def test_default_includes_undated_but_chart_excludes(self):
        data=transactions()
        report=build_report(data,filter_config(data),EMPTY_FILTERS)
        self.assertEqual(report["summary"]["rows"],7)
        self.assertEqual(report["summary"]["net_sales"],475)
        self.assertEqual(report["undated"],1)
        self.assertEqual(report["monthly"][0]["value"],450)
        self.assertIn("Observed month",monthly_chart(report))

    def test_latest_month_compares_only_consecutive_month(self):
        data=pd.DataFrame({"CustomerID":["a","a"],"Product":["x","x"],"Quantity":[2,4],"Price":[10,10],
                           "Date":["2024-01-01","2024-02-03"]})
        report=build_report(data,filter_config(data),EMPTY_FILTERS)
        self.assertEqual(report["comparison"]["change"],100)
        data.loc[1,"Date"]="2024-03-01"
        self.assertIsNone(build_report(data,filter_config(data),EMPTY_FILTERS)["comparison"])
        data.loc[0,"Quantity"]=-2
        data.loc[1,"Date"]="2024-02-01"
        self.assertIsNone(build_report(data,filter_config(data),EMPTY_FILTERS)["comparison"])

    def test_csv_formula_injection_and_numeric_negatives(self):
        data=pd.DataFrame({"CustomerID":["=1+1"], "Product":["@formula"],"Quantity":[-1],"Price":[10],"Date":["2024-01-01"]})
        report=report_csv(build_report(data,filter_config(data),EMPTY_FILTERS)).decode("utf-8-sig")
        rows=list(csv.reader(io.StringIO(report)))
        self.assertIn(["Top products","'@formula","Net sales","-10.0"],rows)
        segments=pd.DataFrame({"CustomerID":["=1+1","001","  +SUM(1)"],"Revenue":[-10,20,30]})
        rows=list(csv.reader(io.StringIO(segmentation_csv(segments).decode("utf-8-sig"))))
        self.assertEqual(rows[1],["'=1+1","-10"])
        self.assertEqual(rows[2],["001","20"])
        self.assertEqual(rows[3],["'  +SUM(1)","30"])

    def test_month_and_product_limits(self):
        data=pd.DataFrame({"CustomerID":["A"]*210,"Product":[f"P{i:03}" for i in range(210)],"Quantity":[1]*210,
                           "Price":[10]*210,"Date":pd.date_range("2000-01-01",periods=210,freq="MS")})
        config=filter_config(data)
        report=build_report(data,config,EMPTY_FILTERS)
        self.assertEqual(len(config["products"]),200)
        self.assertEqual(len(report["monthly"]),60)
        self.assertEqual(len(report["top"]),10)
        self.assertEqual(report["summary"]["rows"],210)
