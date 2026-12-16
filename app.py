"""Flask entry point for Market Insights AI, with private dataset storage."""
import os
import re
import secrets
import uuid
import time
import threading

from flask import Flask, g, jsonify, redirect, render_template, request, session, url_for
from supabase import create_client
from werkzeug.exceptions import RequestEntityTooLarge

from analytics import (MAX_FILE_BYTES, DataValidationError, parse_csv,
                       recommend_products)
from intelligence import customer_analysis, recommendation_evaluation, business_insights
from forecasting import generate_forecast, normalize_settings
from reliability import (ForecastCache, MANAGED, active, cleanup, client_hash, quota,
                         register, remove_dataset, valid_object)

app = Flask(__name__)
app.secret_key = os.environ.get("FLASK_SECRET_KEY")
if not app.secret_key or len(app.secret_key) < 32:
    raise RuntimeError("FLASK_SECRET_KEY must be configured with at least 32 characters.")
app.config.update(MAX_CONTENT_LENGTH=MAX_FILE_BYTES + 128 * 1024,
                  SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax",
                  SESSION_COOKIE_SECURE=bool(os.environ.get("VERCEL")))

supabase = create_client(os.environ.get("SUPABASE_URL"), os.environ.get("SUPABASE_KEY"))
forecast_cache = ForecastCache()
cleanup_lock = threading.Lock()
next_cleanup_check = 0.0


@app.before_request
def security_context():
    g.csp_nonce = secrets.token_urlsafe(24)


@app.after_request
def protect_response(response):
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "same-origin"
    response.headers["X-Frame-Options"] = "SAMEORIGIN"
    response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; "
        f"script-src 'self' 'nonce-{g.csp_nonce}' https://cdn.jsdelivr.net https://cdn.plot.ly; "
        "style-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net https://fonts.googleapis.com; "
        "font-src 'self' https://fonts.gstatic.com https://cdn.jsdelivr.net; "
        "img-src 'self' data: blob:; connect-src 'self'; worker-src 'self' blob:; "
        "object-src 'none'; base-uri 'self'; frame-ancestors 'self'; form-action 'self'"
    )
    response.headers["Cache-Control"] = ("public, max-age=3600" if request.endpoint == "static"
                                         and response.status_code in (200, 304) else "no-store")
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
                    forecast_result=None, segment_meta=None, rec_eval=None, insights=None, mapping={}, quality_notes=[], revenue_available=False,
                    forecast_model=settings[0], forecast_horizon=settings[1], message=message,
                    csrf_token=session["csrf_token"], has_dataset=bool(session.get("csv_file")))
    defaults.update(context)
    return render_template("index.html", **defaults), status


@app.errorhandler(RequestEntityTooLarge)
def too_large(_error):
    return view("CSV uploads must be no larger than 3 MB.", 413)


def clear_session_dataset():
    for key in ("csv_file", "dataset_name", "forecast_model", "forecast_horizon"):
        session.pop(key, None)


def enforce_quota(action):
    try:
        allowed, retry_after = quota(supabase, client_hash(request, app.secret_key), action)
    except Exception as error:
        app.logger.warning("quota_service_failed: %s", type(error).__name__)
        return view("The request protection service is temporarily unavailable. Please try again shortly.", 503)
    if not allowed:
        response, status = view("Too many requests. Please wait before trying again.", 429)
        return response, status, {"Retry-After": str(retry_after)}
    return None


def run_cleanup():
    global next_cleanup_check
    with cleanup_lock:
        if time.monotonic() < next_cleanup_check:
            return
        next_cleanup_check = time.monotonic() + 60
    try:
        cleanup(supabase)
    except Exception as error:
        app.logger.warning("dataset_cleanup_failed: %s", type(error).__name__)


