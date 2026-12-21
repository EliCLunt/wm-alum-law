import unittest
from copy import deepcopy
from datetime import datetime, timezone
from unittest.mock import patch

from pipeline.healthcheck import (
    check_live, evaluate, monthly_ok, notification_decision, previous_month_window,
    render_email, send_email, zero_profile_summary,
)

NOW = datetime(2026, 12, 21, 11, 30, tzinfo=timezone.utc)


def sample_status():
    return {
        "refreshed": "2026-12-21", "profiles": 2, "firms": 2, "firms_with_profiles": 1,
        "review_items": 2, "failures": [],
        "coverage": {"Discovery active": 1, "Partial access": 0, "Source needs review": 0},
    }


def sample_directory():
    return {
        "version": 1, "updated": "2026-12-21", "seniorities": ["Partner"], "practices": ["Tax"],
        "metros": {},
        "firms": [
            {"id": "a.com", "name": "A", "url": "https://a.com", "rank": 1, "profiles": 2,
             "coverage": "Discovery active"},
            {"id": "b.com", "name": "B", "url": "https://b.com", "rank": 2, "profiles": 0,
             "coverage": "Discovery active"},
        ],
        "people": [
            {"name": "Alex One", "firm": "a.com", "bio": "https://a.com/one", "title": "Associate",
             "seniority": "Associate", "offices": ["Richmond"], "practices": ["Tax"],
             "degrees": [{"degree": "JD", "year": 2020}], "verified": "2026-12-20"},
            {"name": "Blake Two", "firm": "a.com", "bio": "https://a.com/two", "title": "Partner",
             "seniority": "Partner", "offices": [], "practices": [],
             "degrees": [{"degree": "BA", "year": 2015}], "verified": "2026-11-01"},
        ],
    }


def sample_catalog():
    return {"coverage": {
        "a.com": {"discovered": 10, "parsed": 10, "issues": []},
        "b.com": {"discovered": 100, "parsed": 96, "issues": []},
    }}


