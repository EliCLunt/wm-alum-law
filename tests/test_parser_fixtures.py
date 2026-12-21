"""Golden markup fixtures for distinct firm bio templates.

Add a small representative bio here whenever a firm markup change is fixed so
the next selector/extractor change cannot silently regress that template.
"""

import json
import unittest
from pathlib import Path

from pipeline.common import load_firms
from pipeline.extract import extract

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "parsers"


class ParserFixtureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.firms = load_firms()
        cls.manifest = json.loads((FIXTURES / "manifest.json").read_text(encoding="utf-8"))

    def test_fixture_manifest_is_not_empty(self):
        self.assertGreaterEqual(len(self.manifest), 5)
        self.assertEqual(len({item["name"] for item in self.manifest}), len(self.manifest))

    def test_known_wm_bios_still_extract(self):
        for item in self.manifest:
            with self.subTest(fixture=item["name"]):
                firm = self.firms[item["firm"]]
                html = (FIXTURES / item["file"]).read_text(encoding="utf-8")
                url = firm["url"] + item["path"]
                result, status = extract(html, url, firm)
                self.assertEqual(status, item["status"])
                self.assertIsNotNone(result)
                self.assertEqual([(degree["degree"], degree["year"]) for degree in result["degrees"]],
                                 [tuple(pair) for pair in item["degrees"]])
                for field in ("title", "seniority", "offices"):
                    if field in item:
                        self.assertEqual(result[field], item[field])


if __name__ == "__main__":
    unittest.main()
