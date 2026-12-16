"""Regenerate the public, read-only demo report (no Supabase credentials)."""
from pathlib import Path
import sys

from flask import Flask, render_template

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from analytics import parse_csv
from reporting import EMPTY_FILTERS, build_report, filter_config

def main():
    sample = ROOT / "static/datasets/market_insights_sample_48_months.csv"
    frame, *_ = parse_csv(sample.read_bytes())
    report = build_report(frame, filter_config(frame), EMPTY_FILTERS)
    app = Flask(__name__, template_folder=str(ROOT / "templates"), static_folder=str(ROOT / "static"))
    app.add_url_rule("/", endpoint="home", view_func=lambda: "")
    with app.test_request_context("/"):
        page = render_template("report.html", report=report, filename=sample.name, sample=True)
    (sample.parent / "sample-report.html").write_text(page, encoding="utf-8")


if __name__ == "__main__":
    main()
