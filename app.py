"""Flask entry point for Market Insights AI, with private dataset storage."""
import os
import hashlib
import re
import secrets
import uuid
import time
import threading

from flask import Flask, g, jsonify, redirect, render_template, request, session, url_for
from supabase import create_client
from plotly.offline import get_plotlyjs_version
from werkzeug.exceptions import RequestEntityTooLarge

from analytics import (MAX_FILE_BYTES, DataValidationError, parse_csv,
                       recommend_products)
from intelligence import customer_analysis, recommendation_evaluation, business_insights
from data_quality import quality_summary
from forecasting import generate_forecast, normalize_settings
from reporting import (EMPTY_FILTERS, FilterError, build_report, filter_config,
                       monthly_chart, report_csv, segmentation_csv, validate_filters)
from reliability import (AnalyticsCache, MANAGED, active, cleanup, client_hash, quota,
                         register, remove_dataset, require_private_bucket, storage_settings, valid_object)

app = Flask(__name__)
app.secret_key = os.environ.get("FLASK_SECRET_KEY")
if not app.secret_key or len(app.secret_key) < 32:
    raise RuntimeError("FLASK_SECRET_KEY must be configured with at least 32 characters.")
app.config.update(MAX_CONTENT_LENGTH=MAX_FILE_BYTES + 128 * 1024,
                  SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax",
                  SESSION_COOKIE_SECURE=bool(os.environ.get("VERCEL")))

supabase_url, supabase_key, DATASET_BUCKET = storage_settings(os.environ)
supabase = create_client(supabase_url, supabase_key)
analytics_cache = AnalyticsCache()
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
                    forecast_result=None, segment_meta=None, rec_eval=None, insights=None, mapping={}, quality_notes=[], quality=None, revenue_available=False,
                    forecast_model=settings[0], forecast_horizon=settings[1], message=message,
                    bi_report=None, bi_config=None, bi_error=None, monthly_chart=None, segment_total=0,
                    customer_input=False, plotly_version=get_plotlyjs_version(), recommendation_input_error=None, purchased_total=0,
                    csrf_token=session["csrf_token"], has_dataset=bool(session.get("csv_file")))
    defaults.update(context)
    return render_template("index.html", **defaults), status


@app.errorhandler(RequestEntityTooLarge)
def too_large(_error):
    return view("CSV uploads must be no larger than 3 MB.", 413)


def clear_session_dataset():
    for key in ("csv_file", "dataset_name", "forecast_model", "forecast_horizon", "bi_filters", "selected_customer_index"):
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
        cleanup(supabase, DATASET_BUCKET)
    except Exception as error:
        app.logger.warning("dataset_cleanup_failed: %s", type(error).__name__)


@app.get("/api/maintenance")
def maintenance():
    """Authenticated daily production cleanup; also available for manual maintenance."""
    secret = os.environ.get("CRON_SECRET") or ""
    header = request.headers.get("Authorization", "")
    if len(secret) < 32 or not secrets.compare_digest(header.encode(), f"Bearer {secret}".encode()):
        return jsonify(status="unauthorized"), 401
    try:
        return jsonify(status="ok", removed=cleanup(supabase, DATASET_BUCKET))
    except Exception as error:
        app.logger.warning("scheduled_cleanup_failed: %s", type(error).__name__)
        return jsonify(status="unavailable"), 503


def nonce_chart(chart):
    return re.sub(r"<script\b", f'<script nonce="{g.csp_nonce}"', chart)


def csv_attachment(payload, filename):
    return app.response_class(payload, mimetype="text/csv",
                              headers={"Content-Disposition": f'attachment; filename="{filename}"'})


def customer_recommendations(data, customer):
    purchased, recommended, message = recommend_products(data, customer)
    return purchased[:200], len(purchased), recommended, message


