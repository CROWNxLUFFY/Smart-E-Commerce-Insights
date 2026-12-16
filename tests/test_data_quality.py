import unittest

from analytics import parse_csv, DataValidationError, prepare_baskets, rank_recommendations, recommend_products
from data_quality import quality_summary


class QualityTests(unittest.TestCase):
    def summary(self, csv):
        data, original, mapping, _ = parse_csv(csv)
        return quality_summary(data, original, mapping)

    def test_duplicates_returns_blank_and_invalid_dates(self):
        csv = b"CustomerID,Product,Quantity,Price,Date,OrderID\nA,x,1,10,2024-01-01,01\nA,x,1,10,2024-01-01,01\nA,x,1,10,2024-01-01,02\nB,y,-1,10,,03\nC,z,0,2,bad,04\n"
        result = self.summary(csv)
        self.assertEqual(result["rows"],5)
        self.assertEqual(result["source_columns"],6)
        self.assertEqual(result["mapped_columns"],5)
        self.assertEqual(result["duplicate_rows"],1)
        self.assertEqual(result["missing_cells"],1)
        self.assertEqual(result["missing_dates"],1)
        self.assertEqual(result["invalid_dates"],1)
        self.assertEqual(result["undated_rows"],2)
        self.assertEqual(result["return_rows"],1)
        self.assertEqual(result["zero_quantity_rows"],1)
        self.assertTrue(result["review"])

    def test_optional_missing_columns_not_counted_as_blank_or_invalid(self):
        result = self.summary(b"CustomerID,Product,Quantity\nA,x,1\n")
        self.assertTrue(result["review"])
        self.assertEqual(result["mapped_columns"],3)
        self.assertEqual(result["missing_cells"],0)
        self.assertIsNone(result["invalid_dates"])
        self.assertIsNone(result["columns"][-1]["source"])

    def test_returns_alone_not_bad_data(self):
        result = self.summary(b"CustomerID,Product,Quantity,Price,Date\nA,x,-1,10,2024-01-01\n")
        self.assertFalse(result["review"])
        self.assertEqual(result["return_rows"],1)

    def test_blank_required_field_and_extra_columns_rejected(self):
        for content in (b"CustomerID,Product,Quantity\nA,,1",b"CustomerID,Product,Quantity\nA,x,1,5"):
            with self.subTest(content=content), self.assertRaises(DataValidationError):
                parse_csv(content)

    def test_prepared_index_preserves_ranked_results(self):
        data, *_ = parse_csv(b"CustomerID,Product,Quantity\nA,x,1\nB,x,1\nB,y,2\nC,x,1\nC,y,1\nD,z,1\n")
        prepared=prepare_baskets(data)
        for customer in ("A","B","C","D","unknown"):
            self.assertEqual(rank_recommendations(prepared,customer),recommend_products(data,customer))
        self.assertEqual(rank_recommendations(prepared,"A")[1][0]["product"],"y")
