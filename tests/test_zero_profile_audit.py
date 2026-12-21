import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from pipeline.common import load_firms
from pipeline.zero_profile_audit import (
    audit, audit_firm, candidates_text, main, markdown_report, write_audit,
)


class ZeroProfileAuditTests(unittest.TestCase):
    def setUp(self):
        self.firms = load_firms()
        self.firm = self.firms["armstrongteasdale.com"]
        self.directory = {"firms": [
            {"id": "armstrongteasdale.com", "name": "Armstrong Teasdale", "profiles": 0},
            {"id": "hunton.com", "name": "Hunton Andrews Kurth", "profiles": 58},
        ]}

    def test_audit_firm_keeps_only_on_site_profile_urls(self):
        calls = []

        def fake_search(query, count=10):
            calls.append((query, count))
            return [
                {"url": "https://www.armstrongteasdale.com/people/jane-doe", "title": "Jane Doe",
                 "snippet": "William & Mary"},
                {"url": "https://www.armstrongteasdale.com/people/jane-doe", "title": "duplicate", "snippet": ""},
                {"url": "https://www.armstrongteasdale.com/about", "title": "About", "snippet": ""},
                {"url": "https://other.example/people/jane-doe", "title": "Other", "snippet": ""},
            ]

        row = audit_firm(self.firm, fake_search)
        self.assertEqual(len(calls), 3)
        self.assertEqual(row["candidates"], ["https://www.armstrongteasdale.com/people/jane-doe"])
        self.assertTrue(all(query.startswith("site:armstrongteasdale.com ") for query, _ in calls))
        self.assertEqual(len(row["results"]), 3)

    def test_audit_checks_only_zero_profile_firms(self):
        def fake_search(query, count=10):
            return [{"url": "https://www.armstrongteasdale.com/people/jane-doe", "title": "Jane", "snippet": ""}]

        report = audit(self.directory, self.firms, fake_search, provider_names=["brave"], today=__import__("datetime").date(2026, 12, 21))
        self.assertEqual(report["firms_checked"], 1)
        self.assertEqual(report["firms"][0]["firm"], "armstrongteasdale.com")
        self.assertEqual(report["providers"], ["brave"])
        self.assertEqual(report["candidates_total"], 1)

    def test_candidates_and_markdown_expose_leads_only(self):
        report = {
            "generated": "2026-12-21", "providers": ["brave"], "firms_checked": 1, "candidates_total": 1,
            "firms": [{"firm": "armstrongteasdale.com", "name": "Armstrong Teasdale",
                       "results": [{"url": "https://www.armstrongteasdale.com/people/jane-doe"}],
                       "candidates": ["https://www.armstrongteasdale.com/people/jane-doe"]}],
        }
        text = candidates_text(report)
        self.assertIn("armstrongteasdale.com\thttps://www.armstrongteasdale.com/people/jane-doe", text)
        md = markdown_report(report)
        self.assertIn("Hits are review leads only", md)
        self.assertIn("Armstrong Teasdale", md)
        self.assertIn("https://www.armstrongteasdale.com/people/jane-doe", md)

    def test_write_audit_uses_configured_paths(self):
        report = {"generated": "2026-12-21", "providers": ["brave"], "firms_checked": 0,
                  "candidates_total": 0, "firms": []}
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            with patch("pipeline.zero_profile_audit.REPORT_JSON", tmp / "report.json"), \
                    patch("pipeline.zero_profile_audit.CANDIDATES", tmp / "candidates.txt"), \
                    patch("pipeline.zero_profile_audit.REPORT_MD", tmp / "report.md"):
                write_audit(report)
            self.assertTrue((tmp / "report.json").exists())
            self.assertIn("do not edit by hand", (tmp / "candidates.txt").read_text())
            self.assertIn("Zero-profile external-search audit", (tmp / "report.md").read_text())

    def test_main_skips_cleanly_without_providers(self):
        with patch("pipeline.zero_profile_audit.providers", return_value=[]), \
                patch("pipeline.zero_profile_audit.write_audit") as write:
            self.assertEqual(main([]), 0)
            write.assert_not_called()


if __name__ == "__main__":
    unittest.main()
