from html import unescape
import json
import re
from copy import copy
from datetime import datetime, timezone
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from .common import CONFIG, folded, read_json, site_host, url_path

PRACTICES = read_json(CONFIG / "practices.json")
SCHOOL = re.compile(
    r"\b(?:the\s+)?(?:college\s+of\s+)?william\s*(?:&|and)\s*mary\b"
    r"(?:[ ,’']+(?:law\s+school|(?:marshall[–— -]+wythe\s+)?school\s+of\s+law|"
    r"raymond\s+a\.?\s+mason\s+school\s+of\s+business))?"
    r"|\bmarshall[–— -]+wythe\s+(?:school\s+of\s+law|law\s+school)\b"
    r"(?:(?:,\s*|\s+at\s+)(?:the\s+)?college\s+of\s+william\s*(?:&|and)\s*mary\b)?"
    r"|\braymond\s+a\.?\s+mason\s+school\s+of\s+business\b",
    re.I,
)
DEGREES = {
    "J.D.": r"j[.\s]*d\.?|juris doctor|doctor of jurisprudence|juris doctorate|law degree",
    "LL.M.": r"ll[.\s]*m\.?|master of laws",
    "LL.B.": r"ll[.\s]*b\.?|bachelor of laws",
    "M.L.T.": r"m[.\s]*l[.\s]*&[.\s]*t\.?|master of law and taxation",
    "S.J.D.": r"s[.\s]*j[.\s]*d\.?|j[.\s]*s[.\s]*d\.?|doctor of juridical science",
    "B.A.": r"b[.\s]*a\.?|a[.\s]*b\.?|bachelor of arts",
    "B.S.": r"b[.\s]*s(?:c)?\.?|s[.\s]*b\.?|bachelor of science",
    "B.B.A.": r"b[.\s]*b[.\s]*a\.?|bachelor of business administration",
    "B.Ed.": r"b[.\s]*ed\.?|bachelor of education",
    "B.F.A.": r"b[.\s]*f[.\s]*a\.?|bachelor of fine arts",
    "M.B.A.": r"m[.\s]*b[.\s]*a\.?|master of business administration|executive mba",
    "M.A.": r"m[.\s]*a\.?|a[.\s]*m\.?|master of arts",
    # Not the honorific in "Ms. Su received her J.D."
    "M.S.": r"(?!(?-i:Ms)\.?\s+[A-Z])m[.\s]*s(?:c)?\.?|master of science",
    "M.Acc.": r"m[.\s]*acc\.?|master of accounting|master of accountancy",
    "M.P.P.": r"m[.\s]*p[.\s]*p\.?|master of public policy",
    "M.P.H.": r"m[.\s]*p[.\s]*h\.?|master of public health",
    "M.Ed.": r"m[.\s]*ed\.?|master of education|(?-i:ME(?=\s+Educat))",
    "M.L.S.": r"m[.\s]*l[.\s]*s\.?|master of legal studies",
    "M.P.A.": r"m[.\s]*p[.\s]*a\.?|master of public administration",
    "Ph.D.": r"ph[.\s]*d\.?|doctor of philosophy",
    "Ed.D.": r"ed[.\s]*d\.?|doctor of education",
    "Ed.S.": r"ed[.\s]*s\.?|educational specialist|education specialist",
    "Bachelor’s": r"bachelor(?:[’']?s)?(?: degree)?|undergraduate degree|baccalaureate",
    "Master’s": r"master[’']?s(?: degree)?|graduate degree",
    "Doctorate": r"doctoral degree|doctorate",
}
DEGREE_PATTERN = re.compile(
    r"(?<![\w.])(?:" + "|".join(f"(?P<d{i}>{value})" for i, value in enumerate(DEGREES.values()))
    + r")(?![A-Za-z])", re.I,
)
YEAR = re.compile(r"\b(19[2-9]\d|20[0-3]\d)\b")
UNCONFERRED = re.compile(
    r"\b(?:expected|anticipated|candidate|pursuing|honorary|non[ -]degree|certificate|"
    r"visiting student|summer program|study abroad|coursework|attended|did not graduate|studied at)\b", re.I
)
TITLE_WORDS = r"(?:partner|counsel|associate|attorney|lawyer|solicitor|paralegal|agent|advisor|adviser|analyst|assistant|consultant|coordinator|director|manager|officer|specialist|strategist|fellow|secretary|administrator|librarian|president|engineer|scientist|intern|professional|clerk|trainee|economist|advocate|technologist|broker)"
TITLE_STOP = re.compile(r"\b(?:prior|represents|representation|graduated|received|focuses|serves|joined|works|advises|includes|experience|their|with|his|her|was|is)\b", re.I)
SCHOOL_PUBLICATION = re.compile(
    r"^\s+(?:law review|law journal|business law review|bill of rights|journal|law quarterly|law symposium|"
    r"environmental law and policy review|national trial team|trial team|moot court|"
    r"(?:[a-z&'-]+\s+){0,3}(?:team|review|journal|society|clinic|council|club|scholars?|fellows?|"
    r"cent(?:er|re)|institute|program|project|tournament|competition|conference))\b", re.I,
)
PROSE_TITLE = re.compile(
    r"\bis (?:a|an|the)\s+(?:founding |managing |senior |equity |national |firm )?"
    r"(partner|of counsel|senior counsel|counsel|associate|shareholder|member(?!\s+of\b)|principal)\b", re.I)
