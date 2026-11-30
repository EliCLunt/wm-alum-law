import unittest
from copy import deepcopy
import os
from unittest.mock import patch

from pipeline.catalog import apply_decisions, new_id, reconcile, record_changes
from pipeline.common import load_firms
from pipeline.discover import FirmClient, Response, discover, profile_key, sitemap_urls, unique_profiles
from pipeline.extract import extract, is_profile, school_degrees
from pipeline.model import PracticeNormalizer


def candidate(firm, name="Avery J. Harper", year=2018, title="Associate"):
    url = "https://example.com" if firm == "alpha" else "https://example.org"
    return {
        "name": name, "firm": firm, "bio": url + "/people/avery-harper",
        "title": title, "seniority": "Partner" if title == "Partner" else "Associate",
        "degrees": [{"degree": "J.D.", "year": year, "evidence": "J.D., William & Mary Law School"}],
        "offices": ["Washington, DC"], "practices": ["Commercial Litigation"],
    }


def observation(person, day, status="verified", http=200):
    return {
        profile_key(person["bio"]): {"candidate": person, "date": day, "status": status, "http": http},
    }


class EducationTests(unittest.TestCase):
    def setUp(self):
        self.firms = load_firms()
        self.firm = self.firms["hunton"]
        self.url = self.firm["url"] + "/people/avery-harper"

    def test_degree_pairing_and_header_outside_main(self):
        html = """
        <header><h1>Avery Harper</h1><span itemprop="jobTitle">Managing Partner</span>
          <ul id="bioOffice"><li><a href="/contact/dc">Washington, D.C.</a></li></ul>
        </header>
        <main><p>Avery advises clients on financing.</p><aside>
          <h3>Education</h3><ul>
            <li>William &amp; Mary Law School J.D. 2016
              <ul><li>William &amp; Mary Law Review editor</li></ul></li>
            <li>William and Mary, Raymond A. Mason School of Business MBA, 2016</li>
            <li>B.A., Brown University, 2011</li>
          </ul>
          <h3>Areas of focus</h3><ul><li>Banking and Finance</li></ul>
        </aside></main>
        <footer><a href="/offices/Paris">Paris</a></footer>
        """
        result, status = extract(html, self.url, self.firm)
        self.assertEqual(status, "verified")
        self.assertEqual(result["title"], "Managing Partner")
        self.assertEqual(result["seniority"], "Partner")
        self.assertEqual(result["offices"], ["Washington, DC"])
        self.assertEqual(result["practices"], ["Banking & Finance"])
        self.assertEqual([(d["degree"], d["year"]) for d in result["degrees"]], [("J.D.", 2016), ("M.B.A.", 2016)])

    def test_non_degree_affiliation_and_honorary_award(self):
        for line in (
            "William & Mary Law School, J.D. candidate",
            "William & Mary, honorary Doctorate",
            "William & Mary Law Review editor",
            "J.D., University of Michigan; William & Mary adjunct professor",
        ):
            with self.subTest(line=line):
                self.assertEqual(school_degrees([line])[0], [])

    def test_prose_degree_and_unrelated_school(self):
        self.assertEqual(school_degrees([
            "She earned a J.D. at Harvard and clerked at William & Mary Law School."
        ], graduation_only=True)[0], [])
        degrees, _ = school_degrees([
            "She earned a BA in English from the College of William & Mary in 2006."
        ], graduation_only=True)
        self.assertEqual([(d["degree"], d["year"]) for d in degrees], [("B.A.", 2006)])

    def test_prose_does_not_include_the_next_schools_degree(self):
        degrees, _ = school_degrees([
            "They earned a Juris Doctor degree, cum laude, from William & Mary Law School "
            "and a Bachelor of Arts degree from the University of the South."
        ], graduation_only=True)
        self.assertEqual([degree["degree"] for degree in degrees], ["J.D."])

    def test_nested_name_and_title_do_not_publish_contact_info(self):
        html = """
        <main><h1><div class="people-name_title"><span class="name">Avery Harper</span>
          <span class="job-title">Associate</span></div></h1>
          <div>Associate 555-555-5555 avery@example.com</div>
          <h2>Education</h2><p>J.D., William &amp; Mary Law School</p>
        </main>
        """
        result, status = extract(html, self.url, self.firm)
        self.assertEqual(status, "verified")
        self.assertEqual(result["name"], "Avery Harper")
        self.assertEqual(result["title"], "Associate")

    def test_support_roles_are_listed_with_non_law_degrees(self):
        html = """
        <main><div><h1>Avery Harper</h1><div itemprop="jobTitle">Patent Agent</div></div>
          <section><h2>Education</h2><p>Ph.D., William and Mary, 2017</p></section>
        </main>
        """
        result, status = extract(html, self.url, self.firm)
        self.assertEqual(status, "verified")
        self.assertEqual(result["seniority"], "Support")
        self.assertEqual(result["degrees"][0]["degree"], "Ph.D.")

    def test_candidate_only_holds(self):
        html = """
        <main><div><h1>Avery Harper</h1><div itemprop="jobTitle">Summer Associate</div></div>
          <section><h2>Education</h2><p>J.D. candidate, William &amp; Mary Law School</p></section>
        </main>
        """
        self.assertEqual(extract(html, self.url, self.firm), (None, "unclear_degree"))

    def test_degree_headings_and_student_team_mentions(self):
        firm = self.firms["stblaw.com"]
        html = """
        <main><h2 class="stb-article-block__heading wp-block-title--xxl">Avery Harper</h2>
          <div class="position-terms">Associate</div>
          <h2>Education</h2><h2 class="wp-block-title--xxxs">William &amp; Mary School of Law, J.D., 2024</h2>
          <p>William &amp; Mary National Trial Team</p>
        </main>
        """
        url = firm["url"] + "/our-team/associates/avery-harper"
        result, status = extract(html, url, firm)
        self.assertEqual(status, "verified")
        self.assertEqual([(degree["degree"], degree["year"]) for degree in result["degrees"]], [("J.D.", 2024)])
        degrees, ambiguous = school_degrees([
            "J.D., William & Mary Law School, 2024; William & Mary National Trial Team"
        ])
        self.assertFalse(ambiguous)
        self.assertEqual(degrees[0]["year"], 2024)

    def test_retired_title_precedes_other_partner_mentions(self):
        html = """
        <main><h1>Avery Harper</h1><div itemprop="jobTitle">Retired Partner</div>
          <div>Partner</div><h2>Education</h2><p>J.D., William &amp; Mary Law School</p>
        </main>
        """
        self.assertEqual(extract(html, self.url, self.firm), (None, "inactive_title"))


