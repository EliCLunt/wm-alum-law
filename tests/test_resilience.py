import unittest

from pipeline.catalog import reconcile
from pipeline.discover import Response, FirmClient
from pipeline.extract import extract, school_degrees


def candidate(firm="alpha", name="Avery J. Harper", title="Associate", offices=None, year=2018):
    url = "https://example.com" if firm == "alpha" else "https://example.org"
    return {
        "name": name, "firm": firm, "bio": url + "/people/avery-harper",
        "title": title, "seniority": "Partner" if title == "Partner" else "Associate",
        "degrees": [{"degree": "J.D.", "year": year, "evidence": "J.D., William & Mary Law School"}],
        "offices": offices or ["Washington, DC"], "practices": ["Commercial Litigation"],
    }


def observation(person, day, status="verified", http=200):
    from pipeline.discover import profile_key
    return {profile_key(person["bio"]): {"candidate": person, "date": day, "status": status, "http": http}}


def empty_catalog():
    return {"people": {}, "retired": [], "missing": {}, "coverage": {}, "applied": []}


class ResilienceTests(unittest.TestCase):
    """The change cases the daily crawler has to survive."""

    def test_new_listing_is_added(self):
        catalog = empty_catalog()
        newer = candidate()
        review, events = reconcile(catalog, observation(newer, "2026-12-12"))
        self.assertFalse(review)
        self.assertEqual(events["new_listings"], 1)
        self.assertEqual(list(catalog["people"].values())[0]["name"], newer["name"])

    def test_removed_page_is_held_not_silently_deleted(self):
        catalog = empty_catalog()
        old = candidate()
        reconcile(catalog, observation(old, "2026-12-01"))
        review, _ = reconcile(catalog, observation(old, "2026-12-12", status="gone", http=404))
        self.assertEqual(review[0]["reason"], "existing_bio_gone")
        self.assertEqual(len(catalog["people"]), 1)
        self.assertEqual(catalog["missing"][next(iter(catalog["people"]))]["count"], 1)

    def test_promotion_and_office_move_are_applied(self):
        catalog = empty_catalog()
        old = candidate()
        reconcile(catalog, observation(old, "2026-12-01"))
        promoted = candidate(title="Partner", offices=["New York"])
        review, events = reconcile(catalog, observation(promoted, "2026-12-12"))
        self.assertFalse(review)
        self.assertEqual(catalog["people"][next(iter(catalog["people"]))]["title"], "Partner")
        self.assertEqual(events["role_changes"], 1)
        self.assertEqual(events["office_changes"], 1)

    def test_school_name_variants(self):
        cases = [
            ("J.D., William & Mary Law School, 2010", "J.D.", 2010),
            ("B.A., College of William and Mary, 2007", "B.A.", 2007),
            ("M.B.A., William and Mary, 2012", "M.B.A.", 2012),
            ("LL.M., Marshall-Wythe School of Law, 2018", "LL.M.", 2018),
        ]
        for line, label, year in cases:
            degrees, _ = school_degrees([line])
            self.assertEqual((degrees[0]["degree"], degrees[0]["year"]), (label, year), line)

    def test_bare_wm_with_another_jd_is_not_misattributed(self):
        degrees, _ = school_degrees(["College of William & Mary", "Harvard Law School, J.D., 2010"])
        self.assertEqual(len(degrees), 1)
        self.assertNotEqual(degrees[0]["degree"], "J.D.")

    def test_a_page_without_a_degree_is_held(self):
        firm = {"id": "alpha", "url": "https://example.com", "people_path": "/people"}
        html = "<main><h1>Avery Harper</h1><p>Education: William & Mary</p></main>"
        result, status = extract(html, "https://example.com/people/avery-harper", firm)
        self.assertIsNone(result)
        self.assertIn(status, {"unclear_degree", "no_school", "other_affiliation"})

    def test_robots_disallow_blocks_fetching(self):
        client = FirmClient({"url": "https://example.com"})
        from unittest.mock import patch
        with patch.object(client, "raw", return_value=Response(200, "https://example.com/robots.txt",
                                                              b"User-agent: *\nDisallow: /people")):
            response = client.get("https://example.com/people/avery-harper")
        self.assertEqual(response.issue, "disallowed by robots.txt")


if __name__ == "__main__":
    unittest.main()