CONTACT_DETAIL = re.compile(r"@|\b\d{3}[.\s-]+\d{3}[.\s-]*\d{4}\b|\+\d[\d .()-]{7,}")
NAME = re.compile(r'''^[^\W\d_]+[\w.'’\-]*(?:[ ,]+[\w.'’"“”()\-]+){1,8}$''', re.UNICODE)
EDUCATION = re.compile(r"^(?:education|academic background|academic credentials|qualifications and education)\s*:?$", re.I)
PRACTICE_HEAD = re.compile(r"^(?:practices?|practice areas?|areas? of focus|expertise|services|capabilities|industries|focus areas|related practices|additional service areas)$", re.I)
BIO_PATH = re.compile(
    r"^/(?:(?:en(?:-[a-z]{2})?|us)/)?(?:people|attorneys|professionals|lawyers|lawyer|"
    r"attorney|bios|our-people|our-professionals|our-team|team|lawyers-advisors|professional|"
    r"our-attorneys|person|profiles?)(?:/|[-_])", re.I
)
OFFICE_PATH = re.compile(r"/(?:offices?|locations?)(?:/|[-_])", re.I)
PRACTICE_PATH = re.compile(r"/(?:practices?|services|expertise|areas-of-focus|capabilities|industries)(?:/|[-_])", re.I)
CITY_ALIASES = {
    "washington": "Washington, DC", "washington dc": "Washington, DC",
    "washington d c": "Washington, DC",
    "washington d c region": "Washington, DC", "dc": "Washington, DC",
    "district of columbia": "Washington, DC", "new york": "New York",
    "new york city": "New York", "new york ny": "New York", "nyc": "New York",
    "manhattan": "New York", "los angeles downtown": "Los Angeles",
    "san francisco bay area": "San Francisco", "sf": "San Francisco",
    "silicon valley palo alto": "Silicon Valley", "silicon valley menlo park": "Silicon Valley",
    "st louis": "St. Louis", "saint louis": "St. Louis", "st paul": "St. Paul",
    "the hague": "The Hague", "sao paulo": "São Paulo", "dusseldorf": "Düsseldorf",
    "mexico city": "Mexico City", "ciudad de mexico": "Mexico City", "ho chi minh city": "Ho Chi Minh City",
    "hong kong sar": "Hong Kong", "richmond virginia": "Richmond",
    "tysons client center": "Tysons", "tysons corner": "Tysons",
    "twin cities": "Minneapolis–St. Paul", "research triangle park": "Research Triangle Park",
}
CITY_NAMES = (
    "Abu Dhabi|Albany|Albuquerque|Alexandria|Amsterdam|Anchorage|Ann Arbor|Atlanta|Austin|Baltimore|"
    "Bangkok|Beijing|Bellevue|Berlin|Birmingham|Boston|Boulder|Brussels|Buffalo|Charlotte|Charlottesville|Chicago|"
    "Cincinnati|Cleveland|Columbia|Columbus|Dallas|Denver|Detroit|Dubai|Fort Lauderdale|Fort Worth|"
    "Frankfurt|Geneva|Grand Rapids|Greenville|Hamburg|Harrisburg|Hartford|Hong Kong|Houston|Indianapolis|"
    "Irvine|Jackson|Jacksonville|Kansas City|Las Vegas|London|Los Angeles|Louisville|Madrid|Manchester|"
    "Melbourne|Memphis|Miami|Milan|Milwaukee|Minneapolis|Munich|Nashville|Newark|New Orleans|New York|"
    "Norfolk|Oakland|Orange County|Orlando|Palo Alto|Paris|Philadelphia|Phoenix|Pittsburgh|Portland|"
    "Princeton|Raleigh|Richmond|Riyadh|Sacramento|Salt Lake City|San Antonio|San Diego|San Francisco|"
    "San Jose|Santa Monica|Seattle|Seoul|Shanghai|Silicon Valley|Singapore|Spokane|Stamford|Sydney|"
    "Tallahassee|Tampa|Tel Aviv|Tokyo|Toronto|Tucson|Tysons|Vancouver|Vienna|Virginia Beach|"
    "Washington, DC|West Palm Beach|White Plains|Wilmington|Winston-Salem|Zurich"
).split("|")
CITY_ALIASES.update({folded(city): city for city in CITY_NAMES if folded(city) not in CITY_ALIASES})


INVISIBLE_TEXT = str.maketrans("", "", "\u200b\u200c\u200d\u2060\ufeff")

def text(node):
    return " ".join(node.get_text(" ", strip=True).translate(INVISIBLE_TEXT).split())


TOPIC_WORDS = set("""the and of in for to a an with on at from by new law laws act rule rules court courts update
alert news event events webinar firm client clients services service practice practices industry industries
careers career about contact privacy policy terms people professionals professional attorneys attorney lawyers
offices office locations location insights publications publication blog blogs podcast disclaimer sitemap search
us our your how what why when is are vs state federal tax llc inc group team center program diversity inclusion
pro bono legal regulatory compliance litigation finance financial real estate energy health care employment labor
ip intellectual property technology data security corporate banking bankruptcy insurance environmental government
international trade antitrust securities appellate construction family trusts estates immigration municipal
public private equity capital markets funds investment mergers acquisitions transactions tort product products
liability cyber cannabis sports entertainment media food beverage agriculture aviation transportation hospitality
education nonprofit hipaa home index resources resource subscribe login payment pay portal alumni leadership
experience overview culture community values history mission awards recognition rankings covid gdpr ai esg
elected joins named announces welcomes adds board""".split())


