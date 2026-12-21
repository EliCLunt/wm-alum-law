import json
import unittest
from copy import deepcopy
import os
from unittest.mock import patch

from pipeline.crawl import fetch_bio
from pipeline.catalog import apply_decisions, display_degree, new_id, publish, reconcile, record_changes
from pipeline.common import load_firms
from pipeline.discover import FirmClient, Response, discover, profile_key, sitemap_entries, sitemap_urls, unique_profiles
from pipeline.extract import extract, get_title, is_profile, school_degrees
from pipeline.manual import degree_for
from pipeline.linkedin_years import fill_years
from pipeline.model import PracticeNormalizer
from pipeline.reports import ledger_entries
from pipeline.sources_report import CrawlNumbers, crawl_numbers, format_check
from pipeline.tidy import tidy_name, tidy_offices, tidy_title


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

    def test_education_entries_with_their_own_subheadings(self):
        # Goodwin: an h3 section heading, then one h4 per entry holding degree and year.
        html = """
        <main><h1>Justin C. Pierce</h1><p class="title">Partner</p>
        <h2>Professional Experience</h2>
        <p>He served as an editor of the William &amp; Mary Law Review.</p>
        <h2>Credentials</h2>
        <div class="PeopleEducation_container">
          <div class="PeopleEducation_heading"><h3>Education</h3></div>
          <div class="PeopleEducation_list">
            <div class="PeopleEducationItem"><h4><span>JD</span><span>2016</span></h4>
              <div><p>William &amp; Mary School of Law</p><div><div>(summa cum laude, Order of the Coif)</div></div></div></div>
            <div class="PeopleEducationItem"><h4><span>BA</span><span>2012</span></h4>
              <div><p>University of Virginia</p></div></div>
          </div>
        </div>
        <h2>Recognition</h2><p>Member of the William &amp; Mary negotiation team.</p>
        </main>
        """
        result, status = extract(html, self.url, self.firm)
        self.assertEqual(status, "verified")
        self.assertEqual([(d["degree"], d["year"]) for d in result["degrees"]], [("J.D.", 2016)])
        # Both degrees from W&M: the bare school line repeats an entry already read.
        both = html.replace("<span>BA</span><span>2012</span></h4>\n              <div><p>University of Virginia</p>",
                            "<span>BA</span><span>2012</span></h4>\n              <div><p>William &amp; Mary</p>")
        result, status = extract(both, self.url, self.firm)
        self.assertEqual(status, "verified")
        self.assertEqual({(d["degree"], d["year"]) for d in result["degrees"]}, {("J.D.", 2016), ("B.A.", 2012)})

    def test_dinsmore_education_heading_with_historical_law_school_name(self):
        firm = self.firms["dinsmore.com"]
        html = b"""<main><h1>Avery Harper</h1><h2>Of Counsel</h2>
        <h3>Education</h3><div class="education-list">
          <article><h4 class="education-heading">Marshall-Wythe School of Law at the College of William &amp; Mary (J.D., 1980)</h4><ul><li>Law Review</li></ul></article>
          <article><h4 class="education-heading">Miami University (B.A., 1977)</h4><ul><li>Political Science</li></ul></article>
        </div></main>"""
        result, status = extract(html, firm["url"] + "/people/avery-harper/", firm)
        self.assertEqual(status, "verified")
        self.assertEqual([(d["degree"], d["year"]) for d in result["degrees"]], [("J.D.", 1980)])

    def test_finnegan_description_list_keeps_the_degree_with_its_school(self):
        firm = self.firms["finnegan.com"]
        html = b"""<main><h1>Avery Harper</h1><p>Partner</p><h2>Education</h2>
        <div><dl class="description-list__subsection"><dt>College of William &amp; Mary</dt><dd>J.D., 1993</dd></dl>
        <dl class="description-list__subsection"><dt>University of Virginia</dt><dd>B.A., 1990</dd></dl></div></main>"""
        result, status = extract(html, firm["url"] + "/en/professionals/avery-harper.html", firm)
        self.assertEqual(status, "verified")
        self.assertEqual([(d["degree"], d["year"]) for d in result["degrees"]], [("J.D.", 1993)])

    def test_paragraph_heading_and_school_paragraph_with_degree_list(self):
        # Seward & Kissel: <p> heading, school in <p><strong>, degrees in the next <ul>.
        html = """
        <main><h1>Elyse Moy</h1><p class="title">Associate</p>
        <section><div class="col-12"><p class="p-large">Education</p>
          <p><strong>University of Virginia School of Law</strong></p><ul><li>J.D., 2018</li></ul>
          <p><strong>The College of William and Mary</strong></p><ul><li>B.A., 2014</li><li><em>magna cum laude</em></li></ul>
        </div></section>
        <section><div class="col-12"><p class="p-large">Bar Admissions</p><p>New York</p></div></section>
        </main>
        """
        result, status = extract(html, self.url, self.firm)
        self.assertEqual(status, "verified")
        self.assertEqual([(d["degree"], d["year"]) for d in result["degrees"]], [("B.A.", 2014)])

    def test_heading_with_trailing_colon_keeps_entry_year(self):
        # Gibson Dunn: <h5><strong>Education:</strong></h5><ul>…</ul>, plus prose without the year.
        html = """
        <main><h1>Joe Ruckert</h1><p class="title">Associate</p>
        <p>He earned a Bachelor of Science degree in Biology, summa cum laude, from the College of William &amp; Mary.</p>
        <h2>Credentials</h2><h5><strong>Education:</strong></h5>
        <ul><li>Harvard University - 2019 Juris Doctor</li><li>College of William &amp; Mary - 2012 Bachelor of Science</li></ul>
        <h5><strong>Admissions:</strong></h5><ul><li>District of Columbia</li></ul></main>
        """
        result, status = extract(html, self.url, self.firm)
        self.assertEqual(status, "verified")
        self.assertEqual([(d["degree"], d["year"]) for d in result["degrees"]], [("B.S.", 2012)])

    def test_honorific_ms_is_not_a_degree(self):
        degrees, _ = school_degrees(["Ms. Su received her Juris Doctor from Columbia Law School and graduated "
                                     "from the College of William & Mary."], graduation_only=True)
        self.assertEqual(degrees, [])
        degrees, _ = school_degrees(["College of William & Mary, M.S., Computer Science, 2010"])
        self.assertEqual([(d["degree"], d["year"]) for d in degrees], [("M.S.", 2010)])

    def test_degree_on_both_sides_prefers_the_one_after_the_school(self):
        # Cleary: "George Washington University Law School J.D. College of William and Mary B.A."
        # can be split so a line starts with the previous school's degree.
        degrees, _ = school_degrees(["J.D. College of William and Mary B.A."])
        self.assertEqual([d["degree"] for d in degrees], ["B.A."])

    def test_former_student_is_not_credited_with_the_next_schools_degree(self):
        degrees, _ = school_degrees([
            "Georgia Institute of Technology , B.S., Chemistry , highest honors Previously a student at "
            "the College of William & Mary, where she played NCAA Division 1 soccer"
        ])
        self.assertEqual(degrees, [])

    def test_footnote_marker_after_name(self):
        # Greenberg Traurig marks some lawyers "Jeffrey A. D. Cohen&nbsp;<sup>‡</sup>".
        html = """
        <main><h1 class="name"> Jeffrey A. D. Cohen&nbsp;<sup>‡</sup> </h1><span class="main-title">Shareholder</span>
        <h2>Education</h2><ul><li>J.D., College of William and Mary, Marshall-Wythe School of Law</li></ul></main>
        """
        result, status = extract(html, self.url, self.firm)
        self.assertEqual(status, "verified")
        self.assertEqual(result["name"], "Jeffrey A. D. Cohen")

    def test_span_heading_inside_accordion_button(self):
        # Dechert: <li><button><div><span>Education</span><svg/></div></button><div>entries</div></li>
        html = """
        <head><script type="application/ld+json">{"@context":"https://schema.org","@type":"Person",
          "name":"William Kearney","alumniOf":[{"@type":"CollegeOrUniversity","name":"College of William & Mary"},
          {"@type":"CollegeOrUniversity","name":"William & Mary Law School"}]}</script></head>
        <main><h1>William Kearney</h1><p class="title">Partner</p>
        <ul class="shadow-box"><li><button><div class="flex"><span class="text-2xl">Education</span><svg></svg></div></button>
          <div class="panel"><ul><li>College of William &amp; Mary, B.A., Economics, 1992</li>
          <li>William &amp; Mary Law School, J.D., 1996</li></ul></div></li>
        <li><button><div class="flex"><span class="text-2xl">Admission</span></div></button>
          <div class="panel"><ul><li>District of Columbia</li></ul></div></li></ul></main>
        """
        result, status = extract(html, self.url, self.firm)
        self.assertEqual(status, "verified")
        self.assertEqual({(d["degree"], d["year"]) for d in result["degrees"]}, {("B.A.", 1992), ("J.D.", 1996)})

    def test_entry_div_with_nested_honors_list(self):
        # McCarter: spans for school, degree and year, then an honors list.
        html = """
        <main><h1>Ethan Whitaker</h1><p class="title">Associate</p>
        <section class="widget education"><h2 class="widgettitle">Education</h2><div class="widget-content">
          <div class="education-entry"><span class="school">William &amp; Mary Law School</span>
            <span class="degree">JD</span>, <span class="year">2022</span>
            <div class="honors"><ul><li>Online Editor, <em>William &amp; Mary Law Review</em></li></ul></div></div>
          <div class="education-entry"><span class="school">University of Tennessee</span>
            <span class="degree">BA</span>, <span class="year">2018</span></div>
        </div></section>
        <section><h2>Bar Admissions</h2><p>New Jersey</p></section></main>
        """
        result, status = extract(html, self.url, self.firm)
        self.assertEqual(status, "verified")
        self.assertEqual([(d["degree"], d["year"]) for d in result["degrees"]], [("J.D.", 2022)])

    def test_styled_div_section_title_and_configured_heading(self):
        firm = {**self.firm, "heading": [".bio-name"]}
        html = """
        <div class="bio"><div class="bio-name type__h1">Avery Harper</div><div class="pos">Partner</div></div>
        <div class="tabs__subsection"><div class="tabs__subsectionTitle type__h3">Education</div>
          <ul><li><span>J.D., University of Chicago Law School</span></li>
              <li><span>B.A., College of William &amp; Mary, 2004</span></li></ul></div>
        """
        result, status = extract(html, self.url, firm)
        self.assertEqual(status, "verified")
        self.assertEqual([(d["degree"], d["year"]) for d in result["degrees"]], [("B.A.", 2004)])

    def test_name_from_page_title_when_template_has_no_h1(self):
        html = """<html><head><title>Avery Harper | Example LLP</title></head><body>
        <nav><a>Avery Harper</a></nav>
        <div class="bio"><div class="bio-name">Avery Harper</div><div class="pos">Partner</div></div>
        <div><div class="sectionTitle">Education</div>
          <ul><li>J.D., William &amp; Mary Law School, 2011</li></ul></div></body></html>"""
        result, status = extract(html, self.url, self.firm)
        self.assertEqual(status, "verified")
        self.assertEqual((result["name"], result["title"]), ("Avery Harper", "Partner"))

    def education_result(self, entries):
        html = f"""<main><h1>Avery Harper</h1><p>Partner</p>
        <div class="credentials"><h2>Education</h2>{entries}</div>
        <div><h2>Admissions</h2><ul><li>Virginia</li></ul></div></main>"""
        result, status = extract(html, self.url, self.firm)
        return status, result and sorted((d["degree"], d["year"]) for d in result["degrees"])

    def test_degree_in_div_beside_honors_list(self):
        status, degrees = self.education_result("""<div class="field-degrees">
          <div><div class="degree">J.D., William &amp; Mary Law School, 2012</div><ul><li>Order of the Coif</li></ul></div>
          <div><div class="degree">B.A., University of Florida</div><ul><li><em>cum laude</em></li></ul></div></div>""")
        self.assertEqual((status, degrees), ("verified", [("J.D.", 2012)]))

    def test_degree_year_school_order(self):
        status, degrees = self.education_result("""<ul>
          <li><div>LL.M., 2023, New York University School of Law</div></li>
          <li><div>J.D., 2017, William &amp; Mary Law School</div><div><em>cum laude</em></div></li></ul>""")
        self.assertEqual((status, degrees), ("verified", [("J.D.", 2017)]))

    def test_law_school_listed_without_degree(self):
        status, degrees = self.education_result("""<ul>
          <li><span>William &amp; Mary Law School (2008)</span> <div><p>With Honors</p></div></li>
          <li><span>Lawrence University (2005)</span></li></ul>""")
        self.assertEqual((status, degrees), ("verified", [("J.D.", 2008)]))

    def test_undergraduate_listed_without_degree_beside_another_law_school(self):
        status, degrees = self.education_result("""<ul>
          <li><span>University of Virginia School of Law (2008)</span></li>
          <li><span>College of William &amp; Mary (2005)</span></li></ul>""")
        self.assertEqual((status, degrees), ("verified", [("Bachelor’s", 2005)]))

    def test_label_class_heading(self):
        html = """<main><h1>Avery Harper</h1><p>Partner</p><section><div class="column"><div class="credential-label">Education</div>
          <ul><li>J.D., <em>cum laude</em>, William &amp; Mary Law School</li><li>B.S., Georgia Tech</li></ul></div>
          <p>Avery is admitted in Texas and studied at William &amp; Mary.</p></section></main>"""
        result, status = extract(html, self.url, self.firm)
        self.assertEqual((status, [d["degree"] for d in result["degrees"]] if result else None), ("verified", ["J.D."]))

    def test_accordion_heading_nested_in_button(self):
        html = """<main><h1>Avery Harper</h1><p>Partner</p><div class="accordion">
          <div class="accordion__header"><button><div class="info"><p class="accordion__title">Education</p></div>
          <span>+</span></button></div>
          <div class="accordion__content"><ul><li>J.D., William &amp; Mary Law School, 1986<br>cum laude</li>
          <li>B.A., UCLA, 1969</li></ul></div></div></main>"""
        result, status = extract(html, self.url, self.firm)
        self.assertEqual(status, "verified")
        self.assertEqual([(d["degree"], d["year"]) for d in result["degrees"]], [("J.D.", 1986)])

    def test_structured_alumni_of(self):
        html = """<html><head><script type="application/ld+json">{"@type": "Person", "name": "Avery Harper",
          "alumniOf": [{"@type": "EducationalOrganization", "name": "William & Mary Law School, J.D."}]}</script></head>
          <body><main><h1>Avery Harper</h1><p>Partner</p><p>Avery studied at William &amp; Mary.</p></main></body></html>"""
        result, status = extract(html, self.url, self.firm)
        self.assertEqual(status, "verified")
        self.assertEqual([d["degree"] for d in result["degrees"]], ["J.D."])

    def test_degree_line_without_recognized_heading(self):
        html = """<main><h1>Avery Harper</h1><p>Partner</p><div class="cred"><div class="x">Schooling</div>
          <span class="item">J.D., William &amp; Mary Law School, 2004</span><span class="item">B.A., Duke University</span></div>
          <ul><li>Board of Visitors, College of William &amp; Mary</li></ul></main>"""
        result, status = extract(html, self.url, self.firm)
        self.assertEqual(status, "verified")
        self.assertEqual([(d["degree"], d["year"]) for d in result["degrees"]], [("J.D.", 2004)])

    def test_education_accordion_nested_in_list_item(self):
        html = """<main><h1>Avery Harper</h1><p>Partner</p><ul class="box"><li class="relative">
          <button><span>Education</span><svg></svg></button><div class="panel"><ul>
          <li>William &amp; Mary, B.A. (Hons), Philosophy</li><li>BPP University Law School, LL.B.</li></ul></div>
          </li></ul></main>"""
        result, status = extract(html, self.url, self.firm)
        self.assertEqual(status, "verified")
        self.assertEqual([d["degree"] for d in result["degrees"]], ["B.A."])

    def test_certificate_in_later_honors_does_not_void_degree(self):
        status, degrees = self.education_result("""<ul><li>William &amp; Mary Law School, J.D., 2004, magna cum laude;
          Public Interest Law Fellowship; Certificate, Environmental and Natural Resources Law</li></ul>""")
        self.assertEqual((status, degrees), ("verified", [("J.D.", 2004)]))

    def test_member_title_prefix_and_prose_title(self):
        html = """<main><h1>Avery Harper</h1><h2 class="bio-subtitle">Member / Co-chair, Construction Law Practice</h2>
          <h2>Education</h2><ul><li>J.D., William &amp; Mary Law School</li></ul></main>"""
        result, status = extract(html, self.url, self.firm)
        self.assertEqual((status, result["seniority"]), ("verified", "Partner"))
        html = """<main><h1>Avery Harper</h1><div>Miami Phone 305 539 8400</div>
          <p>Avery is a partner in the firm's Miami office and focuses on complex litigation.</p>
          <h2>Education</h2><ul><li>J.D., William &amp; Mary Law School</li></ul></main>"""
        result, status = extract(html, self.url, self.firm)
        self.assertEqual((status, result["title"], result["seniority"]), ("verified", "Partner", "Partner"))

    def test_collapsed_inert_accordion_and_education_outside_main(self):
        html = """<main><h1>Avery Harper</h1><p>Partner</p><div class="accordion"><button>Education</button>
          <div data-accordion-panel-inner inert=""><ul><li>J.D., William &amp; Mary Law School, 2015</li></ul></div></div></main>"""
        result, status = extract(html, self.url, self.firm)
        self.assertEqual(status, "verified")
        html = """<body><nav><a>Home</a></nav><main><h1>Avery Harper</h1><p>Partner</p></main>
          <div class="itemSection"><h3>Education</h3><p>J.D., William &amp; Mary Law School, 2015</p></div>
          <footer>Contact</footer></body>"""
        result, status = extract(html, self.url, self.firm)
        self.assertEqual(status, "verified")

    def test_other_schools_degree_before_year_is_not_borrowed(self):
        status, degrees = self.education_result("""<ul><li>University of Kentucky College of Law J.D. 2018
          University of Reading M.Sc. 2022 College of William &amp; Mary B.S. 2015</li></ul>""")
        self.assertEqual((status, degrees), ("verified", [("B.S.", 2015)]))

    def test_student_team_after_degree_entry(self):
        status, degrees = self.education_result("""<ul><li>William &amp; Mary Law School J.D. 2015
          William &amp; Mary Arbitration Team William &amp; Mary Law Review</li></ul>""")
        self.assertEqual((status, degrees), ("verified", [("J.D.", 2015)]))

    def test_major_named_international_relations(self):
        status, degrees = self.education_result("""<ul><li>J.D., Georgetown University Law Center</li>
          <li>B.A., International Relations, College of William &amp; Mary</li></ul>""")
        self.assertEqual((status, degrees), ("verified", [("B.A.", None)]))

    def test_previous_schools_trailing_degree_is_not_borrowed(self):
        status, degrees = self.education_result(
            "<ul><li>Georgetown University Law Center, J.D. William &amp; Mary, B.A.</li></ul>")
        self.assertEqual((status, degrees), ("verified", [("B.A.", None)]))
        status, degrees = self.education_result(
            "<ul><li>J.D., William &amp; Mary Law School B.A., Duke University</li></ul>")
        self.assertEqual((status, degrees), ("verified", [("J.D.", None)]))

    def test_education_in_component_attribute_json(self):
        data = '[{"title": "Tulane University", "description": "<p>B.A., 1991</p>"},' \
               ' {"title": "William &amp; Mary Law School", "description": "<p>J.D., 1995</p>"}]'
        html = f"""<main><h1>Avery Harper</h1><p>Partner</p>
          <credentials :education='{data}' :languages='[]'></credentials></main>"""
        result, status = extract(html, self.url, self.firm)
        self.assertEqual(status, "verified")
        self.assertEqual(result["name"], "Avery Harper")
        self.assertEqual([(d["degree"], d["year"]) for d in result["degrees"]], [("J.D.", 1995)])

    def test_alumni_of_only_in_structured_data(self):
        html = """<html><head><script type="application/ld+json">{"@type": "Person", "name": "Avery Harper",
          "alumniOf": [{"@type": "EducationalOrganization", "name": "William & Mary Law School"},
                       {"@type": "EducationalOrganization", "name": "Duke University"}]}</script></head>
          <body><main><h1>Avery Harper</h1><p>Partner</p><p>Avery tries cases.</p></main></body></html>"""
        result, status = extract(html, self.url, self.firm)
        self.assertEqual(status, "verified")
        self.assertEqual([d["degree"] for d in result["degrees"]], ["J.D."])

    def test_board_membership_alone_is_not_a_degree(self):
        html = """<main><h1>Avery Harper</h1><p>Partner</p><h2>Education</h2><ul><li>J.D., Duke University School of Law</li></ul>
          <h2>Community</h2><ul><li>Board of Visitors, College of William &amp; Mary</li></ul></main>"""
        result, status = extract(html, self.url, self.firm)
        self.assertNotEqual(status, "verified")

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

    def test_second_degree_from_the_same_school_in_one_entry(self):
        cases = {
            "College of William & Mary (Master of Public Policy, Accelerated BA/MPP Program, 2016) "
            "(B.A., International Relations, summa cum laude, 2015)": {("M.P.P.", 2016), ("B.A.", 2015)},
            "College of William & Mary (B.A., 2015) (M.P.P., 2016)": {("B.A.", 2015), ("M.P.P.", 2016)},
            "College of William & Mary, B.A., 2015; M.P.P., 2016": {("B.A.", 2015), ("M.P.P.", 2016)},
            "William & Mary Law School (J.D., 2012, magna cum laude) (LL.M., 2013)": {("J.D.", 2012), ("LL.M.", 2013)},
        }
        for line, expected in cases.items():
            with self.subTest(line=line):
                degrees, _ = school_degrees([line])
                self.assertEqual({(d["degree"], d["year"]) for d in degrees}, expected)

    def test_more_degree_spellings_and_activity_names(self):
        cases = {
            "Bachelor Degree, College of William & Mary, 2011": [("Bachelor’s", 2011)],
            "ML&T, William & Mary Law School, 1981": [("M.L.T.", 1981)],
            "The College of William & Mary ME Educational Leadership 2010": [("M.Ed.", 2010)],
            # The B.B.A. belongs to W&M even though another university precedes it.
            "J.D., University of Virginia School of Law M.A., History, University of Virginia "
            "B.B.A., Business, The College of William and Mary": [("B.B.A.", None)],
            "Legal Fellow, William & Mary Center for the Study of Law and Markets": [],
            "BSc, The College of William and Mary": [("B.S.", None)],
            "College of William & Mary, B.Sc., American Chemical Society Certified, 1997": [("B.S.", 1997)],
        }
        for line, expected in cases.items():
            with self.subTest(line=line):
                degrees, ambiguous = school_degrees([line])
                self.assertEqual([(d["degree"], d["year"]) for d in degrees], expected)
                self.assertFalse(ambiguous)
        # A degree separated from W&M by another school is not W&M's.
        degrees, _ = school_degrees(["B.A., University of Virginia William & Mary Law School"])
        self.assertEqual(degrees, [])

    def test_prose_graduation_with_date_or_where_clause(self):
        cases = {
            "She graduated from William & Mary in May 2026 with a B.A. in government.": [("B.A.", 2026)],
            "She graduated magna cum laude from Washington & Lee University School of Law and summa "
            "cum laude from William & Mary, where she completed her undergraduate degree in English.":
                [("Bachelor’s", None)],
        }
        for line, expected in cases.items():
            with self.subTest(line=line):
                degrees, _ = school_degrees([line], graduation_only=True)
                self.assertEqual([(d["degree"], d["year"]) for d in degrees], expected)
        degrees, _ = school_degrees(["He attended a conference at William & Mary in May 2019 with a J.D. candidate."],
                                    graduation_only=True)
        self.assertEqual(degrees, [])

    def test_bare_wm_law_school_beside_another_jd_is_not_a_jd(self):
        # Troutman's Brian Hamilton: a visiting student at W&M whose J.D. is from Maryland.
        degrees, ambiguous = school_degrees([
            "University of Maryland Francis King Carey School of Law, J.D., 2013",
            "College of William & Mary Marshall-Wythe School of Law",
            "The Pennsylvania State University, B.A., 2009",
        ])
        self.assertEqual(degrees, [])
        self.assertTrue(ambiguous)
        # Without another J.D., a bare W&M law school entry is still read as the J.D.
        degrees, _ = school_degrees(["William & Mary Law School (2008)", "Duke University, B.A., 2005"])
        self.assertEqual([(d["degree"], d["year"]) for d in degrees], [("J.D.", 2008)])
        # Jackson Lewis puts the degree on its own line; that is not another school's J.D.
        degrees, _ = school_degrees(["William & Mary Law School", "J.D.", "2014", "Ursinus College", "B.A.", "2011"])
        self.assertEqual([d["degree"] for d in degrees], ["J.D."])

    def test_visiting_law_student_is_not_a_degree(self):
        degrees, _ = school_degrees([
            "Brian was a visiting third year law student at the Marshall-Wythe School of Law at William & Mary "
            "and graduated with his J.D. from the University of Maryland’s Carey School of Law."
        ], graduation_only=True)
        self.assertEqual(degrees, [])

    def test_study_abroad_at_william_and_mary_is_not_a_degree(self):
        degrees, _ = school_degrees(["University of South Carolina School of Law, JD",
                                     "William & Mary Law School, Legal study abroad"])
        self.assertEqual(degrees, [])

    def test_bare_school_line_counts_when_its_entry_line_yields_nothing(self):
        # Seyfarth: the entry line runs into "Environmental Law and Policy Review",
        # so only the bare school line identifies the degree.
        degrees, _ = school_degrees([
            "JD, William and Mary Law School Environmental Law and Policy Review Veterans Benefits Clinic",
            "William and Mary Law School",
        ])
        self.assertEqual([d["degree"] for d in degrees], ["J.D."])

    def test_next_schools_degree_is_not_added_to_william_and_mary(self):
        for line in [
            "William & Mary, J.D., 2010; Virginia Tech, B.S., 2007",
            "William & Mary (B.A., 2007); Georgetown University Law Center (J.D., 2010)",
            "College of William & Mary, B.A., 2007; J.D., 2010, Georgetown University",
        ]:
            with self.subTest(line=line):
                degrees, _ = school_degrees([line])
                self.assertEqual(len(degrees), 1)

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
        for title in ("Retired Partner", "Retired Partner, Corporate", "Partner Emeritus (Retired)"):
            with self.subTest(title=title):
                self.assertEqual(extract(html.replace("Retired Partner", title), self.url, self.firm),
                                 (None, "inactive_title"))


