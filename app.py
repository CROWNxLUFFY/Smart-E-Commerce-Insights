from flask import Flask, render_template, request, session
import pandas as pd
from sklearn.cluster import KMeans
from mlxtend.frequent_patterns import apriori, association_rules
from forecasting import generate_forecast, normalize_settings
import os
import uuid
from io import BytesIO
from supabase import create_client

app = Flask(__name__)
app.secret_key = os.environ.get("FLASK_SECRET_KEY")
if not app.secret_key or len(app.secret_key) < 32:
    raise RuntimeError("FLASK_SECRET_KEY must be configured with at least 32 characters.")
SUPABASE_URL = os.environ.get("SUPABASE_URL")
SUPABASE_KEY = os.environ.get("SUPABASE_KEY")

supabase = create_client(
    SUPABASE_URL,
    SUPABASE_KEY
)

# Auto Detect Columns
def detect_column(columns, keywords):
    for col in columns:
        for key in keywords:
            if key in col.lower():
                return col
    return None

# Dynamic Labels
def get_dynamic_labels(k):
    label_sets = {
        2: ["Low Value", "High Value"],
        3: ["Low Value", "Medium Value", "High Value"],
        4: ["Very Low","Low","High","Very High"],
        5: ["Very Low","Low","Medium","High","Very High"]
    }

    return label_sets.get(
        k,
        [f"Segment {i+1}" for i in range(k)]
    )

