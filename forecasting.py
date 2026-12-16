"""Bounded monthly sales forecasting for Market Insights AI."""

import warnings

import numpy as np
import pandas as pd
import plotly.graph_objects as go
from statsmodels.tsa.arima.model import ARIMA
from statsmodels.tsa.statespace.sarimax import SARIMAX

MODELS = ("auto", "arima", "sarima", "naive", "seasonal_naive")
HORIZONS = (3, 6, 12)
MIN_HISTORY = {"arima": 6, "sarima": 24, "naive": 6, "seasonal_naive": 12}
MODEL_LABELS = {"arima":"ARIMA", "sarima":"SARIMA", "naive":"Naive baseline",
                "seasonal_naive":"Seasonal naive"}
# Two non-overlapping, three-month backtests. For seasonal models this
# requires 24 months of training plus 6 months of validation.
VALIDATION_HORIZON = 3


def normalize_settings(model, horizon):
    model = model if model in MODELS else "auto"
    try:
        horizon = int(horizon)
    except (TypeError, ValueError):
        horizon = 6
    return model, horizon if horizon in HORIZONS else 6


class ForecastDataError(ValueError):
    """User-facing sales-history validation error."""


def monthly_sales(df, date_col, quantity_col, price_col):
    if not all(c in df.columns for c in (date_col, quantity_col, price_col)):
        raise ForecastDataError("Forecasting requires a date, quantity and unit-price column.")
    dates = pd.to_datetime(df[date_col], errors="coerce", format="mixed", utc=True).dt.tz_localize(None)
    qty = pd.to_numeric(df[quantity_col], errors="coerce")
    price = pd.to_numeric(df[price_col], errors="coerce")
    revenue = qty * price
    valid = dates.notna() & np.isfinite(qty) & np.isfinite(price) & np.isfinite(revenue)
    excluded = int((~valid).sum())
    if not valid.any():
        raise ForecastDataError("No valid dated sales records were found.")
    rows = pd.DataFrame({"month": dates[valid].dt.to_period("M"), "sales": revenue[valid]})
    series = rows.groupby("month")["sales"].sum().sort_index()
    series.index = series.index.to_timestamp()
    series = series.asfreq("MS")
    if series.isna().any():
        raise ForecastDataError("Sales history has missing months. Supply complete monthly records or explicit zero-sales records; missing months are not assumed to be zero.")
    note = (
        f"{excluded} invalid dated or numeric record(s) were excluded from the forecast."
        if excluded else None
    )
    return series.astype(float), note


def _fit(series, name):
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        if name == "sarima":
            # Restrict the seasonal order to limit fit cost and overparameterization.
            fit = SARIMAX(series, order=(1, 1, 1), seasonal_order=(0, 1, 1, 12)).fit(
                disp=False, maxiter=60
            )
        else:
            fit = ARIMA(series, order=(1, 1, 1)).fit(method_kwargs={"maxiter": 60})
    if not getattr(fit, "mle_retvals", {}).get("converged", True):
        raise ValueError("Model did not converge.")
    return fit


def _baseline(series, name, horizon):
    if name == "seasonal_naive":
        return np.resize(series.iloc[-12:].to_numpy(dtype=float), horizon)
    return np.repeat(float(series.iloc[-1]), horizon)


def _backtest(series, name, require_complete=False, starts=None):
    """Expanding-window holdouts, same target months for both eligible models."""
    errors = []
    windows = 0
    for start in ((len(series) - 6, len(series) - 3) if starts is None else starts):
        if start < MIN_HISTORY[name]:
            continue
        try:
            training = series.iloc[:start]
            if name in ("naive", "seasonal_naive"):
                pred = _baseline(training, name, VALIDATION_HORIZON)
            else:
                fit = _fit(training, name)
                pred = np.asarray(fit.forecast(steps=VALIDATION_HORIZON), dtype=float)
            truth = series.iloc[start:start + VALIDATION_HORIZON].to_numpy()
            if not np.isfinite(pred).all():
                raise ValueError("Model produced non-finite validation predictions.")
        except Exception:
            if require_complete:
                raise
            continue
        errors.extend(truth - pred)
        windows += 1
    if not errors:
        return None
    errors = np.asarray(errors)
    return dict(model=MODEL_LABELS[name], key=name, mae=float(np.mean(np.abs(errors))),
                rmse=float(np.sqrt(np.mean(errors ** 2))), observations=len(errors),
                windows=windows)


def _prediction(series, name, horizon):
    if name in ("naive", "seasonal_naive"):
        index = pd.date_range(series.index[-1] + pd.offsets.MonthBegin(1), periods=horizon, freq="MS")
        return pd.Series(_baseline(series, name, horizon), index=index), None, None
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        forecast = _fit(series, name).get_forecast(steps=horizon)
        mean = np.asarray(forecast.predicted_mean, dtype=float)
        interval = np.asarray(forecast.conf_int(alpha=0.05), dtype=float)
    if not np.isfinite(mean).all() or not np.isfinite(interval).all():
        raise ValueError("Model produced non-finite predictions.")
    index = pd.date_range(series.index[-1] + pd.offsets.MonthBegin(1), periods=horizon, freq="MS")
    return pd.Series(mean, index=index), pd.Series(interval[:, 0], index=index), pd.Series(interval[:, 1], index=index)


