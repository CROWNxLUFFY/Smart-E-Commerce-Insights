"""Explainable, bounded business analytics for a graduate-level ML project."""
import numpy as np
import pandas as pd
from sklearn.cluster import KMeans
from sklearn.metrics import silhouette_score
from sklearn.preprocessing import StandardScaler

from analytics import recommend_products

SAMPLE_LIMIT = 2000
INACTIVE_DAYS = 90


def dates_of(data):
    if "Date" not in data:
        return None
    return pd.to_datetime(data["Date"], errors="coerce", format="mixed", utc=True).dt.tz_localize(None)


def customer_analysis(data):
    """RFM when dates and prices are complete, otherwise behavioral clustering."""
    has_price = "Price" in data
    dates = dates_of(data)
    frame = data.assign(Revenue=data["Quantity"] * data["Price"] if has_price else 0.0,
                        Positive=data["Quantity"].gt(0).astype(int))
    features = frame.groupby("CustomerID", sort=True).agg(
        Quantity=("Quantity", "sum"), Transactions=("Quantity", "size"),
        Revenue=("Revenue", "sum"), Frequency=("Positive", "sum"))
    positive = frame["Positive"].eq(1)
    complete_dates = dates is not None and bool(dates.notna().all())
    # RFM needs a dated positive purchase for every clustered customer.
    reference = dates.max().normalize() if complete_dates else None
    if complete_dates:
        last = frame.loc[positive].assign(PurchaseDate=dates[positive]).groupby("CustomerID")["PurchaseDate"].max()
        features["Recency"] = (reference - last.dt.normalize()).dt.days
    use_rfm = has_price and complete_dates and features["Recency"].notna().all()
    columns = ["Recency", "Frequency", "Revenue"] if use_rfm else (
        ["Quantity", "Frequency"] + (["Revenue"] if has_price else []))
    method = "RFM + K-Means" if use_rfm else "Purchase behavior + K-Means"
    meta = dict(method=method, rfm=bool(use_rfm), k=1, score=None, scores=[],
                sample_size=0, reference=reference.strftime("%Y-%m-%d") if complete_dates else None,
                note=("Recency = days since last positive purchase, frequency = positive purchase rows, "
                      "monetary = net revenue (including returns)."
                      if use_rfm else "RFM needs complete dates, unit prices and a positive purchase for every customer. "
                      "Using quantity, positive purchase rows and net revenue when available."))
    # A deterministic bounded selection sample prevents quadratic silhouette cost.
    x = StandardScaler().fit_transform(features[columns])
    rng = np.random.default_rng(42)
    sample_idx = np.sort(rng.choice(len(x), min(len(x), SAMPLE_LIMIT), replace=False))
    sample = x[sample_idx]
    unique = len(np.unique(sample, axis=0))
    meta["sample_size"] = len(sample)
    best = None
    if unique >= 2:
        for k in range(2, min(5, unique, len(sample) - 1) + 1):
            model = KMeans(n_clusters=k, n_init=5, random_state=42).fit(sample)
            if not 2 <= len(set(model.labels_)) < len(sample):
                continue
            score = float(silhouette_score(sample, model.labels_))
            meta["scores"].append(dict(k=k, score=score))
            if best is None or score > best[0]:
                best = (score, model)
        if best is None:
            # Two distinct customers can be grouped, but silhouette is undefined.
            model = KMeans(n_clusters=2, n_init=5, random_state=42).fit(sample)
        else:
            meta["score"], model = best
        features["Cluster"] = model.predict(x)
        order = features.groupby("Cluster")["Revenue" if has_price else "Quantity"].mean().sort_values(kind="stable").index
        labels = {1:["Single segment"],2:["Low","High"],3:["Low","Medium","High"],
                  4:["Very Low","Low","High","Very High"],
                  5:["Very Low","Low","Medium","High","Very High"]}[len(order)]
        features["Segment"] = features["Cluster"].map(dict(zip(order, labels)))
        meta["k"] = len(order)
    else:
        features["Segment"] = "Single segment"
    display_cols = ["Quantity", "Transactions", "Frequency"] + (["Recency"] if use_rfm else []) + (
        ["Revenue"] if has_price else []) + ["Segment"]
    display = features[display_cols].reset_index().rename(columns={
        "Frequency": "Purchase rows", "Recency": "Recency (days)"})
    if has_price:
        display["Revenue"] = display["Revenue"].round(2)
    # Activity indicators are descriptive, not a trained churn model.
    activity = None
    if complete_dates and (reference - dates.min().normalize()).days >= INACTIVE_DAYS:
        recency = features["Recency"].dropna()
        if not recency.empty:
            inactive = int((recency >= INACTIVE_DAYS).sum())
            activity = dict(inactive=inactive, eligible=len(recency), days=INACTIVE_DAYS,
                            reference=meta["reference"], rate=inactive / len(recency),
                            no_purchases=len(features)-len(recency))
    return display, meta, activity