def is_profile(url, firm):
    if not site_host(url) or site_host(url) not in {site_host(firm["url"]), *firm.get("hosts", [])}:
        return False
    path = url_path(url)
    tail = re.sub(r"\.(?:html?|aspx?|php)$", "", path.rsplit("/", 1)[-1], flags=re.I)
    ignored = {"index", "a-z", "search", "all", "list", "directory", "pdf", "alumni", "careers"}
    if not tail or tail.lower() in ignored or len(tail) == 1 or not re.search(r"[a-z]", tail, re.I):
        return False
    if re.search(r"\.(?:pdf|vcf|png|jpg|xml|zip|docx?)$", path, re.I):
        return False
    if any(re.fullmatch(pattern, path, re.I) for pattern in firm.get("profile_patterns", [])):
        return True
    if firm.get("api") and re.fullmatch(r"/[^/]+", path):
        # API-listed bios live at root-level slugs.
        return True
    if firm.get("root_profiles") and re.fullmatch(r"/[a-z][a-z'’.]*(?:[-_][a-z0-9'’.]+){0,4}", path, re.I):
        # Sites that publish bios at the root alongside articles and practices:
        # accept short name-like slugs only.
        tokens = re.split(r"[-_]", path[1:].casefold())
        if not (set(tokens) & TOPIC_WORDS) and not any(re.fullmatch(r"\d{2,}", token) for token in tokens):
            return True
    if any(path.casefold() == prefix.casefold().rstrip("/")
           for prefix in [firm["people_path"], *firm.get("directories", []), *firm.get("profile_paths", [])]):
        return False
    for prefix in sorted([firm["people_path"], *firm.get("profile_paths", [])], key=len, reverse=True):
        if path.casefold().startswith(prefix.casefold().rstrip("/") + "/"):
            remainder = path[len(prefix.rstrip("/")) + 1:]
            break
    else:
        match = BIO_PATH.match(path)
        if not match:
            return False
        remainder = path[match.end():]
    pieces = remainder.split("/")
    if pieces[-1].lower() == firm.get("bio_suffix"):
        pieces.pop()
    return bool(pieces) and (len(pieces) == 1 or (len(pieces) == 2 and len(pieces[0]) == 1))


def persons_from_json(node):
    if isinstance(node, list):
        for item in node:
            yield from persons_from_json(item)
    if isinstance(node, dict):
        kind = node.get("@type", [])
        if kind == "Person" or (isinstance(kind, list) and "Person" in kind):
            yield node
        yield from persons_from_json(node.get("@graph", []))
        yield from persons_from_json(node.get("mainEntity", []))


def structured_person(soup, name):
    for script in soup.select("script[type='application/ld+json']"):
        try:
            contents = json.loads(script.string or script.get_text())
        except (ValueError, TypeError):
            continue
        for person in persons_from_json(contents):
            label = person.get("name")
            if isinstance(label, str) and folded(label) == folded(name):
                return person
    return {}


BLOCKS = ["li", "p", "div", "dd", "dt", "td", "ul", "ol", "table"]


def block_lines(container, nested=False):
    """Text of each list item, paragraph, and innermost block in document order.

    A list item keeps its inline text but not nested lists. A short group of
    leaf blocks (school, degree, and year in separate elements) is also kept
    as one line so the degree stays paired with its school.
    """
    lines = []
    for item in container.find_all(["li", "p", "div", "dd", "dt", "td"]):
        parent = item.parent
        inside_entry = False
        while parent is not None and parent is not container:
            if parent.name in {"li", "p"}:
                inside_entry = True
                break
            parent = parent.parent
        if inside_entry and not nested:
            continue
        if item.name in {"li", "p"}:
            clipped = item
            if item.find(["ul", "ol"]):
                clipped = copy(item)
                for sublist in clipped.select("ul,ol"):
                    sublist.decompose()
            label = text(clipped)
        elif item.find(BLOCKS):
            # Honors lists nested in an entry ("<div class=honors><ul>…") do not
            # split the school, degree, and year spans around them.
            clipped = item
            if item.find(["ul", "ol"]):
                clipped = copy(item)
                for sublist in clipped.select("ul,ol"):
                    sublist.decompose()
            leaves = clipped.find_all(["div", "dd", "dt", "td", "span"], recursive=False)
            label = text(clipped) if 2 <= len(leaves) <= 4 and not clipped.find(["li", "p"]) \
                and len(text(clipped)) <= 200 and all(not leaf.find(BLOCKS) for leaf in leaves) else ""
            if not label and item.find(["h3", "h4", "h5", "h6"], recursive=False) \
                    and not item.find(["li", "ul", "ol"]) and len(text(item)) <= 250:
                # An entry with its own subheading: "<h4>JD 2016</h4><p>School</p>".
                label = ", ".join(item.stripped_strings)
        else:
            label = text(item)
        if label:
            lines.append(label)
    return lines


