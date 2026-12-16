"""Validated sales data, scaled customer segmentation, and ranked recommendations."""
from io import BytesIO
import re

import numpy as np
import pandas as pd
from mlxtend.frequent_patterns import apriori

MAX_FILE_BYTES = 3 * 1024 * 1024
MAX_ROWS = 50_000
MAX_COLUMNS = 100

ALIASES = {
    "CustomerID": ("customerid", "customer", "userid", "user", "clientid", "client", "buyerid", "buyer"),
    "Product": ("productname", "product", "productid", "itemname", "item", "itemid", "sku", "stockcode", "description"),
    "Quantity": ("quantity", "qty", "units", "unitssold", "count"),
    "Price": ("unitprice", "priceperunit", "price", "unitcost", "cost"),
    "Date": ("orderdate", "invoicedate", "transactiondate", "saledate", "salesdate", "date", "timestamp", "time"),
}

class DataValidationError(ValueError):
    """An actionable, safe-to-display data quality error."""


def parse_csv(content):
    if not content or len(content) > MAX_FILE_BYTES:
        raise DataValidationError("Choose a non-empty CSV file no larger than 3 MB.")
    try:
        original = pd.read_csv(BytesIO(content), dtype=str, keep_default_na=False,
                               encoding="utf-8-sig", nrows=MAX_ROWS + 1)
    except (UnicodeError, pd.errors.ParserError, pd.errors.EmptyDataError):
        raise DataValidationError("This file could not be read as a CSV. Save it as UTF-8 CSV and try again.") from None
    # Pandas can infer an implicit index when a row has extra fields. Reject
    # rather than silently shifting customer, product, quantity and price columns.
    if not isinstance(original.index, pd.RangeIndex):
        raise DataValidationError("Some CSV rows have extra fields. Use the same number of columns in every row.")
    if original.empty:
        raise DataValidationError("The CSV contains no data rows.")
    if len(original) > MAX_ROWS or len(original.columns) > MAX_COLUMNS:
        raise DataValidationError("Use at most 50,000 rows and 100 columns per dataset.")
    norm = {col: re.sub(r"[^a-z0-9]", "", str(col).casefold()) for col in original.columns}
    mapping = {}
    for field, aliases in ALIASES.items():
        # Prefer a precise, canonical match, then a unique unambiguous substring.
        exact = [c for alias in aliases for c, normalized in norm.items() if normalized == alias]
        partial = [c for c, normalized in norm.items()
                   if any(len(a) >= 4 and a in normalized for a in aliases)]
        # Total amounts are not unit prices; a date timestamp isn't quantity.
        if field == "Price":
            partial = [c for c in partial if not any(x in norm[c] for x in ("total", "revenue", "amount", "discount"))]
        matches = exact or (partial if len(partial) == 1 else [])
        if matches:
            mapping[field] = matches[0]
    missing = [field for field in ("CustomerID", "Product", "Quantity") if field not in mapping]
    if missing:
        raise DataValidationError("Missing required columns: " + ", ".join(missing) + ". Use the column names shown in the upload guide.")
    if len(set(mapping.values())) != len(mapping):
        raise DataValidationError("Some columns match multiple fields. Rename them to the standard CSV column names.")
    data = pd.DataFrame({field: original[source].str.strip() for field, source in mapping.items()})
    for field in ("CustomerID", "Product"):
        bad = data[field].eq("") | data[field].str.len().gt(256)
        if bad.any():
            raise DataValidationError(f"{int(bad.sum())} row(s) have an empty or overly long {field}. Correct them and upload again.")
    for field in ("Quantity", "Price"):
        if field not in data:
            continue
        values = pd.to_numeric(data[field], errors="coerce")
        bad = ~np.isfinite(values) | values.abs().gt(1e12)
        if field == "Price":
            bad |= values.lt(0)
        if bad.any():
            raise DataValidationError(f"{int(bad.sum())} row(s) have invalid {field} values. Use finite numeric values and non-negative unit prices.")
        data[field] = values.astype(float)
    notes = []
    if "Price" not in mapping:
        notes.append("Unit price is missing: sales totals and sales forecasting are unavailable.")
    if "Date" not in mapping:
        notes.append("Date is missing: forecasting is unavailable.")
    elif (invalid_dates := int(pd.to_datetime(data["Date"], errors="coerce", format="mixed", utc=True).isna().sum())):
        notes.append(f"{invalid_dates} date value(s) could not be parsed; those rows are excluded from forecasting.")
    if (data["Quantity"] < 0).any():
        notes.append("Negative quantities are treated as returns; sales totals are net of returns.")
    return data, original, mapping, notes