class DiscoveryTests(unittest.TestCase):
    def test_source_links_keep_browser_instructions_outside_the_url(self):
        url = "https://example.com/people?school=123#results"
        self.assertEqual(format_check({"label": "William & Mary Law School", "url": url}),
                         f"[William & Mary Law School](<{url}>)")
        self.assertEqual(format_check(url + " → Education"), f"<{url}> → Education")
        self.assertEqual(format_check("Open the Education filter."), "Open the Education filter.")

    def test_crawl_counts_do_not_treat_redirects_and_missing_pages_as_read(self):
        pages = {str(index): {"status": status} for index, status in enumerate([
            "verified", "no_school", "other_affiliation", "inactive_title", "unclear_title",
            None, "error", "redirected", "no_profile", "gone",
        ])}
        with patch("pipeline.sources_report.read_json", return_value={"pages": pages}):
            self.assertEqual(crawl_numbers("example.com"), CrawlNumbers(10, 5, 1, 1, 2, 1, 1))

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

    def test_sitemap_entries_carry_lastmodified_dates(self):
        xml = b"""<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
          <url><loc>https://example.com/people/avery-harper</loc><lastmod>2026-12-01</lastmod></url>
          <url><loc>https://example.com/people/blake-lee</loc></url>
        </urlset>"""
        index, pages, dates = sitemap_entries(Response(200, "https://example.com/sitemap.xml", xml))
        self.assertEqual(index, [])
        self.assertEqual(pages, ["https://example.com/people/avery-harper",
                                 "https://example.com/people/blake-lee"])
        self.assertEqual(dates, {"https://example.com/people/avery-harper": "2026-12-01"})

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

    def test_same_firm_http_redirect_is_followed_over_https(self):
        firm = {"url": "https://example.com", "people_path": "/people"}
        client = FirmClient(firm)
        bio = "https://example.com/people/avery-harper"
        with patch.object(client, "raw", side_effect=[
            Response(200, "https://example.com/robots.txt", b"User-agent: *"),
            Response(301, "http://example.com/people/avery-harper/"),
            Response(200, bio + "/"),
        ]) as raw:
            self.assertEqual(client.get(bio).status, 200)
            self.assertEqual(raw.call_args.args[0], bio + "/")

    def test_directory_index_page_is_not_a_profile(self):
        firm = {"url": "https://www.finnegan.com", "people_path": "/en/professionals"}
        self.assertFalse(is_profile("https://www.finnegan.com/en/professionals/index.html", firm))
        self.assertTrue(is_profile("https://www.finnegan.com/en/professionals/alyssa-mottahed.html", firm))

    def test_great_jakes_api_listing_and_bio(self):
        firm = {"id": "alpha", "url": "https://example.com", "people_path": "/people",
                "api": {"type": "greatjakes", "index": "alpha_production"}}
        client = FirmClient(firm)
        person = {
            "post_type": "person", "slug": "/avery-harper", "post_title": "Avery Harper",
            "position": [{"term": "Partner"}],
            "office_location": [{"slug": "/office-locations/richmond-va", "address_locality": "Richmond"}],
            "education_fieldset": [{"degree": [{"term": "J.D."}], "school": [{"term": "William & Mary Law School"}], "year": "2011"}],
            "practice_area": [{"slug": "/litigation", "post_title": "Commercial Litigation"}],
            "full_content": "<p>Avery tries cases.</p>",
        }
        listing = {"content": {"query": {"total": 1}, "hits": {"person": {"hits": [{"_source": person}]}}}}
        bio = {"content": [{"_source": person}]}
        replies = {
            "https://example.com/robots.txt": Response(200, "", b"User-agent: *\nDisallow:"),
            "https://gj-api.com/people?search[post_type]=person&from=0": Response(200, "", json.dumps(listing).encode()),
            "https://gj-api.com/avery-harper": Response(200, "", json.dumps(bio).encode()),
        }
        with patch.object(client, "raw", side_effect=lambda url, *a, **k: replies.get(url, Response(404, url))):
            found, _, errors = discover(client)
            self.assertEqual(list(found.values()), ["https://example.com/avery-harper"])
            page = client.get("https://example.com/avery-harper")
        result, status = extract(page.body, page.url, firm)
        self.assertEqual(status, "verified")
        self.assertEqual((result["title"], result["offices"]), ("Partner", ["Richmond"]))
        self.assertEqual([(d["degree"], d["year"]) for d in result["degrees"]], [("J.D.", 2011)])

    def test_longest_profile_path_wins(self):
        firm = {"url": "https://example.com", "people_path": "/people", "profile_paths": ["/people/attorneys"]}
        self.assertTrue(is_profile("https://example.com/people/attorneys/karen-abraham", firm))
        self.assertFalse(is_profile("https://example.com/people/attorneys", firm))

    def test_root_profile_slugs_exclude_topics(self):
        firm = {"url": "https://example.com", "people_path": "/people", "root_profiles": True}
        for path in ["/harty", "/clark-daniel", "/peter-c-brockmeyer", "/w-doak-barnhardt-jr"]:
            self.assertTrue(is_profile("https://example.com" + path, firm), path)
        for path in ["/real-estate-litigation", "/about-us", "/new-sec-rule-on-climate-disclosure",
                     "/two-attorneys-elected-to-the-board", "/hipaa", "/careers", "/harty/news"]:
            self.assertFalse(is_profile("https://example.com" + path, firm), path)

    def test_people_sitemap_urls_are_trusted(self):
        firm = {"id": "alpha", "url": "https://example.com", "people_path": "/people", "directories": [],
                "people_sitemaps": ["/team-sitemap.xml"], "skip_sitemaps": True}
        client = FirmClient(firm)
        sitemap = ('<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
                   '<url><loc>https://example.com/aaronwest</loc></url></urlset>')
        replies = {
            "https://example.com/robots.txt": Response(200, "", b"User-agent: *"),
            "https://example.com/team-sitemap.xml": Response(200, "", sitemap.encode()),
        }
        with patch.object(client, "raw", side_effect=lambda url, *a, **k: replies.get(url, Response(404, url))):
            found, _, _ = discover(client)
        self.assertEqual(list(found.values()), ["https://example.com/aaronwest"])

    def test_rate_limited_request_is_retried_once_after_a_pause(self):
        firm = {"url": "https://example.com", "people_path": "/people"}
        client = FirmClient(firm)
        calls = []

        def reply(session, url, headers, delay, limit, method):
            calls.append(url)
            if len(calls) == 1:
                return Response(429, url, retry_after=2)
            return Response(200, url, b"ok")

        with patch.object(client, "request", side_effect=reply), \
                patch("pipeline.discover.time.sleep") as sleep:
            outcome = client.raw("https://example.com/people/avery-harper")
        self.assertEqual(outcome.status, 200)
        self.assertEqual(len(calls), 2)
        self.assertTrue(sleep.called)

    def test_request_cap_stops_new_requests(self):
        firm = {"url": "https://example.com", "people_path": "/people", "max_requests": 1}
        client = FirmClient(firm)
        client.requests = 1
        self.assertEqual(client.raw("https://example.com/people/avery-harper").issue, "request cap reached")

    def test_contact_header_is_sent_when_configured(self):
        with patch.dict(os.environ, {"CRAWLER_CONTACT": "you@example.com"}):
            client = FirmClient({"url": "https://example.com"})
        self.assertEqual(client.session.headers["X-Crawler-Contact"], "you@example.com")

    def test_homepage_sitemap_link_is_the_last_live_fallback(self):
        firm = {"id": "alpha", "url": "https://example.com", "people_path": "/people", "directories": []}
        client = FirmClient(firm)
        bio = "https://example.com/people/avery-harper"
        home = '<html><head><link rel="sitemap" href="/site-map.xml"></head></html>'
        sitemap = ('<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
                   f'<url><loc>{bio}</loc></url></urlset>')

        def reply(url, *args, **kwargs):
            if url.endswith("/robots.txt"):
                return Response(200, url, b"User-agent: *")
            if url.rstrip("/") == "https://example.com":
                return Response(200, url, home.encode())
            if url.endswith("/site-map.xml"):
                return Response(200, url, sitemap.encode())
            return Response(404, url)

        with patch.object(client, "raw", side_effect=reply):
            found, _, _ = discover(client)
        self.assertEqual(list(found.values()), [bio])

    def test_browser_fallback_retries_blocked_origin_once(self):
        firm = {"url": "https://example.com", "people_path": "/people"}
        client = FirmClient(firm)
        client.browser = object()
        calls = []

        def reply(session, url, headers, delay, limit, method):
            calls.append(session)
            return Response(403 if len(calls) == 1 else 200, url, b"bio")

        with patch.object(client, "request", side_effect=reply):
            outcome = client.raw("https://example.com/people/avery-harper")
            self.assertEqual(outcome.status, 200)
            self.assertIn("example.com", client.browser_origins)
            # The origin now goes straight to the browser transport.
            second = client.raw("https://example.com/people/blake-lee")
            self.assertEqual(second.status, 200)
            self.assertEqual(len(calls), 3)

    def test_saved_filter_pages_are_read_and_noise_is_ignored(self):
        firm = {
            "id": "alpha", "url": "https://example.com", "people_path": "/people",
            "skip_sitemaps": True, "directories": ["/people"],
            "check": ["https://example.com/people?school=w%26m&page=1"],
        }
        client = FirmClient(firm)

        def reply(url, *args, **kwargs):
            if url.endswith("/robots.txt"):
                return Response(200, url, b"User-agent: *")
            if url.rstrip("/") == "https://example.com/people":
                return Response(404, url)
            page = "2" if "page=2" in url else "1"
            body = {
                "1": '<a href="/people/avery-harper">Avery</a>'
                     '<a href="/attorney-advertising">Advertising</a>',
                "2": '<a href="/people/blake-lee">Blake</a>',
            }[page]
            return Response(200, url, body.encode())

        with patch.object(client, "raw", side_effect=reply):
            found, prioritized, _ = discover(client, use_filters=True)
        self.assertEqual(sorted(prioritized.values()),
                         ["https://example.com/people/avery-harper",
                          "https://example.com/people/blake-lee"])
        self.assertNotIn("https://example.com/attorney-advertising", prioritized.values())

    def test_school_search_pages_through_firm_filter(self):
        firm = {"id": "alpha", "url": "https://example.com", "people_path": "/people", "skip_sitemaps": True,
                "directories": [], "school_search": {
                    "url": "/api/search", "method": "POST", "schools": ["William & Mary Law School"],
                    "params": {"school": "{school}", "pagenum": "{page}"}, "json_field": "results"}}
        client = FirmClient(firm)
        calls = []
        def reply(url, *args, **kwargs):
            calls.append(url)
            if url.endswith("/robots.txt"):
                return Response(200, url, b"User-agent: *")
            page = 1 if "pagenum=1" in url else 2 if "pagenum=2" in url else 3
            body = {1: '<a href="/people/avery-harper">A</a>', 2: '<a href=\\"/people/blake-lee\\">B</a>', 3: ''}[page]
            return Response(200, url, json.dumps({"results": body}).encode())
        with patch.object(client, "raw", side_effect=reply):
            found, prioritized, _ = discover(client)
        self.assertEqual(sorted(prioritized.values()), ["https://example.com/people/avery-harper",
                                                         "https://example.com/people/blake-lee"])
        self.assertTrue(any("school=William+%26+Mary+Law+School" in call for call in calls))

    def test_relative_robots_sitemap_is_resolved_against_the_firm(self):
        firm = {"id": "alpha", "url": "https://example.com", "people_path": "/people", "directories": []}
        client = FirmClient(firm)
        bio = "https://example.com/people/avery-harper"
        sitemap = f'<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"><url><loc>{bio}</loc></url></urlset>'
        replies = {
            "https://example.com/robots.txt": Response(200, "", b"User-agent: *\nSitemap: /sitemap.xml"),
            "https://example.com/sitemap.xml": Response(200, "", sitemap.encode()),
        }
        with patch.object(client, "raw", side_effect=lambda url, *a, **k: replies.get(url, Response(404, url))):
            found, _, _ = discover(client)
        self.assertEqual(list(found.values()), [bio])

    def test_failed_declared_sitemap_falls_back_to_standard_locations(self):
        firm = {"id": "alpha", "url": "https://example.com", "people_path": "/people", "directories": []}
        client = FirmClient(firm)
        bio = "https://example.com/people/avery-harper"
        sitemap = f'<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"><url><loc>{bio}</loc></url></urlset>'
        replies = {
            "https://example.com/robots.txt": Response(200, "", b"User-agent: *\nSitemap: https://example.com/broken.xml"),
            "https://example.com/sitemap.xml": Response(200, "", sitemap.encode()),
        }
        with patch.object(client, "raw", side_effect=lambda url, *a, **k: replies.get(url, Response(404, url))):
            found, _, _ = discover(client)
        self.assertEqual(list(found.values()), [bio])

    def test_directory_only_adapter_uses_roster_without_fetching_sitemap(self):
        firm = {"id": "sidley.com", "url": "https://www.sidley.com", "people_path": "/en/people",
                "skip_sitemaps": True, "directories": ["/en/people"]}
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

    def test_desmarais_roster_distinguishes_root_bios_from_other_pages(self):
        firm = load_firms()["desmaraisllp.com"]
        client = FirmClient(firm)
        roster = firm["url"] + firm["people_path"]
        html = b"""<main>
          <a href="/practice-overview">Practice overview</a>
          <ul id="gallery-thumbs-wrapper">
            <li class="profile-box"><a href="/avery-harper">Avery Harper</a></li>
          </ul>
        </main>"""
        with patch.object(client, "raw", side_effect=[
            Response(200, firm["url"] + "/robots.txt", b"User-agent: *"),
            Response(200, roster, html),
        ]):
            found, _, errors = discover(client)
        self.assertEqual(list(found.values()), [firm["url"] + "/avery-harper"])
        self.assertFalse(errors)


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

    def test_live_provenance_is_kept_in_the_record(self):
        proven = {
            **self.old,
            "fetched_at": "2026-11-25T14:02:03+00:00",
            "source_url": self.old["bio"],
            "http_status": 200,
            "final_url": self.old["bio"],
            "via": "browser",
        }
        reconcile(self.catalog, observation(proven, "2026-11-25"))
        record = self.catalog["people"][new_id(self.old)]
        self.assertEqual(record["fetched_at"], "2026-11-25T14:02:03+00:00")
        self.assertEqual(record["http_status"], 200)
        self.assertEqual(record["via"], "browser")

    def test_provenance_survives_a_later_fetch_that_omits_it(self):
        first = {**self.old, "fetched_at": "2026-11-24T10:00:00+00:00", "via": "browser"}
        reconcile(self.catalog, observation(first, "2026-11-24"))
        reconcile(self.catalog, observation(self.old, "2026-11-25"))
        record = self.catalog["people"][new_id(self.old)]
        self.assertEqual(record["fetched_at"], "2026-11-24T10:00:00+00:00")
        self.assertEqual(record["via"], "browser")

    def test_publish_omits_provenance_from_the_public_payload(self):
        proven = {
            **self.old,
            "fetched_at": "2026-11-25T14:02:03+00:00",
            "source_url": self.old["bio"],
            "http_status": 200,
            "final_url": self.old["bio"],
            "via": "browser",
            "proxy_asn": "AS12345",
        }
        reconcile(self.catalog, observation(proven, "2026-11-25"))
        firms = {
            "alpha": {"id": "alpha", "name": "Alpha", "url": "https://example.com", "rank": 1},
            "beta": {"id": "beta", "name": "Beta", "url": "https://example.org", "rank": 2},
        }
        with patch("pipeline.catalog.write_json") as write:
            payload = publish(self.catalog, firms, "2026-11-25")
        profile = payload["people"][0]
        self.assertEqual(set(profile), {
            "name", "firm", "bio", "title", "seniority", "offices", "practices", "degrees", "id", "verified", "changed",
        })
        self.assertNotIn("repository", payload)
        self.assertEqual(write.call_count, 2)


