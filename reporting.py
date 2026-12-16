"""Small, explainable BI summaries and spreadsheet-safe report exports."""
import csv
import io
from datetime import date, timedelta

import pandas as pd
import plotly.graph_objects as go

from intelligence import dates_of

PRODUCT_LIMIT = 200
MONTH_LIMIT = 60
TOP_LIMIT = 10
EMPTY_FILTERS = {"start": "", "end": "", "product": ""}


class FilterError(ValueError):
    """Safe to show to visitors."""


def filter_config(data):
    parsed = dates_of(data)
    valid = parsed.dropna() if parsed is not None else pd.Series(dtype="datetime64[ns]")
    # Keep the dropdown responsive for unusually wide catalogs.
    products = sorted(data["Product"].value_counts().head(PRODUCT_LIMIT).index.tolist())
    return dict(products=products, product_total=int(data["Product"].nunique()),
                min_date=valid.min().date().isoformat() if len(valid) else "",
                max_date=valid.max().date().isoformat() if len(valid) else "")


def validate_filters(values, config):
    result = dict(EMPTY_FILTERS)
    for key in ("start", "end"):
        raw = values.get(key, "") or ""
        if raw:
            try:
                if len(raw) != 10 or date.fromisoformat(raw).isoformat() != raw:
                    raise ValueError()
            except (ValueError, TypeError):
                raise FilterError("Choose a valid date in the dataset range.") from None
            if not config["min_date"] or not config["min_date"] <= raw <= config["max_date"]:
                raise FilterError("Choose dates within the available dataset dates.")
            result[key] = raw
    if result["start"] and result["end"] and result["start"] > result["end"]:
        raise FilterError("The start date must not be later than the end date.")
    product = values.get("product", "") or ""
    if product:
        try:
            index = int(product)
            if not 0 <= index < len(config["products"]) or str(index) != product:
                raise ValueError()
        except (ValueError, TypeError):
            raise FilterError("Choose a product from the dropdown.") from None
        result["product"] = product
    return result


def _frame(data, config, filters):
    parsed = dates_of(data)
    frame = data.assign(ParsedDate=parsed.dt.normalize() if parsed is not None else pd.NaT)
    product = config["products"][int(filters["product"])] if filters["product"] != "" else None
    if product is not None:
        frame = frame.loc[frame["Product"].eq(product)]
    if "Price" in data:
        frame = frame.assign(NetSales=frame["Quantity"] * frame["Price"])
    return frame, product


def _period(frame, start, end):
    dates = frame["ParsedDate"]
    return frame.loc[dates.between(pd.Timestamp(start), pd.Timestamp(end))]


def _summary(frame, has_price):
    return dict(rows=len(frame), customers=int(frame["CustomerID"].nunique()),
                products=int(frame["Product"].nunique()), net_units=float(frame["Quantity"].sum()),
                net_sales=float(frame["NetSales"].sum()) if has_price else None)


def _comparison(frame, filters, config):
    """Compare equal inclusive windows or the last two observed calendar months."""
    if "NetSales" not in frame or frame.empty or not config["min_date"]:
        return None
    if filters["start"] and filters["end"]:
        start, end = date.fromisoformat(filters["start"]), date.fromisoformat(filters["end"])
        try:
            prior_end = start - timedelta(days=1)
            prior_start = start - timedelta(days=(end-start).days+1)
        except OverflowError:
            return None
        if prior_start.isoformat() < config["min_date"]:
            return None
        current, previous = _period(frame,start,end), _period(frame,prior_start,prior_end)
        label = f"{start} to {end} vs {prior_start} to {prior_end}"
    elif not filters["start"] and not filters["end"]:
        latest = frame["ParsedDate"].dropna()
        if latest.empty:
            return None
        month = latest.max().to_period("M")
        previous_month = month-1
        current = frame.loc[frame["ParsedDate"].dt.to_period("M").eq(month)]
        previous = frame.loc[frame["ParsedDate"].dt.to_period("M").eq(previous_month)]
        label = f"{month} vs {previous_month}"
    else:
        return None
    if current.empty or previous.empty:
        return None
    now, old = float(current["NetSales"].sum()), float(previous["NetSales"].sum())
    if old <= 0:
        return None
    return dict(label=label,current=now,previous=old,change=100*(now-old)/old)


