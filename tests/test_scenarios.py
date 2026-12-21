"""Adversarial and edge-case scenarios for the monitoring/audit pipeline."""

import json
import os
import subprocess
import tempfile
import unittest
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from pipeline.healthcheck import (
    check_live, evaluate, previous_file, send_email,
)
from pipeline.zero_profile_audit import audit, audit_firm, candidates_text, markdown_report, write_audit

NOW = datetime(2026, 12, 21, 11, 30, tzinfo=timezone.utc)


def status():
    return {
        "refreshed": "2026-12-21", "profiles": 2, "firms": 2, "firms_with_profiles": 1,
        "review_items": 2, "failures": [],
        "coverage": {"Discovery active": 1, "Partial access": 0, "Source needs review": 0},
    }


def directory():
    return {
        "version": 1, "updated": "2026-12-21", "seniorities": ["Partner"], "practices": ["Tax"],
        "metros": {}, "firms": [
            {"id": "a.com", "name": "A", "url": "https://a.com", "rank": 1, "profiles": 2, "coverage": "Discovery active"},
            {"id": "b.com", "name": "B", "url": "https://b.com", "rank": 2, "profiles": 0, "coverage": "Discovery active"},
        ], "people": [
            {"name": "Alex One", "firm": "a.com", "bio": "https://a.com/one", "title": "Associate",
             "seniority": "Associate", "offices": ["Richmond"], "practices": ["Tax"],
             "degrees": [{"degree": "JD", "year": 2020}], "verified": "2026-12-20"},
            {"name": "Blake Two", "firm": "a.com", "bio": "https://a.com/two", "title": "Partner",
             "seniority": "Partner", "offices": [], "practices": [],
             "degrees": [{"degree": "BA", "year": 2015}], "verified": "2026-12-20"},
        ],
    }


def catalog():
    return {"coverage": {
        "a.com": {"coverage": "Discovery active", "discovered": 100, "parsed": 95, "issues": []},
        "b.com": {"coverage": "Discovery active", "discovered": 100, "parsed": 95, "issues": []},
    }}


