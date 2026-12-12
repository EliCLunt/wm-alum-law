import unittest

from pipeline.quality import compare, percent, wilson
from pipeline.search_years import choose, decisions_from_log, parse_evidence, normalize_degree


class SearchYearTests(unittest.TestCase):
    def test_degree_year_after_school(self):
        self.assertEqual(parse_evidence("Jason received a B.A. degree from College of William & Mary in 1991"),
                         {"BA": 1991})

    def test_ignores_a_nearby_other_school(self):
        text = "Education Wake Forest University, J.D., 1999 | William & Mary , B.A., 1991"
        self.assertEqual(parse_evidence(text), {"BA": 1991})

    def test_degree_year_before_school(self):
        self.assertEqual(parse_evidence("J.D., 2010, William & Mary Law School"), {"JD": 2010})

    def test_no_year_is_not_inferred(self):
        self.assertEqual(parse_evidence("William & Mary"), {})
        self.assertEqual(parse_evidence("William & Mary Law Review editor"), {})

    def test_degree_normalization(self):
        self.assertEqual(normalize_degree("M.B.A."), "MBA")
        self.assertEqual(normalize_degree("Ph.D."), "PhD")
        self.assertIsNone(normalize_degree("Esq."))

    def test_only_trusted_result_hosts(self):
        person = {"name": "Jason P. Huff"}
        result = {"title": "Jason P. Huff", "url": "https://random.example/jason",
                  "snippet": "William & Mary, B.A., 1991"}
        self.assertIsNone(choose(result, person)[0])
        result["url"] = "https://www.best-us-lawyers.com/listing/jason-p-huff/"
        self.assertEqual(choose(result, person), ({"BA": 1991}, "William & Mary, B.A., 1991"))

    def test_year_decision_uses_evidence(self):
        person = {
            "bio": "https://example.com/people/avery-harper",
            "degrees": [{"degree": "B.A.", "year": None, "evidence": "William & Mary"}],
        }
        entry = {
            "id": "alpha", "bio": person["bio"], "found": {"BA": 1991},
            "evidence": "William & Mary, B.A., 1991", "checked": "2026-12-12",
            "provider": "brave",
        }
        decisions = decisions_from_log([entry], {"alpha": person}, set())
        self.assertEqual(len(decisions), 1)
        self.assertEqual(decisions[0]["fields"]["degrees"][0]["year"], 1991)
        self.assertIn("public search result", decisions[0]["fields"]["degrees"][0]["evidence"])

    def test_title_with_name_prefix_still_matches(self):
        person = {
            "name": "Avery J. Harper", "title": "Associate", "offices": [],
            "practices": [], "degrees": [{"degree": "J.D.", "year": 2018}],
        }
        result = {
            "name": "Avery J. Harper", "title": "Avery J. Harper Associate", "offices": [],
            "practices": [], "degrees": [{"degree": "J.D.", "year": 2018}],
        }
        checks, _, _ = compare(person, result)
        self.assertTrue(checks["title"])

    def test_year_must_be_near_wm_not_a_nearby_other_school(self):
        self.assertEqual(parse_evidence("B.A., College of William & Mary (1986) · J.D., University of South Carolina (1990)"),
                         {"BA": 1986})
        self.assertEqual(parse_evidence("College of William & Mary, A.B. Washington and Lee University School of Law, J.D., 1997"), {})

    def test_year_range_uses_graduation_year(self):
        self.assertEqual(parse_evidence("William & Mary Bachelor of Arts 2013 - 2017"), {"BA": 2017})
        self.assertEqual(parse_evidence("J.D. from William & Mary School of Law in 2001"), {"JD": 2001})


class QualityMathTests(unittest.TestCase):
    def test_wilson_bounds(self):
        low, high = wilson(8, 10)
        self.assertLess(low, 0.8)
        self.assertGreater(high, 0.8)

    def test_percent(self):
        self.assertEqual(percent(0.5), "50.0%")
        self.assertEqual(percent(None), "—")

    def test_compare(self):
        person = {
            "name": "Avery J. Harper", "title": "Associate",
            "offices": ["Washington, DC"], "practices": ["Commercial Litigation"],
            "degrees": [{"degree": "J.D.", "year": 2018}],
        }
        result = {
            "name": "Avery J. Harper", "title": "Associate",
            "offices": ["Washington, DC"], "practices": ["Commercial Litigation"],
            "degrees": [{"degree": "J.D.", "year": 2018}],
        }
        checks, years, details = compare(person, result)
        self.assertTrue(all(checks.values()))
        self.assertFalse(years)
        self.assertFalse(details)
        result["degrees"][0]["year"] = 2017
        checks, years, details = compare(person, result)
        self.assertFalse(checks["years"])
        self.assertEqual(years, ["JD"])
        self.assertIn("years", details)


if __name__ == "__main__":
    unittest.main()