@app.route("/", methods=["GET", "POST"])
def home():

    filename = None
    total_customers = None
    total_products = None
    total_sales = None
    transactions = None

    preview_data = None
    segmentation_table = None
    message = None

    customers = []
    selected_customer = None
    purchased_products = []
    recommended_products = []
    forecast_result = None
    df = None
    date_col = quantity_col = price_col = None
    forecast_model, forecast_horizon = normalize_settings(
        request.form.get("forecast_model", session.get("forecast_model", "auto")),
        request.form.get("forecast_horizon", session.get("forecast_horizon", 6))
    )
    if request.method == "POST":
        session["forecast_model"] = forecast_model
        session["forecast_horizon"] = forecast_horizon

    # CUSTOMER RECOMMENDATION BUTTON
    if request.method == "POST" and ("selected_customer" in request.form or "forecast_action" in request.form) and "csv_file" in session:

        selected_customer = request.form.get("selected_customer")

        if "csv_file" in session:

            csv_filename = session["csv_file"]

            response = supabase.storage.from_("datasets").download(csv_filename)

            df = pd.read_csv(BytesIO(response))

            filename = session.get("dataset_name", "Uploaded Dataset")

            columns = df.columns.tolist()
            price_col = detect_column(
                columns,
                ["price", "amount", "cost", "value"]
            )

            date_col = detect_column(
                columns,
                ["date", "timestamp", "time"]
            )

            customer_col = detect_column(
                columns,
                ["customer", "user", "client"]
            )

            product_col = detect_column(
                columns,
                ["product", "item", "sku"]
            )

            quantity_col = detect_column(
                columns,
                ["quantity", "qty", "count"]
            )
            if customer_col and product_col and quantity_col:
                customers = sorted(
                    df[customer_col]
                    .astype(str)
                    .unique()
                    .tolist()
                )
                total_customers = df[customer_col].nunique()
                total_products = df[product_col].nunique()

                if price_col:
                    sales_amount = (
                        df[quantity_col] * df[price_col]
                    ).sum()

                    if sales_amount >= 10000000:
                        total_sales = f"₹ {sales_amount/10000000:.2f} Cr"

                    elif sales_amount >= 100000:
                        total_sales = f"₹ {sales_amount/100000:.2f} L"

                    elif sales_amount >= 1000:
                        total_sales = f"₹ {sales_amount/1000:.2f} K"

                    else:
                        total_sales = f"₹ {sales_amount:.2f}"

                if not price_col:
                    total_sales = "Price Column Missing"

                transactions = len(df)

                preview_data = (
                    df.head()
                    .to_html(index=False)
                )

                if selected_customer in customers:
                    purchased_products = (
                        df[
                            df[customer_col]
                            .astype(str)
                            == selected_customer
                        ][product_col]
                        .unique()
                        .tolist()
                    )

                    basket = (
                        df.groupby(
                            [customer_col, product_col]
                        )[quantity_col]
                        .sum()
                        .unstack()
                        .fillna(0)
                    )

                    basket = basket > 0

                    frequent_items = apriori(
                        basket,
                        min_support=0.05,
                        use_colnames=True
                    )

                    if not frequent_items.empty:

                        rules = association_rules(
                            frequent_items,
                            metric="confidence",
                            min_threshold=0.6
                        )

                        rec = set()

                        for _, row in rules.iterrows():

                            if row["antecedents"].issubset(
                                purchased_products
                            ):
                                rec.update(
                                    row["consequents"]
                                )

                        recommended_products = list(
                            rec - set(purchased_products)
                        )
                if price_col:

                    cust_features = (
                        df.groupby(customer_col)
                        .agg({
                            quantity_col: "sum",
                            price_col: "sum"
                        })
                        .reset_index()
                    )

                    if len(cust_features) >= 3:

                        kmeans = KMeans(
                            n_clusters=min(5, len(cust_features)),
                            random_state=42,
                            n_init=10
                        )

                        cust_features["Cluster"] = (
                            kmeans.fit_predict(
                                cust_features[
                                    [quantity_col, price_col]
                                ]
                            )
                        )

                        cluster_order = (
                            cust_features
                            .groupby("Cluster")[price_col]
                            .mean()
                            .sort_values()
                            .index
                        )

                        labels = get_dynamic_labels(
                            kmeans.n_clusters
                        )

                        mapping = {
                            cluster_order[i]: labels[i]
                            for i in range(
                                len(cluster_order)
                            )
                        }

                        cust_features["Segment"] = (
                            cust_features["Cluster"]
                            .map(mapping)
                        )

                        segmentation_table = (
                            cust_features[
                                [
                                    customer_col,
                                    quantity_col,
                                    price_col,
                                    "Segment"
                                ]
                            ]
                            .to_html(index=False)
                        )

            else:
                message = "Required columns could not be detected."

    # FILE UPLOAD
    elif request.method == "POST":

        file = request.files.get("csv_file")

        if file and file.filename.endswith(".csv"):

            file_content = file.read()

            df = pd.read_csv(BytesIO(file_content))

            unique_filename = f"{uuid.uuid4()}.csv"

            supabase.storage.from_("datasets").upload(
                unique_filename,
                file_content,
                {"content-type": "text/csv"}
            )

            session["csv_file"] = unique_filename

            filename = file.filename
            session["dataset_name"] = filename

            columns = df.columns.tolist()

            customer_col = detect_column(
                columns,
                ["customer", "user", "client"]
            )

            product_col = detect_column(
                columns,
                ["product", "item", "sku"]
            )

            quantity_col = detect_column(
                columns,
                ["quantity", "qty", "count"]
            )

            price_col = detect_column(
                columns,
                ["price", "amount", "cost", "value"]
            )
            date_col = detect_column(
                columns,
                ["date", "timestamp", "time"]
            )

            if customer_col and product_col and quantity_col:

                customers = sorted(
                    df[customer_col]
                    .astype(str)
                    .unique()
                    .tolist()
                )

                total_customers = (
                    df[customer_col]
                    .nunique()
                )

                total_products = (
                    df[product_col]
                    .nunique()
                )

                if price_col:

                    sales_amount = (
                        df[quantity_col] * df[price_col]
                    ).sum()

                    if sales_amount >= 10000000:
                        total_sales = f"₹ {sales_amount/10000000:.2f} Cr"

                    elif sales_amount >= 100000:
                        total_sales = f"₹ {sales_amount/100000:.2f} L"

                    elif sales_amount >= 1000:
                        total_sales = f"₹ {sales_amount/1000:.2f} K"

                    else:
                        total_sales = f"₹ {sales_amount:.2f}"

                else:

                    total_sales = (
                        "Price Column Missing"
                    )

                transactions = len(df)

                preview_data = (
                    df.head()
                    .to_html(index=False)
                )

                if price_col:

                    cust_features = (
                        df.groupby(customer_col)
                        .agg({
                            quantity_col: "sum",
                            price_col: "sum"
                        })
                        .reset_index()
                    )

                    if len(cust_features) >= 3:

                        kmeans = KMeans(
                            n_clusters=min(5, len(cust_features)),
                            random_state=42,
                            n_init=10
                        )

                        cust_features["Cluster"] = (
                            kmeans.fit_predict(
                                cust_features[
                                    [
                                        quantity_col,
                                        price_col
                                    ]
                                ]
                            )
                        )

                        cluster_order = (
                            cust_features
                            .groupby("Cluster")
                            [price_col]
                            .mean()
                            .sort_values()
                            .index
                        )

                        labels = get_dynamic_labels(kmeans.n_clusters)

                        mapping = {
                            cluster_order[i]:
                            labels[i]
                            for i in range(
                                len(cluster_order)
                            )
                        }

                        cust_features["Segment"] = (
                            cust_features["Cluster"]
                            .map(mapping)
                        )

                        segmentation_table = (
                            cust_features[
                                [
                                    customer_col,
                                    quantity_col,
                                    price_col,
                                    "Segment"
                                ]
                            ]
                            .to_html(index=False)
                        )
            else:

                message = (
                    "Required columns could not be detected."
                )

    if df is not None:
        forecast_result = generate_forecast(
            df, date_col, quantity_col, price_col,
            model=forecast_model, horizon=forecast_horizon
        )

    return render_template(
        "index.html",
        filename=filename,
        total_customers=total_customers,
        total_products=total_products,
        total_sales=total_sales,
        transactions=transactions,
        preview_data=preview_data,
        segmentation_table=segmentation_table,
        customers=customers,
        selected_customer=selected_customer,
        purchased_products=purchased_products,
        recommended_products=recommended_products,
        message=message,
        forecast_result=forecast_result,
        forecast_model=forecast_model,
        forecast_horizon=forecast_horizon
    )

if __name__ == "__main__":
    app.run(debug=True)