@app.get("/api/maintenance")
def maintenance():
    """Ready for an authenticated scheduler when production is approved."""
    secret = os.environ.get("CRON_SECRET") or ""
    header = request.headers.get("Authorization", "")
    if len(secret) < 32 or not secrets.compare_digest(header.encode(), f"Bearer {secret}".encode()):
        return jsonify(status="unauthorized"), 401
    try:
        return jsonify(status="ok", removed=cleanup(supabase))
    except Exception as error:
        app.logger.warning("scheduled_cleanup_failed: %s", type(error).__name__)
        return jsonify(status="unavailable"), 503


@app.route("/", methods=["GET", "POST"])
def home():
    selected_customer = None
    if request.method == "POST":
        token = request.form.get("csrf_token", "")
        expected = session.get("csrf_token", "")
        if not expected or not secrets.compare_digest(expected.encode(), token.encode()):
            return view("This form has expired. Please reload the page and try again.", 400)
        if request.form.get("action") == "clear":
            object_name = session.get("csv_file")
            if object_name and valid_object(object_name):
                try:
                    remove_dataset(supabase, object_name)
                except Exception as error:
                    app.logger.warning("dataset_remove_failed: %s", type(error).__name__)
                    return view("Could not delete the dataset. Please retry; your dataset has not been cleared.", 503)
                forecast_cache.invalidate(object_name)
            clear_session_dataset()
            return redirect(url_for("home", _anchor="overview"), code=303)
        file = request.files.get("csv_file")
        if file is not None:
            if (limited := enforce_quota("upload")) is not None:
                return limited
            filename = (file.filename or "").strip()
            if not filename.lower().endswith(".csv"):
                return view("Choose a CSV file with a .csv extension.", 400)
            try:
                content = file.read(MAX_FILE_BYTES + 1)
                # Validate before committing anything to Storage.
                parse_csv(content)
            except DataValidationError as error:
                return view(str(error), 400)
            object_name = f"managed/{uuid.uuid4()}.csv"
            try:
                register(supabase, object_name)
                supabase.storage.from_("datasets").upload(
                    object_name, content, {"content-type": "text/csv"})
            except Exception as error:
                app.logger.warning("dataset_upload_failed: %s", type(error).__name__)
                # A registered-but-incomplete upload is swept after expiry.
                return view("The storage service could not save your dataset. Please try again shortly.", 503)
            previous = session.get("csv_file")
            if isinstance(previous, str) and MANAGED.fullmatch(previous):
                try:
                    remove_dataset(supabase, previous)
                except Exception as error:
                    app.logger.warning("previous_dataset_remove_failed: %s", type(error).__name__)
                forecast_cache.invalidate(previous)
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

    # All visitors help drive bounded maintenance; only one worker may sweep per window.
    run_cleanup()
    if not session.get("csv_file"):
        return view()
    if (limited := enforce_quota("analytics")) is not None:
        return limited
    try:
        # Object identifiers are generated server-side and kept in a signed session.
        object_id = session["csv_file"]
        if not active(supabase, object_id):
            forecast_cache.invalidate(object_id)
            clear_session_dataset()
            return view("Your dataset has expired or was removed. Please upload it again.")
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
    segments, segment_meta, activity = customer_analysis(data)
    insights = business_insights(data, activity)
    rec_eval = forecast_cache.get_or_compute(
        (object_id, "recommendation-validation"), lambda: recommendation_evaluation(data))
    model, horizon = normalize_settings(session.get("forecast_model", "auto"), session.get("forecast_horizon", 6))
    forecast = forecast_cache.get_or_compute(
        (object_id, model, horizon),
        lambda: generate_forecast(data, "Date", "Quantity", "Price", model=model, horizon=horizon))
    # Never cache a per-response nonce. Plotly's internally generated scripts need it.
    if forecast.get("chart"):
        forecast = dict(forecast, chart=re.sub(r"<script\b", f'<script nonce="{g.csp_nonce}"', forecast["chart"]))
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
                mapping=mapping, quality_notes=notes, forecast_model=model, forecast_horizon=horizon,
                segment_meta=segment_meta, rec_eval=rec_eval, insights=insights)


if __name__ == "__main__":
    app.run(debug=False)