class HealthcheckScenarioTests(unittest.TestCase):
    def test_malformed_inputs_do_not_crash(self):
        report = evaluate(None, None, None, None, now=NOW)
        self.assertFalse(report["ok"])
        codes = {issue["code"] for issue in report["issues"]}
        self.assertIn("status_missing", codes)
        self.assertIn("directory_missing", codes)
        self.assertIn("updated_invalid", codes)

    def test_heartbeat_boundary_is_36_hours(self):
        s = status()
        s["refreshed"] = "2026-12-20"
        self.assertNotIn("refresh_stale", {i["code"] for i in evaluate(s, directory(), now=NOW)["issues"]})
        later = datetime(2026, 12, 21, 12, 1, tzinfo=timezone.utc)
        self.assertIn("refresh_stale", {i["code"] for i in evaluate(s, directory(), now=later)["issues"]})

    def test_profiles_missing_required_field_and_orphan_firms(self):
        d = directory()
        del d["people"][0]["seniority"]
        d["people"][1]["firm"] = "missing.com"
        codes = {i["code"] for i in evaluate(status(), d, now=NOW)["issues"]}
        self.assertIn("profile_schema", codes)
        self.assertIn("orphan_profiles", codes)

    def test_live_http_errors_are_reported(self):
        issues = check_live({"home_status": 503, "data_status": 503, "home": "",
                             "directory": {"people": [], "updated": "x"}}, directory())
        codes = {i["code"] for i in issues}
        self.assertIn("live_home", codes)
        self.assertIn("live_data", codes)
        self.assertIn("live_count", codes)

    def test_unavailable_previous_snapshot_is_safe(self):
        report = evaluate(status(), directory(), catalog(), now=NOW,
                          previous_catalog=None, previous_directory=None,
                          min_profiles=1, min_firms_with_profiles=1)
        self.assertTrue(report["ok"], report["issues"])
        self.assertEqual(report["firm_changes"], {"coverage_worse": [], "coverage_improved": [], "profile_drops": []})

    def test_new_crawl_issue_without_status_change_alerts(self):
        prev = catalog()
        cur = catalog()
        cur["coverage"]["a.com"]["issues"] = ["HTTP 429"]
        report = evaluate(status(), directory(), cur, now=NOW, previous_catalog=prev,
                          previous_directory=directory(), min_profiles=1, min_firms_with_profiles=1)
        self.assertIn("new_crawl_issue", {i["code"] for i in report["issues"]})

    def test_profile_drop_under_threshold_is_ignored(self):
        prev_d = directory()
        prev_d["firms"][0]["id"] = "a.com"
        prev_d["firms"][0]["profiles"] = 3
        cur_d = directory()
        cur_d["firms"][0]["profiles"] = 2
        s = status()
        s["profiles"] = 2
        report = evaluate(s, cur_d, now=NOW, previous_directory=prev_d,
                          min_profiles=1, min_firms_with_profiles=1)
        self.assertNotIn("firm_profile_drop", {i["code"] for i in report["issues"]})
        prev_d["firms"][0]["profiles"] = 10
        report = evaluate(s, cur_d, now=NOW, previous_directory=prev_d,
                          min_profiles=1, min_firms_with_profiles=1)
        self.assertIn("firm_profile_drop", {i["code"] for i in report["issues"]})

    def test_previous_file_requires_fresh_head_and_two_commits(self):
        def git(cwd, *args, date=None):
            env = dict(os.environ)
            env.update({"GIT_AUTHOR_NAME": "T", "GIT_AUTHOR_EMAIL": "t@example.com",
                        "GIT_COMMITTER_NAME": "T", "GIT_COMMITTER_EMAIL": "t@example.com"})
            if date:
                env["GIT_AUTHOR_DATE"] = env["GIT_COMMITTER_DATE"] = date
            return subprocess.run(["git", *args], cwd=cwd, env=env, check=True, capture_output=True, text=True).stdout

        with tempfile.TemporaryDirectory() as tmp:
            git(tmp, "init", "-q")
            (Path(tmp) / "data").mkdir()
            p = Path(tmp) / "data" / "x.json"
            p.write_text('{"v": 1}')
            git(tmp, "add", "data/x.json")
            git(tmp, "commit", "-q", "-m", "one", date="2026-12-19T10:00:00Z")
            self.assertIsNone(previous_file("data/x.json", root=tmp, head_only=True, now=NOW))

            p.write_text('{"v": 2}')
            git(tmp, "add", "data/x.json")
            git(tmp, "commit", "-q", "-m", "two", date="2026-12-21T09:00:00Z")
            self.assertEqual(previous_file("data/x.json", root=tmp, head_only=True, now=NOW), {"v": 1})
            self.assertIsNone(previous_file("data/x.json", root=tmp, head_only=True,
                                            now=datetime(2026, 12, 23, tzinfo=timezone.utc)))

            (Path(tmp) / "code.txt").write_text("x")
            git(tmp, "add", "code.txt")
            git(tmp, "commit", "-q", "-m", "code", date="2026-12-21T10:00:00Z")
            self.assertIsNone(previous_file("data/x.json", root=tmp, head_only=True, now=NOW))


class EmailScenarioTests(unittest.TestCase):
    def test_plaintext_smtp_login_refused_without_opt_in(self):
        class FakeSMTP:
            def __init__(self, host, port, timeout=30):
                pass

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def ehlo(self):
                pass

            def has_extn(self, name):
                return False

            def login(self, username, password):
                raise AssertionError("must not send credentials without TLS")

        env = {"SMTP_HOST": "smtp.example.com", "SMTP_PORT": "587", "SMTP_USERNAME": "u",
               "SMTP_PASSWORD": "p", "ALERT_TO": "owner@example.com"}
        with patch.dict("os.environ", env, clear=True), patch("pipeline.healthcheck.smtplib.SMTP", FakeSMTP):
            with self.assertRaises(RuntimeError):
                send_email("subject", "body")

    def test_ssl_smtp_path(self):
        sent = {}

        class FakeSSL:
            def __init__(self, host, port, timeout=30, context=None):
                sent["port"] = port

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def login(self, username, password):
                sent["login"] = username

            def send_message(self, message):
                sent["to"] = message["To"]

        env = {"SMTP_HOST": "smtp.example.com", "SMTP_PORT": "465", "SMTP_USERNAME": "u",
               "SMTP_PASSWORD": "p", "ALERT_TO": "a@example.com,b@example.com"}
        with patch.dict("os.environ", env, clear=True), patch("pipeline.healthcheck.smtplib.SMTP_SSL", FakeSSL):
            self.assertTrue(send_email("subject", "body"))
        self.assertEqual((sent["port"], sent["login"], sent["to"]), (465, "u", "a@example.com, b@example.com"))