def _chart(history, predicted, lower, upper, model):
    fig = go.Figure()
    fig.add_scatter(x=history.index, y=history.values, mode="lines+markers",
                    name="Historical sales", line=dict(color="#4F46E5", width=3))
    if lower is not None:
        fig.add_scatter(x=upper.index, y=upper.values, mode="lines",
                        line=dict(width=0), showlegend=False, hoverinfo="skip")
        fig.add_scatter(x=lower.index, y=lower.values, mode="lines",
                        fill="tonexty", fillcolor="rgba(6,182,212,0.16)",
                        line=dict(width=0), name="95% prediction interval", hoverinfo="skip")
    # Connect at the last historical point without plotting it as a forecast month.
    fig.add_scatter(x=[history.index[-1], *predicted.index],
                    y=[history.iloc[-1], *predicted.values], mode="lines+markers",
                    name=f"{model} forecast", line=dict(color="#06B6D4", width=3, dash="dash"))
    fig.update_layout(template="plotly_white", height=480, hovermode="x unified",
                      xaxis_title="Month", yaxis_title="Sales (dataset currency)",
                      paper_bgcolor="rgba(0,0,0,0)", margin=dict(l=55, r=20, t=25, b=55))
    return fig.to_html(full_html=False, include_plotlyjs="cdn",
                       config={"responsive": True, "displaylogo": False, "modeBarButtonsToRemove": ["sendDataToCloud", "lasso2d", "select2d"]})


def generate_forecast(df, date_col, quantity_col, price_col, model="auto", horizon=6):
    """Return chart, selected model, validation scores and clear limitations."""
    model, horizon = normalize_settings(model, horizon)
    result = dict(chart=None, message=None, model=None, scores=[], months=0,
                  horizon=horizon, notes=[])
    try:
        series, note = monthly_sales(df, date_col, quantity_col, price_col)
    except ForecastDataError as exc:
        result["message"] = str(exc)
        return result
    except Exception:
        result["message"] = "The date or sales columns could not be parsed."
        return result
    n = len(series)
    result["months"] = n
    if note:
        result["notes"].append(note)
    if n < MIN_HISTORY["arima"]:
        result["message"] = "At least 6 consecutive months of sales are required for ARIMA."
        return result
    if model == "sarima" and n < MIN_HISTORY["sarima"]:
        result["message"] = "Annual SARIMA requires at least 24 consecutive months. Choose ARIMA or Automatic."
        return result

    if model == "seasonal_naive" and n < 12:
        result["message"] = "Seasonal naive needs at least 12 consecutive months."
        return result

    # Select a common set of evaluation months. Manual models may use one window
    # on short histories; all compared baselines use exactly those same months.
    statistical = ["arima"] if model == "auto" else [model]
    if model == "auto" and n >= 30:
        statistical.append("sarima")
    elif model == "auto":
        result["notes"].append("Annual SARIMA enters the automatic comparison with 30 months (24 training and 6 validation).")
    candidates = statistical + ["naive"]
    if n >= 18 or model == "seasonal_naive":
        candidates.append("seasonal_naive")
    candidates = list(dict.fromkeys(candidates))
    if model != "auto":
        # For manual SARIMA with 27-29 months, compare using only its single
        # eligible target window; never compare scores from different months.
        minimum = MIN_HISTORY[model]
    else:
        minimum = 6
    starts = [start for start in (n-6,n-3) if start >= minimum]
    scored = []
    for candidate in candidates:
        try:
            score = _backtest(series, candidate, require_complete=True, starts=starts)
            if score is not None and score["windows"] == len(starts):
                scored.append(score)
                if score["windows"] == 1:
                    result["notes"].append(f"{candidate.upper()} was validated on just one 3-month window.")
            else:
                result["notes"].append(f"{candidate.upper()} does not have a usable separate validation window (insufficient history or unstable model fit).")
        except Exception:
            result["notes"].append(f"{candidate.upper()} could not complete stable validation.")
    result["scores"] = sorted(scored, key=lambda score: score["rmse"])

    # In automatic mode both candidates are tested on identical holdouts,
    # and lower RMSE wins. If the preferred fit fails, try the other candidate.
    ranked = [s["key"] for s in result["scores"]]
    if model == "auto":
        ranked += [c for c in candidates if c not in ranked]
    else:
        ranked = [model]
    for candidate in ranked:
        try:
            predicted, lower, upper = _prediction(series, candidate, horizon)
        except Exception:
            result["notes"].append(f"{candidate.upper()} could not produce a stable full-history forecast.")
            continue
        result["model"] = MODEL_LABELS[candidate]
        result["chart"] = _chart(series, predicted, lower, upper, result["model"])
        break
    else:
        if model != "auto":
            result["message"] = f"{model.upper()} could not fit reliably. Try Automatic or a longer dataset."
            return result
        index = pd.date_range(series.index[-1] + pd.offsets.MonthBegin(1), periods=horizon, freq="MS")
        predicted = pd.Series(float(series.iloc[-1]), index=index)
        result["model"] = "Naive baseline"
        result["notes"].append("Neither eligible statistical model converged. Showing the last observed monthly sales as a transparent fallback, without a prediction interval.")
        result["chart"] = _chart(series, predicted, None, None, result["model"])
    if result["model"] in ("Naive baseline", "Seasonal naive"):
        result["notes"].append("Baseline prediction repeats the last month (naive) or the same month a year earlier (seasonal naive). No statistical prediction interval is estimated.")
    elif model == "auto" and result["scores"] and result["model"] != result["scores"][0]["model"]:
        result["notes"].append("The best validation model could not produce a stable final forecast; the next available model was used.")
    if n < 36 and result["model"] == "SARIMA":
        result["notes"].append("Annual seasonality estimates are more reliable with three or more years of monthly history.")
    if (series >= 0).all() and (predicted < 0).any():
        result["notes"].append("The unconstrained statistical model predicts negative sales in some months. Interpret those estimates with caution.")
    if result["scores"]:
        result["notes"].append("Validation scores are in the dataset currency and use held-out historical months, not future accuracy guarantees.")
    return result