class DiscoveryTests(unittest.TestCase):
    def test_complete_roster(self):
        firms = list(load_firms().values())
        self.assertEqual({firm["rank"] for firm in firms if firm["rank"]}, set(range(1, 201)))
        self.assertEqual(sum(firm["rank"] is None for firm in firms), 25)

    def test_firm_profile_forms_and_canonicalization(self):
        firms = load_firms()
        self.assertTrue(is_profile("https://www.wiley.law/people-PeterRechter", firms["wiley.law"]))
        self.assertFalse(is_profile("https://www.wiley.law/people", firms["wiley.law"]))
        self.assertTrue(is_profile("https://www.herrick.com/ryan-feeney/", firms["herrick.com"]))
        self.assertFalse(is_profile("https://attacker.example/people/Jane-Smith", firms["latham"]))
        urls = [
            "https://www.cooley.com/people/example-person",
            "https://cooley.com/people/example-person/in-depth?campaign=ref",
            "https://www.cooley.com/people/example-person/related",
        ]
        self.assertEqual(list(unique_profiles(urls, firms["cooley.com"]).values()),
                         ["https://www.cooley.com/people/example-person/in-depth"])

    def test_sitemap_ignores_image_locations(self):
        xml = b"""<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9" xmlns:image="https://image.example">
          <url><loc>https://example.com/people/avery-harper</loc>
            <image:image><image:loc>https://example.com/images/portrait.jpg</image:loc></image:image>
          </url>
        </urlset>"""
        self.assertEqual(sitemap_urls(Response(200, "https://example.com/sitemap.xml", xml)),
                         ([], ["https://example.com/people/avery-harper"]))

    def test_robots_and_external_redirect(self):
        firm = {"url": "https://example.com"}
        client = FirmClient(firm)
        with patch.object(client, "raw", side_effect=[
            Response(200, "https://example.com/robots.txt", b"User-agent: *\nDisallow: /private"),
            Response(302, "https://other.com/bio"),
        ]) as raw:
            self.assertEqual(client.get("https://example.com/private/bio").issue, "disallowed by robots.txt")
            self.assertEqual(client.get("https://example.com/people/bio").issue, "off-site redirect")
            self.assertEqual(raw.call_count, 2)

    def test_directory_only_adapter_uses_roster_without_fetching_sitemap(self):
        firm = load_firms()["sidley.com"]
        client = FirmClient(firm)
        roster = firm["url"] + "/en/people"
        bio = roster + "/h/harper-avery"
        with patch.object(client, "raw", side_effect=[
            Response(200, firm["url"] + "/robots.txt", b"User-agent: *\nSitemap: https://www.sidley.com/sitemap.xml"),
            Response(200, roster, f'<main><a href="{bio}">Avery Harper</a></main>'.encode()),
        ]) as raw:
            found, _, _ = discover(client)
            self.assertEqual(list(found.values()), [bio])
            self.assertEqual(raw.call_args_list[1].args[0], roster)