class DisplayDegreeTests(unittest.TestCase):
    def test_abbreviations_drop_periods(self):
        for label, shown in [("J.D.", "JD"), ("LL.M.", "LLM"), ("B.A.", "BA"), ("M.P.A.", "MPA"),
                             ("Ph.D.", "PhD"), ("M.Ed.", "MEd"), ("M.Acc.", "MAcc"), ("Law degree", "Law degree")]:
            self.assertEqual(display_degree(label), shown)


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


class GenericDegreeTests(unittest.TestCase):
    def test_manual_entry_preserves_explicit_degree_type(self):
        degree, = degree_for({"school": "College of William and Mary (law school)", "degree": "J.D."})
        self.assertEqual((degree["degree"], degree["year"]), ("J.D.", None))

    def test_generic_level_dropped_when_specific_degree_named(self):
        html = """<html><body><main><h1>Thomas R. Frantz</h1><p class="title">Partner</p>
        <p>Tom graduated from the College of William & Mary with an accounting degree in 1970.
        He received his Masters in law and taxation from William & Mary in 1981.</p>
        <h2>Education</h2><ul><li>College of William & Mary School of Law (LLM)</li>
        <li>College of William & Mary School of Law (J.D.)</li><li>College of William & Mary (B.B.A.)</li></ul>
        </main></body></html>"""
        result, status = extract(html, "https://example.com/people/frantz", {"id": "alpha", "url": "https://example.com"})
        self.assertEqual(status, "verified")
        self.assertEqual(sorted(item["degree"] for item in result["degrees"]), ["B.B.A.", "J.D.", "LL.M."])