def segment_customers(data):
    """Backward-compatible entry point for the explainable segmentation."""
    from intelligence import customer_analysis
    return customer_analysis(data)[0]


def prepare_baskets(data):
    """Build the purchase index and frequent pairs once per training dataset."""
    pair_qty = data.groupby(["CustomerID", "Product"], sort=False)["Quantity"].sum()
    presence = pair_qty[pair_qty > 0].reset_index()
    buyers = {str(product): set(group["CustomerID"]) for product, group in presence.groupby("Product", sort=False)}
    n = int(presence["CustomerID"].nunique())
    frequent_pairs = None
    if 2 <= len(buyers) <= 200 and 2 <= n <= 2000:
        basket = pd.crosstab(presence["CustomerID"], presence["Product"]).gt(0)
        found = apriori(basket, min_support=0.05, use_colnames=True, max_len=2)
        frequent_pairs = {items for items in found["itemsets"] if len(items) == 2}
    popularity = sorted(buyers, key=lambda product: (-len(buyers[product]), product))
    return buyers, n, frequent_pairs, popularity


def rank_recommendations(prepared, customer, limit=5):
    """Rank unpurchased products using the prepared association-rule index."""
    buyers, n, frequent_pairs, popularity = prepared
    purchased = sorted(product for product, ids in buyers.items() if customer in ids)
    purchased_set = set(purchased)
    if not n:
        return purchased, [], "No positive net purchases were found in this dataset."
    if len(purchased) == len(buyers):
        return purchased, [], "This customer has purchased every product with positive sales. There are no unseen products to recommend."
    # Same ordering and candidate limits as before; avoid scanning a list for membership.
    pool = [product for product in popularity if product not in purchased_set][:200]
    anchors = [product for product in popularity if product in purchased_set][:30]
    ranked = []
    for product in pool:
        target = buyers[product]
        coverage = len(target) / n
        strong = []
        related = []
        for anchor in anchors:
            overlap = len(buyers[anchor] & target)
            if not overlap:
                continue
            support = overlap / n
            confidence = overlap / len(buyers[anchor])
            lift = confidence / coverage
            # Leave rules with only one matching customer in the low-evidence tier.
            frequent = (frozenset((anchor, product)) in frequent_pairs
                        if frequent_pairs is not None else support >= 0.05)
            item = dict(product=product, anchor=anchor, support=support,
                        confidence=confidence, lift=lift, count=overlap)
            if frequent and overlap >= 2 and confidence >= 0.6 and lift > 1:
                strong.append(item)
            else:
                related.append(item)
        key = lambda x: (x["confidence"], x["lift"], x["count"], x["anchor"])
        if strong:
            item = max(strong, key=key)
            item.update(method="Association rule", tier=0,
                        reason=f"Frequently purchased with {item['anchor']}.")
        elif related:
            item = max(related, key=key)
            item.update(method="Related purchase · limited evidence", tier=1,
                        reason=f"Some customers also purchased {item['anchor']}; the association did not meet the strong-rule threshold.")
        else:
            item = dict(product=product, anchor=None, support=coverage, confidence=None,
                        lift=None, count=len(target), method="Popular product", tier=2,
                        reason="Popular with other customers; no personalized association was found.")
        ranked.append(item)
    ranked.sort(key=lambda x: (x["tier"], -(x["confidence"] or 0), -(x["lift"] or 0), -x["count"], x["product"]))
    return purchased, ranked[:limit], None



def recommend_products(data, customer, limit=5):
    """Public entry point. Small catalogs use Apriori; larger ones use bounded pair counts."""
    return rank_recommendations(prepare_baskets(data), customer, limit)