class CatalogTests(unittest.TestCase):
    def setUp(self):
        self.catalog = {"people": {}, "retired": [], "missing": {}, "coverage": {}, "applied": []}
        self.firms = {"alpha": {"url": "https://example.com"}, "beta": {"url": "https://example.org"}}
        self.old = candidate("alpha")
        self.new = candidate("beta", title="Partner")
        reconcile(self.catalog, observation(self.old, "2026-11-24"))

    def test_publish_promotion_and_keep_record_on_fetch_failure(self):
        promoted = {**self.old, "title": "Partner", "seniority": "Partner"}
        review, changes = reconcile(self.catalog, observation(promoted, "2026-11-25"))
        self.assertFalse(review)
        self.assertEqual(changes["role_changes"], 1)
        reconcile(self.catalog, observation(promoted, "2026-11-26", "error", 429))
        self.assertEqual(self.catalog["people"][new_id(self.old)]["title"], "Partner")
        self.assertFalse(self.catalog["missing"])

    def test_lateral_requires_confirmed_absence_and_matching_degree_year(self):
        one_day = {**observation(self.old, "2026-11-25", "gone", 404),
                   **observation(self.new, "2026-11-25")}
        held, changes = reconcile(self.catalog, one_day)
        self.assertEqual(len(self.catalog["people"]), 1)
        self.assertIn("possible_lateral_or_same_name", {item["reason"] for item in held})
        self.assertFalse(changes["lateral_moves"])
        reconcile(self.catalog, one_day)
        self.assertEqual(self.catalog["missing"][new_id(self.old)]["count"], 1)
        _, changes = reconcile(self.catalog, {
            **observation(self.old, "2026-11-26", "gone", 404), **observation(self.new, "2026-11-26"),
        })
        self.assertEqual(changes["lateral_moves"], 1)
        self.assertEqual(self.catalog["people"][new_id(self.old)]["firm"], "beta")
        self.assertIn(profile_key(self.old["bio"]), self.catalog["retired"])
        reconcile(self.catalog, observation(self.old, "2026-11-27"))
        self.assertEqual(len(self.catalog["people"]), 1)

    def test_different_degree_year_and_name_variant_are_held(self):
        for new in (candidate("beta", year=2020), candidate("beta", name="Avery Harper")):
            with self.subTest(new=new):
                held, _ = reconcile(self.catalog, {
                    **observation(self.old, "2026-11-26", "gone", 410),
                    **observation(new, "2026-11-26"),
                })
                self.assertIn("possible_lateral_or_same_name", {item["reason"] for item in held})
                self.assertEqual(self.catalog["people"][new_id(self.old)]["firm"], "alpha")

    def test_corrections_survive_repeat_runs_and_crawl(self):
        decisions = [{
            "id": "issue-12", "action": "correct", "bio": self.old["bio"],
            "fields": {"offices": ["New York"]}, "reason": "The bio identifies New York as the primary office.",
        }]
        apply_decisions(self.catalog, decisions, self.firms, "2026-11-26")
        snapshot = deepcopy(self.catalog)
        apply_decisions(self.catalog, decisions, self.firms, "2026-11-27")
        self.assertEqual(self.catalog, snapshot)
        reconcile(self.catalog, observation(self.old, "2026-11-28"))
        record = self.catalog["people"][new_id(self.old)]
        self.assertEqual(record["offices"], ["New York"])

    def test_change_history_ignores_freshness_and_indicates_a_promotion(self):
        before = deepcopy(self.catalog["people"])
        reconcile(self.catalog, observation(self.old, "2026-11-25"))
        self.assertEqual(record_changes(self.catalog, before, "2026-11-25"), [])
        before = deepcopy(self.catalog["people"])
        promoted = candidate("alpha", title="Partner")
        reconcile(self.catalog, observation(promoted, "2026-11-26"))
        changes = record_changes(self.catalog, before, "2026-11-26")
        self.assertEqual(changes[0]["fields"]["title"], {"before": "Associate", "after": "Partner"})
        self.assertEqual(self.catalog["people"][new_id(self.old)]["changed"], "2026-11-26")

    def test_missing_bio_never_removes_published_person_by_itself(self):
        for day in ("2026-11-25", "2026-11-26", "2026-11-27"):
            reconcile(self.catalog, observation(self.old, day, "gone", 404))
        self.assertIn(new_id(self.old), self.catalog["people"])


class ModelTests(unittest.TestCase):
    def test_unknown_tags_and_unseen_evidence_are_discarded(self):
        with patch.dict(os.environ, {"DEEPSEEK_API_KEY": "test-value", "LLM_PROVIDER": "deepseek"}, clear=True):
            model = PracticeNormalizer(1)
        record = {"practice_labels": ["Global banking policy"], "practices": []}
        answer = """{"mappings": [
            {"index": 0, "tag": "Banking & Finance"},
            {"index": 10, "tag": "Securities Litigation"},
            {"index": 0, "tag": "An Unknown Category"}
        ]}"""
        with patch.object(model, "complete", return_value=answer):
            self.assertTrue(model.enrich(record))
            self.assertEqual(record["practices"], ["Banking & Finance"])
            self.assertFalse(model.enrich(record))


if __name__ == "__main__":
    unittest.main()