def following_sections(root, heading_pattern):
    # Many firm templates style a div or span as the section heading.
    # A paragraph, span, or bold line that reads only "Education" is a heading as well.
    for heading in root.select("h2,h3,h4,h5,h6,legend,summary,dt,[role='heading'],p,strong,b,span,"
                               "[class*='itle'],[class*='eading'],[class*='abel'],[class*='type__h']"):
        if not heading_pattern.fullmatch(text(heading)):
            continue
        # Climb out of wrappers that hold only the heading, such as an accordion
        # button, then look at the following siblings of each level.
        levels = [heading]
        while (len(levels) < 6 and levels[-1].parent is not None
               and levels[-1].parent.name not in {"main", "body", "article", "section"}
               and text(levels[-1].parent).startswith(text(heading))
               and len(text(levels[-1].parent)) <= len(text(heading)) + 3):
            levels.append(levels[-1].parent)
        if levels[-1].parent is not None:
            levels.append(levels[-1].parent)
        # An h3 section can hold h4 entry headings ("JD 2016"); only a heading of
        # the same or a higher level ends it. A styled div heading has no level,
        # so any heading ends its section.
        rank = int(heading.name[1]) if re.fullmatch(r"h[1-6]", heading.name or "") else 0
        ends = [f"h{number}" for number in range(1, (rank or 6) + 1)]
        for level in levels:
            if not level or level.name in {"main", "body", "article"}:
                break
            pieces = []
            for sibling in level.find_next_siblings(limit=10):
                if sibling.name in {*ends, "legend", "summary"}:
                    break
                if sibling.find(ends):
                    break
                if sibling.find(["li", "p", "div", "dd", "td"]):
                    pieces.extend(block_lines(sibling))
                elif text(sibling):
                    pieces.append(text(sibling))
                following = sibling.find_next_sibling()
                if (sibling.name in {"p", "div", "strong", "b", "span"} and following is not None
                        and following.name in {"ul", "ol"} and len(text(sibling)) <= 120
                        and not DEGREE_PATTERN.search(text(sibling))):
                    # "<p>School</p><ul><li>B.A., 2014</li></ul>": keep the school with its degrees.
                    pieces.append(", ".join([text(sibling), *block_lines(following)]))
            if pieces:
                yield from dict.fromkeys(pieces)
                break


LAW_SCHOOL = re.compile(r"\b(?:law school|school of law|law center|college of law|faculty of law)\b|\bj\.?\s?d\b", re.I)


INSTITUTION = re.compile(r"\b(?:university|college|school|institute|academy|polytechnic|law center)\b", re.I)
HONORS_WORDS = {"cum", "magna", "summa", "laude", "with", "high", "highest", "honors", "honours",
                "distinction", "and", "order", "of", "the", "coif", "phi", "beta", "kappa"}


def trailing_degrees(rest, position):
    """Further degrees in the same school entry, e.g. "(B.A., 2015) (M.P.P., 2016)".

    Each further degree must follow the previous degree's year with only
    punctuation or honors between them, and no other school may be named
    before its year or right after it ("J.D., 2010, Georgetown University").
    """
    found = []
    while True:
        year = YEAR.search(rest, position)
        if not year or year.start() - position > 100 or re.search(r"[;)]", rest[position:year.start()]) \
                or INSTITUTION.search(rest[position:year.start()]):
            return found
        following = DEGREE_PATTERN.search(rest, year.end())
        if not following:
            return found
        gap = rest[year.end():following.start()]
        if len(gap) > 60 or re.search(r"\d", gap) or not re.search(r"[;,()]", gap) \
                or any(word.casefold() not in HONORS_WORDS for word in re.findall(r"[A-Za-z]+", gap)):
            return found
        label = list(DEGREES)[int(following.lastgroup[1:])]
        own_year = YEAR.search(rest, following.end())
        if own_year and (own_year.start() - following.end() > 100
                         or re.search(r"[;()]", rest[following.end():own_year.start()])
                         or INSTITUTION.search(rest[following.end():own_year.start()])):
            own_year = None
        tail = re.split(r"[;()]", rest[(own_year or following).end():])[0]
        if INSTITUTION.search(tail):
            return found
        found.append((label, int(own_year.group()) if own_year else None))
        if not own_year:
            return found
        position = following.end()