class ZeroProfileScenarioTests(unittest.TestCase):
    def setUp(self):
        from pipeline.common import load_firms
        self.firm = load_firms()["armstrongteasdale.com"]
        self.directory = {"firms": [
            {"id": "armstrongteasdale.com", "profiles": 0},
            {"id": "hunton.com", "profiles": 58},
        ]}

    def test_malformed_search_items_are_ignored(self):
        def search(query, count=10):
            return [
                None, "not a dict", {"title": "missing url"},
                {"url": "https://www.armstrongteasdale.com/people/jane-doe\n", "title": "Jane"},
                {"url": "https://www.armstrongteasdale.com/people/jane-doe", "title": "dup"},
                {"url": "https://www.armstrongteasdale.com/people/bad\nurl", "title": "bad"},
                {"url": "https://evil.example/people/jane-doe", "title": "offsite"},
            ]

        row = audit_firm(self.firm, search)
        self.assertEqual(row["candidates"], ["https://www.armstrongteasdale.com/people/jane-doe"])
        self.assertEqual(row["errors"], [])

    def test_search_exception_on_one_query_is_recorded_and_others_continue(self):
        calls = {"n": 0}

        def search(query, count=10):
            calls["n"] += 1
            if calls["n"] == 1:
                raise TimeoutError("search timed out")
            return [{"url": "https://www.armstrongteasdale.com/people/jane-doe", "title": "Jane"}]

        row = audit_firm(self.firm, search)
        self.assertEqual(len(row["errors"]), 1)
        self.assertIn("TimeoutError", row["errors"][0])
        self.assertEqual(len(row["candidates"]), 1)

    def test_limit_stops_early_and_zero_results_writes_empty_files(self):
        report = audit(self.directory, {"armstrongteasdale.com": self.firm}, lambda q, c=10: [],
                       provider_names=["brave"], limit=1, today=__import__("datetime").date(2026, 12, 21))
        self.assertEqual(report["firms_checked"], 1)
        self.assertEqual(report["candidates_total"], 0)
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            with patch("pipeline.zero_profile_audit.REPORT_JSON", tmp / "r.json"), \
                    patch("pipeline.zero_profile_audit.CANDIDATES", tmp / "c.txt"), \
                    patch("pipeline.zero_profile_audit.REPORT_MD", tmp / "r.md"):
                write_audit(report)
            self.assertEqual((tmp / "c.txt").read_text().splitlines()[2:], [])
            self.assertTrue((tmp / "r.json").exists())

    def test_markdown_escapes_pipes_and_reports_query_errors(self):
        report = {"generated": "2026-12-21", "providers": ["brave"], "firms_checked": 1,
                  "candidates_total": 1, "firms": [{
                      "firm": "example.com", "name": "A | B", "results": [], "errors": ["boom"],
                      "candidates": ["https://www.example.com/people/a|b"],
                  }]}
        md = markdown_report(report)
        self.assertIn("A \\| B (1 query error(s))", md)
        self.assertIn("a%7Cb", md)
        self.assertIn("do not edit by hand", candidates_text(report))

    def test_candidates_file_is_consumed_by_crawl(self):
        from pipeline import crawl
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            (tmp / "zero-profile-candidates.txt").write_text(
                "# generated\n\narmstrongteasdale.com\thttps://www.armstrongteasdale.com/people/jane-doe\n")
            with patch.object(crawl, "CONFIG", tmp):
                found = crawl.filter_candidates()
        self.assertEqual(found["armstrongteasdale.com"], ["https://www.armstrongteasdale.com/people/jane-doe"])


if __name__ == "__main__":
    unittest.main()