class HealthcheckTests(unittest.TestCase):
    def test_healthy_snapshot_passes(self):
        report = evaluate(sample_status(), sample_directory(), sample_catalog(), now=NOW,
                          min_profiles=1, min_firms_with_profiles=1)
        self.assertTrue(report["ok"], report["issues"])
        self.assertEqual(report["metrics"]["firms_with_profiles"], 1)
        self.assertEqual(report["zero_profiles"]["counts"]["parsed_mostly_no_match"], 1)
        self.assertEqual(report["warnings"], [])

    def test_stale_heartbeat_and_failures_fail(self):
        status = sample_status()
        status["refreshed"] = "2026-12-18"
        status["failures"] = [{"firm": "broken.com", "error": "timeout"}]
        report = evaluate(status, sample_directory(), now=NOW)
        codes = {item["code"] for item in report["issues"]}
        self.assertFalse(report["ok"])
        self.assertIn("refresh_stale", codes)
        self.assertIn("crawl_failures", codes)

    def test_public_schema_and_telemetry_are_rejected(self):
        directory = sample_directory()
        directory["repository"] = "owner/repo"
        directory["people"][0]["via"] = "curl_cffi"
        directory["people"][0]["proxy_asn"] = "AS1"
        report = evaluate(sample_status(), directory, now=NOW)
        codes = {item["code"] for item in report["issues"]}
        self.assertIn("public_schema", codes)
        self.assertIn("public_telemetry", codes)

    def test_count_reconciliation_and_floor_checks(self):
        directory = sample_directory()
        directory["firms"][0]["profiles"] = 3
        status = sample_status()
        status["profiles"] = 5
        report = evaluate(status, directory, now=NOW, min_profiles=10, min_firms_with_profiles=2)
        codes = {item["code"] for item in report["issues"]}
        self.assertIn("profile_count", codes)
        self.assertIn("firm_sum", codes)
        self.assertIn("profile_floor", codes)
        self.assertIn("firm_floor", codes)

    def test_trend_drops_and_review_spike_fail(self):
        previous = sample_status()
        previous.update({
            "profiles": 100, "firms_with_profiles": 10, "review_items": 20,
            "coverage": {"Discovery active": 20, "Source needs review": 1},
        })
        status = sample_status()
        status.update({
            "profiles": 2, "firms_with_profiles": 1, "review_items": 60,
            "coverage": {"Discovery active": 1, "Source needs review": 15},
        })
        report = evaluate(status, sample_directory(), previous=previous, now=NOW,
                          min_profiles=1, min_firms_with_profiles=1)
        codes = {item["code"] for item in report["issues"]}
        self.assertIn("profile_drop", codes)
        self.assertIn("firm_drop", codes)
        self.assertIn("review_spike", codes)
        self.assertIn("coverage_drop", codes)
        self.assertIn("blocked_spike", codes)

    def test_zero_profile_classification(self):
        directory = sample_directory()
        directory["firms"] = [
            {"id": "parsed.com", "name": "Parsed", "profiles": 0, "coverage": "Discovery active"},
            {"id": "gap.com", "name": "Gap", "profiles": 0, "coverage": "Discovery active"},
            {"id": "partial.com", "name": "Partial", "profiles": 0, "coverage": "Partial access"},
        ]
        catalog = {"coverage": {
            "parsed.com": {"discovered": 100, "parsed": 95, "issues": []},
            "gap.com": {"discovered": 100, "parsed": 40, "issues": []},
            "partial.com": {"discovered": 100, "parsed": 95, "issues": ["HTTP 404"]},
        }}
        summary = zero_profile_summary(directory, catalog)
        self.assertEqual(summary["counts"], {
            "parsed_mostly_no_match": 1, "unparsed_gap": 1, "partial_access": 1,
        })
        self.assertEqual(summary["gaps"][0]["name"], "Gap")
        self.assertEqual(summary["partial"][0]["name"], "Partial")

    def test_live_mismatch_detected(self):
        directory = sample_directory()
        live = {"home_status": 200, "data_status": 200,
                "home": "<title>William &amp; Mary BigLaw Directory</title>",
                "directory": deepcopy(directory)}
        self.assertEqual(check_live(live, directory), [])
        live["directory"]["people"] = live["directory"]["people"][:1]
        live["directory"]["updated"] = "2026-12-20"
        codes = {item["code"] for item in check_live(live, directory)}
        self.assertEqual(codes, {"live_count", "live_updated"})

    def test_firm_coverage_transitions_and_parse_drops_fail(self):
        previous_catalog = sample_catalog()
        current_catalog = sample_catalog()
        current_catalog["coverage"]["a.com"] = {
            "coverage": "Source needs review", "discovered": 10, "parsed": 6, "issues": ["HTTP 404"],
        }
        current_catalog["coverage"]["b.com"]["parsed"] = 60
        report = evaluate(sample_status(), sample_directory(), current_catalog, now=NOW,
                          previous_catalog=previous_catalog, previous_directory=sample_directory(),
                          min_profiles=1, min_firms_with_profiles=1)
        codes = {item["code"] for item in report["issues"]}
        self.assertFalse(report["ok"])
        self.assertIn("coverage_regression", codes)
        self.assertIn("parse_ratio_drop", codes)
        self.assertEqual(len(report["firm_changes"]["coverage_worse"]), 2)

    def test_firm_profile_drop_and_zeroed_fail(self):
        previous = sample_directory()
        previous["firms"][0]["profiles"] = 10
        report = evaluate(sample_status(), sample_directory(), now=NOW,
                          previous_directory=previous, previous_catalog=sample_catalog(),
                          min_profiles=1, min_firms_with_profiles=1)
        codes = {item["code"] for item in report["issues"]}
        self.assertIn("firm_profile_drop", codes)
        self.assertEqual(len(report["firm_changes"]["profile_drops"]), 1)

    def test_monthly_window_and_run_eligibility(self):
        start, end = previous_month_window(datetime(2026, 1, 1, 11, 30, tzinfo=timezone.utc))
        self.assertEqual((start.isoformat(), end.isoformat()), ("2025-12-01", "2025-12-31"))
        start, end = previous_month_window(datetime(2026, 3, 1, 11, 30, tzinfo=timezone.utc))
        self.assertEqual((start.isoformat(), end.isoformat()), ("2026-02-01", "2026-02-28"))
        good = [{"status": "completed", "conclusion": "success"}] * 25
        self.assertTrue(monthly_ok(good))
        self.assertFalse(monthly_ok(good[:24]))
        self.assertFalse(monthly_ok(good + [{"status": "completed", "conclusion": "failure"}]))
        self.assertFalse(monthly_ok(None))

    def test_notification_decision_only_sends_alerts_and_monthly_or_test_ok(self):
        first = datetime(2026, 1, 1, 11, 30, tzinfo=timezone.utc)
        middle = datetime(2026, 1, 15, 11, 30, tzinfo=timezone.utc)
        self.assertEqual(notification_decision(False, middle), "alert")
        self.assertIsNone(notification_decision(True, middle))
        self.assertIsNone(notification_decision(True, first, monthly_all_ok=False))
        self.assertEqual(notification_decision(True, first, monthly_all_ok=True), "monthly")
        self.assertEqual(notification_decision(True, middle, test_email=True), "test")

    def test_email_report_contains_alert_and_watchlist(self):
        status = sample_status()
        status["failures"] = [{"firm": "broken.com", "error": "timeout"}]
        report = evaluate(status, sample_directory(), sample_catalog(), now=NOW)
        subject, body = render_email(report)
        self.assertIn("ALERT", subject)
        self.assertIn("crawl_failures", body)
        self.assertIn("Zero-profile firms", body)
        self.assertIn("coverage", body.lower())
        subject, body = render_email(report, kind="monthly", monthly_runs={"total": 31, "successful": 31})
        self.assertIn("Monthly health OK", subject)
        self.assertIn("31/31 health-check runs succeeded", body)
        subject, body = render_email(report, kind="test")
        self.assertIn("Test", subject)

    def test_email_skipped_without_secrets(self):
        with patch.dict("os.environ", {}, clear=True):
            self.assertFalse(send_email("subject", "body"))

    def test_smtp_starttls_sends_email(self):
        sent = {}

        class FakeSMTP:
            def __init__(self, host, port, timeout=30):
                sent["connect"] = (host, port)

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def ehlo(self):
                pass

            def has_extn(self, name):
                return name == "starttls"

            def starttls(self, context=None):
                sent["tls"] = True

            def login(self, username, password):
                sent["login"] = username

            def send_message(self, message):
                sent["to"] = message["To"]
                sent["subject"] = message["Subject"]

        env = {"SMTP_HOST": "smtp.example.com", "SMTP_PORT": "587", "SMTP_USERNAME": "user",
               "SMTP_PASSWORD": "app-password", "ALERT_TO": "owner@example.com"}
        with patch.dict("os.environ", env, clear=True), patch("pipeline.healthcheck.smtplib.SMTP", FakeSMTP):
            self.assertTrue(send_email("subject", "body"))
        self.assertEqual(sent["connect"], ("smtp.example.com", 587))
        self.assertTrue(sent["tls"])
        self.assertEqual(sent["login"], "user")
        self.assertEqual(sent["to"], "owner@example.com")
        self.assertEqual(sent["subject"], "subject")


if __name__ == "__main__":
    unittest.main()