def school_degrees(lines, graduation_only=False, infer=True):
    matches = {}
    ambiguous = False
    # In an education list, another law school beside a bare W&M entry
    # indicates that the W&M entry is the undergraduate degree.
    other_law_school = any(LAW_SCHOOL.search(line) and not SCHOOL.search(line) for line in lines)
    # A J.D. from another law school means a bare W&M law school entry was not the J.D.
    # (e.g. a visiting student), so it is held for review instead of inferred.
    other_jd = any(
        re.search(r"\b(?:law school|school of law|law center|college of law|faculty of law)\b", line, re.I)
        and not SCHOOL.search(line)
        and any(match.lastgroup == "d0" for match in DEGREE_PATTERN.finditer(line))
        for line in lines
    )
    for line in lines:
        if len(line) > 650 or not SCHOOL.search(line):
            continue
        if not DEGREE_PATTERN.search(line) and any(
            line != other and line in other and DEGREE_PATTERN.search(other)
            and school_degrees([other], graduation_only, infer=False)[0] for other in lines
        ):
            # The school name alone, repeated from an entry already read with its degree.
            continue
        # Only words in the same entry as the school (not later honors after
        # a semicolon) can mark the degree as unconferred.
        local = [re.split(r"[;•|]", line[:hit.start()])[-1] + hit.group() + re.split(r"[;•|]", line[hit.end():])[0]
                 for hit in SCHOOL.finditer(line)]
        if any(UNCONFERRED.search(entry) for entry in local):
            ambiguous = True
            continue
        schools = [hit for hit in SCHOOL.finditer(line) if not SCHOOL_PUBLICATION.search(line[hit.end():])]
        for school in schools:
            before = line[max(0, school.start() - 125):school.start()]
            after = line[school.end():school.end() + 125]
            # The matching degree and year must be in the same education entry.
            # For prose, require an explicit degree or a graduation phrase next to the school.
            if graduation_only and not re.search(
                r"\b(?:graduat\w*|earn\w*|receiv\w*|obtain\w*|holds?|awarded|completed)\b", line, re.I
            ):
                continue
            if re.search(r"\b(?:adjunct|professor|taught|lectur\w*|faculty)\b", before[-55:], re.I):
                continue
            segment = re.split(r"[;•|]", before)[-1]
            years = list(re.finditer(r"\b\d{4}\b\s*,?\s+", segment))
            local_before = segment[years[-1].end():] if years else segment
            if years and not local_before.strip(" ,") and "," in years[-1].group():
                # "J.D., 2017, School": the year sits between degree and school.
                local_before = segment[years[-2].end() if len(years) > 1 else 0:]
            local_after = re.split(r"[;•|]", after)[0]
            left = [
                match for match in DEGREE_PATTERN.finditer(local_before)
                if not re.search(r"\b(?:at|from|of)\s+(?:the\s+)?(?:university|college|school)\b",
                                 local_before[match.end():], re.I)
            ]
            law_school = bool(re.search(r"law\s+school|school\s+of\s+law", school.group(), re.I))
            right_degree = DEGREE_PATTERN.search(local_after)
            closest_left = left[-1] if left else None
            if closest_left and right_degree and re.search(
                    r"\b(?:university|college|school|institute|law center)\b[^,;]*,?\s*$",
                    local_before[:closest_left.start()], re.I):
                # "Other School, J.D. William & Mary, B.A.": the degree trails the previous
                # school. Without a degree after W&M ("Other School B.B.A., Business,
                # William & Mary") the degree before W&M is its own.
                closest_left = None
            if closest_left:
                connector = local_before[closest_left.end():]
                if INSTITUTION.search(SCHOOL.sub("", connector)):
                    # "B.A., University of Virginia William & Mary": another school intervenes.
                    closest_left = None
            if closest_left:
                if len(connector) > 75 or re.search(
                    r"\b(?:clerk\w*|intern(?:s|ship|ships|ed)?|teach\w*|taught|research\w*|studied|visiting|"
                    r"student|attended|attending|enrolled|transferred|previously)\b|"
                    r"\b(?:from|at)\b[^,;]+\b(?:from|at)\b", connector, re.I
                ):
                    closest_left = None
                if graduation_only and not re.search(r"\b(?:from|at|by)\s+(?:the\s+)?$", connector, re.I):
                    closest_left = None
            if right_degree and right_degree.start() > 48:
                right_degree = None
            # "from W&M with a B.A.", "from W&M in May 2026 with a B.A.",
            # "from W&M, where she completed her undergraduate degree".
            if graduation_only and right_degree and not re.match(
                r"\s*,?\s*(?:in\s+(?:[A-Z][a-z]+\s+)?\d{4}\s*,?\s*)?(?:with|awarded|conferred|granted)\b"
                r"|\s*,\s*where\s+(?:she|he|they)\s+(?:completed|earned|received|obtained)\s+(?:her|his|their|an?)\b",
                local_after[:right_degree.start()], re.I
            ):
                right_degree = None
            degree = closest_left or right_degree
            if (not graduation_only and closest_left and right_degree
                    and (right_degree.start() + 6 < len(local_before) - closest_left.end()
                         # "J.D. William & Mary B.A.": the leading degree belongs to the previous school.
                         # (unless another school follows: "J.D., W&M Law School B.A., Duke").
                         or (not local_before[closest_left.end():].strip(" ,")
                             and not local_after[:right_degree.start()].strip(" ,")
                             and not INSTITUTION.search(local_after[right_degree.end():])))):
                degree = right_degree
            year_text = local_after
            if degree is closest_left and right_degree and right_degree.start() < 15:
                year_text = local_after[:right_degree.start()]
            year_match = YEAR.search(year_text)
            if not year_match and closest_left:
                year_match = YEAR.search(local_before[closest_left.end():])
            if degree:
                label = list(DEGREES)[int(degree.lastgroup[1:])]
                if law_school and label in {"Bachelor’s", "Master’s", "Doctorate"}:
                    ambiguous = True
                    continue
                if not year_match and len(schools) == 1 and len(list(YEAR.finditer(line))) == 1:
                    if not graduation_only or re.search(r"\bgraduat\w*\s+in\s+\d{4}", line, re.I):
                        year_match = YEAR.search(line)
                if len(schools) > 1:
                    year_match = None
                year = int(year_match.group()) if year_match else None
                if year and year > datetime.now(timezone.utc).year:
                    ambiguous = True
                    continue
                old = matches.get(label)
                if old and old["year"] and year and old["year"] != year:
                    ambiguous = True
                if not old or (old["year"] is None and year is not None):
                    matches[label] = {"degree": label, "year": year, "evidence": line[:380]}
                if degree is right_degree and not graduation_only and len(schools) == 1:
                    for label, year in trailing_degrees(line[school.end():], right_degree.end()):
                        if law_school and label in {"Bachelor’s", "Master’s", "Doctorate"}:
                            break
                        old = matches.get(label)
                        if old and old["year"] and year and old["year"] != year:
                            ambiguous = True
                        if not old or (old["year"] is None and year is not None):
                            matches[label] = {"degree": label, "year": year, "evidence": line[:380]}
            elif graduation_only and law_school and re.search(r"\bgraduated\b", before[-65:], re.I):
                # A law-school graduation could be a JD, LLM, or another degree.
                ambiguous = True
            elif infer and not graduation_only and len(line) <= 200 and not DEGREE_PATTERN.search(line):
                # Some firms list schools without degrees, e.g. "William & Mary Law School (2008)".
                if (law_school or re.search(r"marshall", school.group(), re.I)) and other_jd:
                    ambiguous = True
                    continue
                if law_school or re.search(r"marshall", school.group(), re.I):
                    label = "J.D."
                elif other_law_school and not re.search(r"mason|business", school.group(), re.I):
                    label = "Bachelor’s"
                else:
                    ambiguous = True
                    continue
                years = YEAR.findall(line)
                year = int(years[0]) if len(years) == 1 and len(schools) == 1 else None
                if year and year > datetime.now(timezone.utc).year:
                    ambiguous = True
                    continue
                matches.setdefault(label, {"degree": label, "year": year, "evidence": line[:380]})
            elif not graduation_only:
                ambiguous = True
    return list(matches.values()), ambiguous