class TidyTests(unittest.TestCase):
    def test_names(self):
        cases = {
            "Dr. Frank Zhu": "Frank Zhu",
            "Karen E. Flanagan, P.C.": "Karen E. Flanagan",
            "Tolga Gulmen, Ph.D.": "Tolga Gulmen",
            "Cecil E. Martin, III": "Cecil E. Martin III",
            "Thomas ''Jeff'' Jefferson, IV": "Thomas “Jeff” Jefferson IV",
            "Ciara L. Harper Play Audio Recording of Name Pronunciation": "Ciara L. Harper",
            "J. Thomas (Tommy) Miller": "J. Thomas (Tommy) Miller",
        }
        for raw, shown in cases.items():
            self.assertEqual(tidy_name(raw), shown)

    def test_titles(self):
        places = {"Chicago", "Greenville", "Washington, DC", "Dallas", "Detroit", "New York"}
        cases = {
            "Partner Chicago": "Partner",
            "Associate | Greenville": "Associate",
            "Partner Washington, D.C. (Dupont Circle)": "Partner",
            "Senior Associate Detroit (Southfield)": "Senior Associate",
            "Partner Global Regulatory": "Partner, Global Regulatory",
            "Associate Attorney": "Associate Attorney",
            "Partner in Charge – Chicago": "Partner in Charge – Chicago",
            "Partner Baker & McKenzie LLP New York": "Partner",
            "Shareholder,Co-Chair, Workplace Policy Institute": "Shareholder, Co-Chair, Workplace Policy Institute",
            "Partner Co-Chair, Government Contracts &amp; Global Trade Practice": "Partner, Co-Chair, Government Contracts & Global Trade Practice",
            '[{"name":"Counsel"}]': "Counsel",
            "Associate *": "Associate",
        }
        for raw, shown in cases.items():
            self.assertEqual(tidy_title(raw, "Baker McKenzie", places), shown)
        self.assertEqual(tidy_title("Chief Executive Officer of Wilson Sonsini", "Wilson Sonsini", places), "Chief Executive Officer")

    def test_seniority_for_clerks_and_chairs(self):
        self.assertEqual(get_title("Law Clerk, Mergers and Acquisitions"), "Associate")
        self.assertEqual(get_title("Co-Chair, State Attorneys General"), "Partner")
        self.assertEqual(get_title("Chief Administrative Officer"), "Support")

    def test_offices(self):
        self.assertEqual(tidy_offices(["Baker Botts - Dallas", "Virtual", "Dallas"]), ["Dallas"])