def build_report(data, config, filters):
    frame, product = _frame(data, config, filters)
    has_price = "Price" in data
    comparison = _comparison(frame, filters, config)
    selected = frame
    if filters["start"]:
        selected = selected.loc[selected["ParsedDate"].ge(pd.Timestamp(filters["start"]))]
    if filters["end"]:
        selected = selected.loc[selected["ParsedDate"].le(pd.Timestamp(filters["end"]))]
    metric = "Net sales" if has_price else "Net units"
    field = "NetSales" if has_price else "Quantity"
    summary = _summary(selected, has_price)
    dated = selected.loc[selected["ParsedDate"].notna()]
    monthly = (dated.assign(Month=dated["ParsedDate"].dt.strftime("%Y-%m"))
               .groupby("Month")[field].sum().sort_index())
    products = selected.groupby("Product")[field].sum().sort_index().sort_values(ascending=False, kind="stable")
    return dict(summary=summary, metric=metric, has_price=has_price,
                product=product, filters=filters, comparison=comparison,
                monthly=[dict(label=label,value=float(value)) for label,value in monthly.tail(MONTH_LIMIT).items()],
                top=[dict(label=label,value=float(value)) for label,value in products.head(TOP_LIMIT).items()],
                months_total=len(monthly), undated=int(selected["ParsedDate"].isna().sum()),
                filtered=bool(any(filters.values())), full_rows=len(data))


def monthly_chart(report):
    if not report["monthly"]:
        return None
    rows = report["monthly"]
    fig = go.Figure(go.Bar(x=[row["label"] for row in rows], y=[row["value"] for row in rows],
                          marker_color="#4f46e5", hovertemplate="%{x}: %{y:,.2f}<extra></extra>"))
    fig.update_layout(template="plotly_white", height=330, margin=dict(l=55,r=12,t=12,b=65),
                      paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)",
                      xaxis=dict(type="category", title="Observed month", nticks=12),
                      yaxis_title=report["metric"] + (" (dataset currency)" if report["has_price"] else ""))
    return fig.to_html(full_html=False,include_plotlyjs=False,config={"responsive":True,"displayModeBar":False})


def spreadsheet_safe(value):
    """Neutralize formula-like untrusted strings without changing numeric cells."""
    if isinstance(value, str) and (value.lstrip().startswith(("=", "+", "-", "@")) or value.startswith(("\t","\r","\n"))):
        return "'" + value
    return value


def csv_bytes(rows):
    stream = io.StringIO(newline="")
    writer = csv.writer(stream)
    for row in rows:
        writer.writerow([spreadsheet_safe(value) for value in row])
    return stream.getvalue().encode("utf-8-sig")


def report_csv(report):
    s = report["summary"]
    rows = [
        ["Section","Item","Metric","Value"],
        ["Filter","Start date","Date",report["filters"]["start"] or "All"],
        ["Filter","End date","Date",report["filters"]["end"] or "All"],
        ["Filter","Product","Product",report["product"] if report["product"] is not None else "All"],
        ["KPI","Filtered data","Transaction rows",s["rows"]],
        ["KPI","Filtered data","Customers",s["customers"]],
        ["KPI","Filtered data","Products",s["products"]],
        ["KPI","Filtered data","Net units",round(s["net_units"],2)],
        ["KPI","Filtered data","Net sales (dataset currency)",round(s["net_sales"],2) if s["net_sales"] is not None else "Unavailable"],
    ]
    if report["comparison"]:
        c = report["comparison"]
        rows += [["Comparison",c["label"],"Current net sales",round(c["current"],2)],
                 ["Comparison",c["label"],"Previous net sales",round(c["previous"],2)],
                 ["Comparison",c["label"],"Change (%)",round(c["change"],2)]]
    rows += [["Monthly trend",row["label"],report["metric"],round(row["value"],2)] for row in report["monthly"]]
    rows += [["Top products",row["label"],report["metric"],round(row["value"],2)] for row in report["top"]]
    rows.append(["Note","Scope","Observed rows only; up to 60 months and 10 products. Missing months are not zero.",""])
    return csv_bytes(rows)


def segmentation_csv(segments):
    return csv_bytes([list(segments.columns), *segments.itertuples(index=False,name=None)])