def get_title(title):
    normalized = folded(title)
    if len(title) <= 85 and not CONTACT_DETAIL.search(title) and re.search(r"\bmember of the firm\b", normalized):
        return "Partner"
    if normalized in {"shareholder", "principal", "member"} or (
        len(title) <= 100 and re.match(r"(?:member|shareholder|principal)\b(?! of\b)", normalized)
        and not CONTACT_DETAIL.search(title)
    ):
        return "Partner"
    if len(title) <= 100 and not CONTACT_DETAIL.search(title):
        # BigLaw "law clerks" are graduates working as associates pending bar admission.
        if re.search(r"\blaw clerk\b", normalized):
            return "Associate"
        # A practice group's chair or co-chair is a partner-level lawyer.
        if re.match(r"(?:co ?-?)?chair\b", normalized):
            return "Partner"
    if not re.search(r"\b" + TITLE_WORDS + r"s?\b", normalized, re.I):
        return None
    if len(title) > 100 or CONTACT_DETAIL.search(title) or TITLE_STOP.search(normalized) or normalized.startswith((
        "related ", "select ", "view ", "see ", "find ", "search ", "read ", "our "
    )) or normalized in {
        "attorneys", "lawyers", "our lawyers", "professionals", "people", "search professionals"
    }:
        return None
    if re.search(r"\b(?:retired|alumni|former)\b", normalized):
        return None
    if re.search(r"\b(?:partner)\b", normalized) and not re.search(
        r"\b(?:business partner|partner relations|partner recruiting|partner integration|partner compensation|assistant to)\b", normalized
    ):
        return "Partner"
    if re.search(r"\b(?:counsel|counsellor)\b", normalized):
        return "Counsel"
    if re.search(r"\b(?:associate|attorney|lawyer|solicitor)\b", normalized) and not re.search(
        r"\b(?:associate director|associate manager|associate vice president|summer associate|recruiting|assistant|coordinator)\b", normalized
    ):
        return "Associate"
    return "Support"


def map_practices(labels):
    tags = set()
    for label in labels:
        token = folded(label)
        for tag, aliases in PRACTICES.items():
            if token == folded(tag) or token in aliases:
                tags.add(tag)
        if any(word in token for word in (" and ", " related ", " litigation", " transactions")):
            for tag, aliases in PRACTICES.items():
                for alias in aliases:
                    if (len(alias.split()) >= 2 or alias in {"patent", "trademark", "copyright"}) and re.search(r"(?<!\w)" + re.escape(alias) + r"(?!\w)", token):
                        tags.add(tag)
    return sorted(tags)


def city_label(label, allow_unknown=True):
    label = re.sub(r"\s+[-—–]\s+(?:gso|office)\b.*$", "", label, flags=re.I)
    label = re.sub(r"\bOffice\s*$", "", label, flags=re.I).strip(" ,")
    label = re.sub(r",\s*(?:[A-Z]{2}|[A-Z][a-z]+(?:\s+[A-Z][a-z]+){0,2})\s*$", "", label) \
        if folded(label) not in CITY_ALIASES else label
    key = folded(label)
    if key in CITY_ALIASES:
        return CITY_ALIASES[key]
    if allow_unknown and 2 <= len(label) <= 45 and re.fullmatch(r"[\w.'’ -]+", label) and not re.search(
        r"\d|\b(?:office|locations|contact|view|all|here|directions|download|email|phone)\b", label, re.I
    ):
        return label
    return None