class LedgerTests(unittest.TestCase):
    def person(self, firm="alpha", title="Associate", seniority="Associate", bio="https://example.com/people/avery"):
        return {"name": "Avery J. Harper", "firm": firm, "bio": bio, "title": title, "seniority": seniority,
                "offices": ["Richmond"], "practices": [], "verified": "2026-12-01",
                "degrees": [{"degree": "J.D.", "year": 2018, "evidence": "J.D., William & Mary Law School, 2018"}]}

    def entries(self, changes, before, after, decisions=(), applied=()):
        firms = {"alpha": {"name": "Alpha LLP"}, "beta": {"name": "Beta LLP"}}
        return ledger_entries(changes, before, after, firms, list(decisions), set(applied), "crawl", "2026-12-01 09:30 UTC")

    def test_added_cites_degree_evidence(self):
        new = self.person()
        [entry] = self.entries([{"id": "a", "fields": {"listing": {"after": new["bio"]}}}], {}, {"a": new})
        self.assertEqual(entry["type"], "Added")
        self.assertIn("JD 2018", entry["details"])
        self.assertIn("J.D., William & Mary Law School, 2018", entry["why"])

    def test_promotion_from_bio(self):
        old, new = self.person(), self.person(title="Partner", seniority="Partner")
        changes = [{"id": "a", "fields": {"seniority": {"before": "Associate", "after": "Partner"},
                                          "title": {"before": "Associate", "after": "Partner"}}}]
        [entry] = self.entries(changes, {"a": old}, {"a": new})
        self.assertEqual(entry["type"], "Promotion")
        self.assertIn("Associate → Partner", entry["details"])
        self.assertIn("re-read on 2026-12-01", entry["why"])

    def test_move_and_removal_reasons(self):
        old, new = self.person(), self.person(firm="beta", bio="https://beta.example/people/avery")
        changes = [{"id": "a", "fields": {"firm": {"before": "alpha", "after": "beta"}, "bio": {"before": old["bio"], "after": new["bio"]}}}]
        [moved] = self.entries(changes, {"a": old}, {"a": new})
        self.assertEqual((moved["type"], moved["details"]), ("Moved firms", "Alpha LLP → Beta LLP"))
        hide = {"id": "hide-1", "action": "hide", "bio": old["bio"], "reason": "Bio is an In Memoriam page."}
        [removed] = self.entries([{"id": "a", "fields": {"listing": {"before": old["bio"]}}}], {"a": old}, {},
                                 [hide], {"hide-1"})
        self.assertEqual(removed["type"], "Removed")
        self.assertEqual(removed["why"], "Manual decision: Bio is an In Memoriam page.")


