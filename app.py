"""Flask entry point for Market Insights AI, with private dataset storage."""
import os
import secrets
import uuid

from flask import Flask, jsonify, redirect, render_template, request, session, url_for
from supabase import create_client
from werkzeug.exceptions import RequestEntityTooLarge

from analytics import (MAX_FILE_BYTES, DataValidationError, parse_csv,
                       recommend_products, segment_customers)
from forecasting import generate_forecast, normalize_settings

app = Flask(__name__)
app.secret_key = os.environ.get("FLASK_SECRET_KEY")
if not app.secret_key or len(app.secret_key) < 32:
    raise RuntimeError("FLASK_SECRET_KEY must be configured with at least 32 characters.")
app.config.update(MAX_CONTENT_LENGTH=MAX_FILE_BYTES + 128 * 1024,
                  SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax",
                  SESSION_COOKIE_SECURE=bool(os.environ.get("VERCEL")))

supabase = create_client(os.environ.get("SUPABASE_URL"), os.environ.get("SUPABASE_KEY"))


@app.after_request
def protect_response(response):
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "same-origin"
    response.headers["X-Frame-Options"] = "SAMEORIGIN"
    response.headers["Cache-Control"] = "no-store"
    return response


@app.get("/healthz")
def health():
    # This is a process liveness check, not a database readiness claim.
    return jsonify(status="ok", check="application")


def sales_label(amount):
    if abs(amount) >= 10_000_000:
        return f"{amount / 10_000_000:,.2f} Cr"
    if abs(amount) >= 100_000:
        return f"{amount / 100_000:,.2f} L"
    if abs(amount) >= 1_000:
        return f"{amount / 1_000:,.2f} K"
    return f"{amount:,.2f}"


def view(message=None, status=200, **context):
    if "csrf_token" not in session:
        session["csrf_token"] = secrets.token_urlsafe(32)
    settings = normalize_settings(session.get("forecast_model", "auto"), session.get("forecast_horizon", 6))
    defaults = dict(filename=None, total_customers=None, total_products=None,
                    total_sales=None, transactions=None, preview_data=None,
                    segmentation_table=None, customers=[], selected_customer=None,
                    purchased_products=[], recommended_products=[], recommendation_message=None,
                    forecast_result=None, mapping={}, quality_notes=[], revenue_available=False,
                    forecast_model=settings[0], forecast_horizon=settings[1], message=message,
                    csrf_token=session["csrf_token"])
    defaults.update(context)
    return render_template("index.html", **defaults), status


@app.errorhandler(RequestEntityTooLarge)
def too_large(_error):
    return view("CSV uploads must be no larger than 3 MB.", 413)


@app.route("/", methods=["GET", "POST"])
def home():
    selected_customer = None
    if request.method == "POST":
        token = request.form.get("csrf_token", "")
        expected = session.get("csrf_token", "")
        if not expected or not secrets.compare_digest(expected.encode(), token.encode()):
            return view("This form has expired. Please reload the page and try again.", 400)
        file = request.files.get("csv_file")
        if file is not None:
            filename = (file.filename or "").strip()
            if not filename.lower().endswith(".csv"):
                return view("Choose a CSV file with a .csv extension.", 400)
            try:
                content = file.read(MAX_FILE_BYTES + 1)
                # Validate before committing anything to Storage.
                parse_csv(content)
            except DataValidationError as error:
                return view(str(error), 400)
            object_name = f"{uuid.uuid4()}.csv"
            try:
                supabase.storage.from_("datasets").upload(
                    object_name, content, {"content-type": "text/csv"})
            except Exception as error:
                app.logger.warning("dataset_upload_failed: %s", type(error).__name__)
                return view("The storage service could not save your dataset. Please try again shortly.", 503)
            session["csv_file"] = object_name
            session["dataset_name"] = filename[:180]
            session["forecast_model"], session["forecast_horizon"] = "auto", 6
            # Refreshing the dashboard must not upload the same CSV again.
            return redirect(url_for("home", _anchor="overview"), code=303)
        if not session.get("csv_file"):
            return view("Upload a dataset before running analytics.", 400)
        model, horizon = normalize_settings(request.form.get("forecast_model", session.get("forecast_model", "auto")),
                                            request.form.get("forecast_horizon", session.get("forecast_horizon", 6)))
        session["forecast_model"], session["forecast_horizon"] = model, horizon
        selected_customer = request.form.get("selected_customer")

    if not session.get("csv_file"):
        return view()
    try:
        # Object identifiers are generated server-side and kept in a signed session.
        object_id = session["csv_file"]
        if str(uuid.UUID(object_id.removesuffix(".csv"))) + ".csv" != object_id:
            raise ValueError("invalid object id")
        content = supabase.storage.from_("datasets").download(object_id)
    except Exception as error:
        app.logger.warning("dataset_read_failed: %s", type(error).__name__)
        return view("Your saved dataset is unavailable. Upload the CSV again or try shortly.", 503)
    try:
        data, original, mapping, notes = parse_csv(content)
    except DataValidationError as error:
        return view(str(error), 400)

    customers = sorted(data["CustomerID"].unique().tolist())
    if selected_customer not in customers:
        selected_customer = customers[0]
    purchased, recommended, rec_message = recommend_products(data, selected_customer)
    segments = segment_customers(data)
    model, horizon = normalize_settings(session.get("forecast_model", "auto"), session.get("forecast_horizon", 6))
    forecast = generate_forecast(data, "Date", "Quantity", "Price", model=model, horizon=horizon)
    revenue = "Price" in data
    return view(filename=session.get("dataset_name", "Uploaded dataset"),
                total_customers=len(customers), total_products=data["Product"].nunique(),
                total_sales=sales_label((data["Quantity"] * data["Price"]).sum()) if revenue else "Price Column Missing",
                revenue_available=revenue, transactions=len(data),
                preview_data=original.head().to_html(index=False, classes="table", border=0, escape=True),
                segmentation_table=segments.to_html(index=False, classes="table", border=0, escape=True),
                customers=customers, selected_customer=selected_customer,
                purchased_products=purchased, recommended_products=recommended,
                recommendation_message=rec_message, forecast_result=forecast,
                mapping=mapping, quality_notes=notes, forecast_model=model, forecast_horizon=horizon)


if __name__ == "__main__":
    app.run(debug=False)