def advanced_labels(root, url, firm, heading, person):
    practice_labels = list(following_sections(root, PRACTICE_HEAD))
    office_labels = []
    subjects = person.get("knowsAbout", [])
    if isinstance(subjects, str):
        subjects = [subjects]
    if isinstance(subjects, list):
        practice_labels.extend(subject for subject in subjects if isinstance(subject, str) and len(subject) <= 110)
    places = person.get("workLocation", [])
    if isinstance(places, dict):
        places = [places]
    if isinstance(places, list):
        for place in places:
            if not isinstance(place, dict):
                continue
            address = place.get("address", {})
            city = address.get("addressLocality") if isinstance(address, dict) else None
            label = city or place.get("name")
            if isinstance(label, str):
                office_labels.append(label)
    for selector in ["#bioOffice a", "#bioOffices a", "[itemprop=workLocation]", *firm.get("office", [])]:
        office_labels.extend(text(node) for node in root.select(selector))
    for selector in firm.get("office_links", []):
        for anchor in root.select(selector):
            path = url_path(urljoin(url, anchor["href"]))
            office = path.rsplit("/", 1)[-1].removesuffix(".html").replace("-", " ")
            if city := city_label(office, allow_unknown=False):
                office_labels.append(city)
    top = heading.parent
    for _ in range(4):
        if top.parent and top.parent.name not in {"body", "main", "article", "html"} and len(text(top.parent)) < 1800:
            top = top.parent
    has_explicit_office = bool(office_labels)
    for anchor in root.select("a[href]"):
        path = anchor.get("href", "")
        label = text(anchor)
        if not label or len(label) > 80 or site_host(urljoin(url, path)) != site_host(url):
            continue
        if PRACTICE_PATH.search(path):
            practice_labels.append(label)
        if not has_explicit_office and OFFICE_PATH.search(path) and top in anchor.parents:
            office_labels.append(label)
    # Only trust a plain-text office if it is in the bio header or the exact city
    # was linked within the bio region.
    if not office_labels:
        office_labels.extend(piece for piece in top.stripped_strings if folded(piece) in CITY_ALIASES)
    offices = sorted({city for label in office_labels if (city := city_label(label))})
    return sorted(set(practice_labels))[:35], offices