class FetchBioTests(unittest.TestCase):
    def test_missing_suffix_page_falls_back_to_plain_bio(self):
        class Client:
            def __init__(self): self.calls = []
            def get(self, url, conditional=None):
                self.calls.append(url)
                status = 404 if url.endswith("/in-depth") else 200
                return Response(status=status, url=url, body=b"<h1>Charles King</h1>")
        firm = {"bio_suffix": "in-depth"}
        client = Client()
        outcome = fetch_bio(client, "https://www.cooley.com/people/charles-king/in-depth", firm)
        self.assertEqual(outcome.status, 200)
        self.assertEqual(outcome.url, "https://www.cooley.com/people/charles-king")
        # Without a suffix rule a 404 stays a 404.
        outcome = fetch_bio(Client(), "https://www.example.com/people/a/in-depth", {})
        self.assertEqual(outcome.status, 404)


if __name__ == "__main__":
    unittest.main()


class LinkedInYearTests(unittest.TestCase):
    def test_fills_only_the_named_missing_degree(self):
        degrees = [{"degree": "B.A.", "year": None, "evidence": "B.A., W&M"},
                   {"degree": "J.D.", "year": None, "evidence": "J.D., W&M"}]
        filled = fill_years(degrees, {"JD": 2015}, "J.D., 2012 – 2015")
        self.assertEqual([(d["degree"], d["year"]) for d in filled], [("B.A.", None), ("J.D.", 2015)])
        self.assertIsNone(degrees[1]["year"])

    def test_single_open_degree_takes_a_differently_labelled_year(self):
        filled = fill_years([{"degree": "B.A.", "year": None, "evidence": "x"}], {"BBA": 2016}, "BBA, 2016")
        self.assertEqual(filled[0]["year"], 2016)

    def test_rejects_bad_years(self):
        with self.assertRaises(ValueError):
            fill_years([{"degree": "J.D.", "year": None}], {"JD": 1890}, "x")
        with self.assertRaises(ValueError):
            fill_years([{"degree": "B.A.", "year": 2012}, {"degree": "J.D.", "year": None}], {"JD": 2009}, "x")

    def test_nothing_to_fill_returns_none(self):
        self.assertIsNone(fill_years([{"degree": "J.D.", "year": 2010}], {"JD": 2010}, "x"))