def recommendation_evaluation(data):
    """Sampled basket reconstruction: hide one known product, never call it future accuracy."""
    if len(data) > 10000 or data["Product"].nunique() > 200 or data["CustomerID"].nunique() > 2000:
        return dict(message="Offline basket validation is limited to 10,000 rows, 200 products and 2,000 customers to keep analysis responsive.")
    totals = data.groupby(["CustomerID","Product"])["Quantity"].sum()
    presence = totals[totals > 0].reset_index()
    baskets = presence.groupby("CustomerID")["Product"].agg(list)
    eligible = sorted(baskets[baskets.map(len) >= 2].index)
    if len(eligible) < 5:
        return dict(message="Basket validation needs at least five customers who each purchased two distinct products.")
    rng = np.random.default_rng(42)
    chosen = sorted(rng.choice(eligible, size=min(12,len(eligible)), replace=False).tolist())
    hidden = {customer: str(rng.choice(sorted(baskets[customer]))) for customer in chosen}
    holdout = data["CustomerID"].map(hidden).eq(data["Product"])
    training = data.loc[~holdout]
    train_qty = training.groupby(["CustomerID","Product"])["Quantity"].sum()
    train_positive = train_qty[train_qty > 0].reset_index()
    popular = (train_positive.groupby("Product")["CustomerID"].nunique()
               .sort_index().sort_values(ascending=False, kind="stable").index.tolist())
    hits = baseline_hits = 0
    for customer, target in hidden.items():
        purchased, recs, _ = recommend_products(training, customer, limit=5)
        hits += target in [r["product"] for r in recs]
        baseline_hits += target in [p for p in popular if p not in purchased][:5]
    return dict(message=None, tested=len(hidden), hits=hits, baseline_hits=baseline_hits,
                hit_rate=hits/len(hidden), baseline_rate=baseline_hits/len(hidden))


def business_insights(data, activity):
    """Small, deterministic descriptive summaries; no external AI or claims of causality."""
    result = dict(top_product=None, customer_value=None, repeat=None, activity=activity,
                  anomalies=[], anomaly_message=None)
    if "Price" in data:
        revenue = data["Quantity"] * data["Price"]
        by_product = data.assign(Revenue=revenue).groupby("Product")["Revenue"].sum()
        if not by_product.empty:
            product = by_product.sort_index().idxmax()
            result["top_product"] = dict(name=product, value=float(by_product[product]))
        by_customer = data.assign(Revenue=revenue).groupby("CustomerID")["Revenue"].sum()
        result["customer_value"] = float(by_customer.mean())
    dates = dates_of(data)
    if dates is None or not dates.notna().all():
        result["anomaly_message"] = "Complete transaction dates are needed for monthly anomaly checks."
        return result
    purchased = data.loc[data["Quantity"] > 0].assign(Day=dates.dt.normalize())
    purchase_days = purchased.groupby("CustomerID")["Day"].nunique()
    if len(purchase_days):
        result["repeat"] = dict(count=int((purchase_days >= 2).sum()), total=len(purchase_days))
    if "Price" not in data:
        result["anomaly_message"] = "Unit prices are needed for monthly sales anomaly checks."
        return result
    monthly = data.assign(Month=dates.dt.to_period("M"),Revenue=data["Quantity"]*data["Price"]).groupby("Month")["Revenue"].sum().sort_index()
    if len(monthly) < 12 or len(pd.period_range(monthly.index[0], monthly.index[-1], freq="M")) != len(monthly):
        result["anomaly_message"] = "Use at least 12 consecutive months of sales for monthly anomaly checks."
        return result
    q1, q3 = monthly.quantile([0.25,0.75])
    iqr = q3-q1
    low, high = q1-1.5*iqr, q3+1.5*iqr
    outliers = monthly[(monthly < low) | (monthly > high)]
    result["anomaly_count"] = len(outliers)
    result["anomaly_message"] = ("Monthly net sales outside the 1.5 × IQR range are flagged. "
                                 "Seasonality or promotions can cause legitimate spikes; investigate rather than assume an error.")
    for period, value in outliers.iloc[-12:].items():
        result["anomalies"].append(dict(month=str(period), sales=float(value), direction="High" if value > high else "Low"))
    return result