def extract(html, url, firm):
    soup = BeautifulSoup(html, "html.parser")
    body = soup.body or soup
    primary = soup.find("main") or soup.find(attrs={"role": "main"})
    heading = next((node for selector in firm.get("heading", []) if (node := body.select_one(selector))), None)
    if heading is None:
        for region in (primary, body):
            if region is not None:
                heading = next((node for node in region.find_all("h1") if text(node)), None)
            if heading is not None:
                break
    if heading is None and soup.title:
        # Templates without an h1 still name the person in the page title,
        # e.g. "Avery Harper | Firm"; use the body element holding that name.
        label = re.split(r"\s+[|–—-]\s+", text(soup.title))[0]
        if NAME.fullmatch(label):
            heading = next((node for node in body.find_all(["div", "span", "p", "h2", "strong", "li"])
                            if text(node) == label and node.find_parent(["nav", "footer", "header"]) is None
                            and not node.find(["div", "p"])), None)
    if heading is None:
        return None, "no_profile"
    region = primary if primary and primary in heading.parents and firm.get("region") != "body" else body
    heading_title = heading.select_one(".person-position-title,.job-title")
    heading_name = heading.select_one(".page-title,.people-name_title .name") if heading_title else None
    name = re.sub(r"\s+,", ",", text(heading_name or heading))
    # Footnote markers after a name ("Jeffrey A. D. Cohen ‡") point to a disclaimer.
    name = re.sub(r"[\s ]*[‡†*§¶]+$", "", name)
    # Audio-button labels inside the heading ("Play Audio Recording of Name Pronunciation").
    name = re.sub(r"\s*Play Audio Recording of Name Pronunciation\s*", " ", name).strip()
    title_candidates = [text(heading_title)] if heading_title else []
    title_candidates += [text(node) for selector in firm.get("title", []) for node in region.select(selector)]
    for child in heading.find_all(["span", "small"], recursive=False):
        label = text(child)
        if get_title(label):
            title_candidates.insert(0, label)
            name = name.removesuffix(label).rstrip(" ,")
    if not NAME.fullmatch(name) or folded(name) in {"our people", "our professionals", "page not found", "access denied", "find a lawyer"}:
        return None, "no_profile"
    person = structured_person(soup, name)
    if isinstance(person.get("jobTitle"), str):
        title_candidates.insert(0, person["jobTitle"])
    # Collapsed accordions are often marked inert but hold the bio's content.
    for node in reversed(region.select("nav,footer,script,style,template,form")):
        if node not in heading.parents and node is not heading:
            node.decompose()
    if region is not body and not SCHOOL.search(text(region)):
        # Some templates place education after <main>; search the rest of the page.
        for node in reversed(body.select("nav,footer,script,style,template,form,header")):
            if node not in heading.parents and node is not heading:
                node.decompose()
        if SCHOOL.search(text(body)):
            region = body

    header = heading.parent
    title_candidates += [
        text(node) for node in header.select(
            "[itemprop='jobTitle'],#bioTitle,[class*='designation'],[class*='person-title'],"
            "[class*='position'],[class*='role'],[class*='job-title'],[class*='jobTitle']"
        )
    ]
    header_nodes = heading.find_all_next(["h2", "h3", "h4", "h5", "h6", "p", "span", "div"], limit=22)
    title_candidates += [text(node) for node in header_nodes]
    title = ""
    for index, candidate in enumerate(title_candidates):
        if index < 12 and re.match(
            r"^(?:(?:retired|former)\s+(?:partner|counsel|attorney)|partner\s+emeritus)(?:\s*[,\u2013\u2014(-]|$)",
            candidate.strip(), re.I,
        ):
            return None, "inactive_title"
        if get_title(candidate):
            title = candidate.strip(" \u200b\ufeff")
            break

    if not title:
        # Some templates show no title; the bio's opening usually states the role.
        for node in region.select("p")[:8]:
            role = PROSE_TITLE.search(text(node))
            if role and folded(name.split()[0]) in folded(text(node)[:role.start() + 1]):
                title = role.group(1).title()
                break

    # Some templates pass education to a script component as JSON in an attribute,
    # e.g. <credentials :education='[{"title": "School", "description": "J.D., 2005"}]'>.
    attribute_education = []
    for node in soup.find_all(lambda tag: any("education" in name.lower() for name in tag.attrs)):
        for attribute, value in node.attrs.items():
            if "education" not in attribute.lower() or not isinstance(value, str) or value.strip()[:1] not in "[{":
                continue
            try:
                entries = json.loads(value)
            except ValueError:
                continue
            for entry in entries if isinstance(entries, list) else [entries]:
                if isinstance(entry, dict):
                    pieces = [BeautifulSoup(str(entry[key]), "html.parser").get_text(" ", strip=True)
                              for key in ("title", "name", "school", "degree", "description", "year")
                              if isinstance(entry.get(key), (str, int)) and str(entry[key]).strip()]
                    if pieces:
                        attribute_education.append(" ".join(unescape(", ".join(pieces)).split()))

    alumni = person.get("alumniOf", [])
    for school in alumni if isinstance(alumni, list) else [alumni]:
        label = school.get("name") if isinstance(school, dict) else school
        if isinstance(label, str) and len(label) <= 300:
            attribute_education.append(" ".join(unescape(label).split()))

    if not SCHOOL.search(text(region)) and not any(SCHOOL.search(line) for line in attribute_education):
        return None, "no_school"
    education = list(following_sections(region, EDUCATION)) + attribute_education
    for selector in firm.get("education", []):
        education.extend(text(node) for node in region.select(selector))
    for node in region.select("[class*='education'] li,[id*='education'] li,[class*='education'] p,[id*='education'] p"):
        education.append(text(node))
    degrees, ambiguous_education = school_degrees(education)
    prose = []
    for node in region.select("p"):
        paragraph = text(node)
        if not SCHOOL.search(paragraph):
            continue
        prose.extend(re.split(r"(?<=[.!?])\s+(?=[A-Z][a-z]{2,}\s)", paragraph))
    prose_degrees, ambiguous_prose = school_degrees(prose, graduation_only=True)
    known = {item["degree"] for item in degrees}
    degrees.extend(item for item in prose_degrees if item["degree"] not in known)
    if not degrees and not ambiguous_education:
        # Templates whose education heading is not recognized: accept short
        # entry-like lines anywhere in the bio that pair W&M with an explicit degree.
        entries = [line for line in block_lines(region, nested=True) if len(line) <= 250 and SCHOOL.search(line)]
        degrees, _ = school_degrees(entries, infer=False)
    # Drop a generic level when the bio also names the specific degree at that level.
    levels = {
        "Bachelor’s": lambda label: label.startswith("B.") or label == "LL.B.",
        "Master’s": lambda label: label.startswith("M.") or label == "LL.M.",
        "Doctorate": lambda label: label in {"Ph.D.", "Ed.D.", "S.J.D."},
    }
    degrees = [
        item for item in degrees if item["degree"] not in levels
        or not any(levels[item["degree"]](other["degree"]) for other in degrees)
    ]
    if not degrees:
        return None, "unclear_degree" if ambiguous_education or ambiguous_prose else "other_affiliation"
    if ambiguous_education:
        return None, "unclear_degree"
    if not title:
        return None, "unclear_title"

    labels, offices = advanced_labels(region, url, firm, heading, person)
    if not offices:
        for node in header_nodes:
            candidate = text(node) if node.parent else ""
            if city := city_label(candidate, allow_unknown=False):
                offices.append(city)
    if not offices and firm.get("single_office", {}).get("source"):
        offices = [firm["single_office"]["name"]]
    return {
        "name": name, "title": title, "seniority": get_title(title),
        "degrees": degrees, "offices": sorted(set(offices)),
        "practices": map_practices(labels), "practice_labels": labels,
    }, "verified"