def full_dataset_analysis(data, original, mapping):
    """Compute full-history outputs once; no raw CSV or DataFrame retained by cache."""
    segments, meta, activity = customer_analysis(data)
    return dict(segmentation_table=segments.head(1000).to_html(
                    index=False, classes="table", border=0, escape=True),
                segment_total=len(segments), segment_meta=meta,
                insights=business_insights(data, activity),
                quality=quality_summary(data, original, mapping))


@app.route("/", methods=["GET", "POST"])
def home():
    selected_customer = None
    action = ""
    if request.method == "POST":
        token = request.form.get("csrf_token", "")
        expected = session.get("csrf_token", "")
        if not expected or not secrets.compare_digest(expected.encode(), token.encode()):
            return view("This form has expired. Please reload the page and try again.", 400)
        action = request.form.get("action", "")
        if action == "clear":
            object_name = session.get("csv_file")
            if object_name and valid_object(object_name):
                try:
                    remove_dataset(supabase, object_name, DATASET_BUCKET)
                except Exception as error:
                    app.logger.warning("dataset_remove_failed: %s", type(error).__name__)
                    return view("Could not delete the dataset. Please retry; your dataset has not been cleared.", 503)
                analytics_cache.invalidate(object_name)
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
                require_private_bucket(supabase, DATASET_BUCKET)
                register(supabase, object_name)
                supabase.storage.from_(DATASET_BUCKET).upload(
                    object_name, content, {"content-type": "text/csv"})
            except Exception as error:
                app.logger.warning("dataset_upload_failed: %s", type(error).__name__)
                # A registered-but-incomplete upload is swept after expiry.
                return view("The storage service could not save your dataset. Please try again shortly.", 503)
            previous = session.get("csv_file")
            if isinstance(previous, str) and MANAGED.fullmatch(previous):
                try:
                    remove_dataset(supabase, previous, DATASET_BUCKET)
                except Exception as error:
                    app.logger.warning("previous_dataset_remove_failed: %s", type(error).__name__)
                analytics_cache.invalidate(previous)
            session["csv_file"] = object_name
            session["dataset_name"] = filename[:180]
            session["forecast_model"], session["forecast_horizon"] = "auto", 6
            session.pop("bi_filters", None)
            session.pop("selected_customer_index", None)
            # Refreshing the dashboard must not upload the same CSV again.
            return redirect(url_for("home", _anchor="overview"), code=303)
        if not session.get("csv_file"):
            return view("Upload a dataset before running analytics.", 400)
        model, horizon = normalize_settings(request.form.get("forecast_model", session.get("forecast_model", "auto")),
                                            request.form.get("forecast_horizon", session.get("forecast_horizon", 6)))
        session["forecast_model"], session["forecast_horizon"] = model, horizon
        selected_customer = request.form.get("selected_customer")

    # A new visitor can load the landing page and public sample report without
    # contacting Supabase. Actual analytics drive bounded maintenance.
    if not session.get("csv_file"):
        return view()
    run_cleanup()
    if (limited := enforce_quota("analytics")) is not None:
        return limited
    try:
        # Object identifiers are generated server-side and kept in a signed session.
        object_id = session["csv_file"]
        if not active(supabase, object_id):
            analytics_cache.invalidate(object_id)
            clear_session_dataset()
            return view("Your dataset has expired or was removed. Please upload it again.")
        content = supabase.storage.from_(DATASET_BUCKET).download(object_id)
    except Exception as error:
        app.logger.warning("dataset_read_failed: %s", type(error).__name__)
        return view("Your saved dataset is unavailable. Upload the CSV again or try shortly.", 503)
    try:
        data, original, mapping, notes = parse_csv(content)
    except DataValidationError as error:
        return view(str(error), 400)

    # Download and validate before cache use (even on warm workers).
    # Include object identity and a content digest so changed bytes cannot reuse old results.
    cache_key = (object_id, hashlib.sha256(content).hexdigest())
    bi_config = filter_config(data)
    try:
        filters = validate_filters(session.get("bi_filters", EMPTY_FILTERS), bi_config)
    except FilterError:
        filters = dict(EMPTY_FILTERS)
        session.pop("bi_filters", None)
    bi_error = None
    if action == "bi_filter":
        try:
            filters = validate_filters({
                "start":request.form.get("bi_start",""),
                "end":request.form.get("bi_end",""),
                "product":request.form.get("bi_product","")
            }, bi_config)
            session["bi_filters"] = filters
        except FilterError as error:
            bi_error = str(error)
    elif action == "bi_reset":
        filters = dict(EMPTY_FILTERS)
        session.pop("bi_filters", None)

    if action == "segment_csv":
        segments, _, _ = customer_analysis(data)
        payload = segmentation_csv(segments)
        if len(payload) > 3 * 1024 * 1024:
            return view("The segmentation export is too large. Use a smaller dataset.", 413)
        return csv_attachment(payload, "customer_segmentation.csv")

    bi_report = build_report(data, bi_config, filters)
    if action == "bi_csv":
        return csv_attachment(report_csv(bi_report), "market_insights_report.csv")
    if action == "bi_print":
        return render_template("report.html", report=bi_report,
                               filename=session.get("dataset_name", "Uploaded dataset"), sample=False)
    trend_chart = monthly_chart(bi_report)
    if trend_chart:
        trend_chart = nonce_chart(trend_chart)
    
    customers = sorted(data["CustomerID"].unique().tolist())
    previous_index = session.get("selected_customer_index", 0)
    previous_selection = customers[previous_index] if type(previous_index) is int and 0 <= previous_index < len(customers) else customers[0]
    recommendation_input_error = None
    if selected_customer is not None and selected_customer not in customers:
        recommendation_input_error = "Customer ID not found. Enter an exact ID from your dataset."
    if selected_customer not in customers:
        selected_customer = previous_selection if previous_selection in customers else customers[0]
    customer_index = customers.index(selected_customer)
    session["selected_customer_index"] = customer_index
    purchased, purchased_total, recommended, rec_message = analytics_cache.get_or_compute(
        (*cache_key, "recommendations", customer_index), lambda: customer_recommendations(data, selected_customer))
    full = analytics_cache.get_or_compute(
        (*cache_key, "full-analysis"), lambda: full_dataset_analysis(data, original, mapping))
    rec_eval = analytics_cache.get_or_compute(
        (*cache_key, "recommendation-validation"), lambda: recommendation_evaluation(data))
    model, horizon = normalize_settings(session.get("forecast_model", "auto"), session.get("forecast_horizon", 6))
    forecast = analytics_cache.get_or_compute(
        (*cache_key, "forecast", model, horizon),
        lambda: generate_forecast(data, "Date", "Quantity", "Price", model=model, horizon=horizon))
    # Never cache a per-response nonce. Plotly's internally generated scripts need it.
    if forecast.get("chart"):
        forecast = dict(forecast, chart=nonce_chart(forecast["chart"]))
    revenue = "Price" in data
    return view(status=400 if bi_error or recommendation_input_error else 200, filename=session.get("dataset_name", "Uploaded dataset"),
                total_customers=len(customers), total_products=data["Product"].nunique(),
                total_sales=sales_label((data["Quantity"] * data["Price"]).sum()) if revenue else "Price Column Missing",
                revenue_available=revenue, transactions=len(data),
                preview_data=original.head().to_html(index=False, classes="table", border=0, escape=True),
                segmentation_table=full["segmentation_table"],
                segment_total=full["segment_total"], customer_input=len(customers)>1000,
                customers=customers[:1000], selected_customer=selected_customer,
                purchased_products=purchased, purchased_total=purchased_total, recommended_products=recommended,
                recommendation_input_error=recommendation_input_error,
                recommendation_message=rec_message, forecast_result=forecast,
                mapping=mapping, quality_notes=notes, quality=full["quality"], forecast_model=model, forecast_horizon=horizon,
                segment_meta=full["segment_meta"], rec_eval=rec_eval, insights=full["insights"],
                bi_report=bi_report, bi_config=bi_config, bi_error=bi_error, monthly_chart=trend_chart)


if __name__ == "__main__":
    app.run(debug=False)
