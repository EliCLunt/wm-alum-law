"""Find missing graduation years in public search results.

The firm bio is always the first source. When it lists a W&M degree without a
year, this module asks an official search API for the person and the firm,
reads the result snippets, and records only matches that explicitly tie a
degree and year to William & Mary. The resulting decisions still go through
the normal catalog validation and change ledger.

Configure one provider from pipeline.search (Brave, SerpAPI, or Google CSE):

    python -m pipeline.search_years --limit 100 --apply
"""

import argparse
import hashlib
import html
import json
import re
import sys
from datetime import date

from .catalog import display_degree
from .common import DATA, load_firms, read_json, site_host, write_json
from .linkedin_years import fill_years
from .search import providers, web_results

LOG = DATA / "search-years.jsonl"
SCHOOL = re.compile(r"(?:College of\s+)?William\s*(?:&|and)\s*Mary|Marshall-Wythe", re.I)
DEGREE = re.compile(
    r"\b("
    r"Bachelor(?:['’]s)? of (?:Arts|Science|Business Administration)|"
    r"Master of (?:Laws|Business Administration|Arts|Public Policy|Science|Education)|"
    r"Juris Doctor|Doctor of (?:Philosophy|Law)|"
    r"A\.?\s?B\.?|B\.?\s?A\.?|B\.?\s?S\.?|B\.?\s?B\.?\s?A\.?|J\.?\s?D\.?|LL\.?\s?M\.?|"
    r"M\.?\s?B\.?\s?A\.?|M\.?\s?A\.?|M\.?\s?P\.?\s?P\.?|M\.?\s?S\.?|M\.?\s?Ed\.?|Ph\.?\s?D\.?"
    r")\b",
    re.I,
)
YEAR_RANGE = re.compile(r"\b(19\d{2}|20\d{2})\b(?:\s*[-–—]\s*(19\d{2}|20\d{2})\b)?")
LABELS = {
    "AB": "BA", "BA": "BA", "BS": "BS", "BBA": "BBA", "JD": "JD", "LLM": "LLM", "MBA": "MBA",
    "MA": "MA", "MPP": "MPP", "MS": "MS", "MED": "MEd", "PHD": "PhD",
    "BACHELOROFARTS": "BA", "BACHELOROFSCIENCE": "BS",
    "BACHELOROFBUSINESSADMINISTRATION": "BBA", "MASTEROFLAWS": "LLM",
    "MASTEROFBUSINESSADMINISTRATION": "MBA", "MASTEROFARTS": "MA",
    "MASTEROFPUBLICPOLICY": "MPP", "MASTEROFSCIENCE": "MS", "MASTEROFEDUCATION": "MEd",
    "DOCTOROFPHILOSOPHY": "PhD", "JURISDOCTOR": "JD", "DOCTOROFLAW": "JD",
}
TRUSTED = (
    "best-us-lawyers.com", "lawyers.com", "martindale.com", "avvo.com", "justia.com",
    "findlaw.com", "linkedin.com",
)


def normalize_degree(text):
    key = re.sub(r"[^A-Za-z]", "", text).upper().replace("BACHELORSOF", "BACHELOROF")
    return LABELS.get(key)


def parse_evidence(text):
    """Return {degree: year} for the W&M degree closest to a W&M school name."""
    text = html.unescape(text or "")
    found = {}
    for school in SCHOOL.finditer(text):
        left = max(0, school.start() - 140)
        right = min(len(text), school.end() + 140)
        window = text[left:right]
        center = (school.start() + school.end()) / 2 - left
        degrees = []
        for match in DEGREE.finditer(window):
            label = normalize_degree(match.group(1))
            if label:
                degrees.append((abs((match.start() + match.end()) / 2 - center), match, label))
        if not degrees:
            continue
        distance, degree, label = min(degrees, key=lambda item: item[0])
        if distance > 105:
            continue
        years = []
        for match in YEAR_RANGE.finditer(window):
            year = int(match.group(2) or match.group(1))
            if 1940 <= year <= date.today().year:
                midpoint = (match.start() + match.end()) / 2
                years.append((midpoint, year))
        if not years:
            continue
        # The year after the school belongs to the degree nearest the school;
        # a year before it often belongs to the previous school's degree.
        after = [item for item in years if item[0] > center]
        candidates = after or years
        degree_center = (degree.start() + degree.end()) / 2
        chosen = min(candidates, key=lambda item: abs(item[0] - degree_center))
        year = chosen[1]
        if abs(chosen[0] - center) > 90:
            continue
        # Do not attach a year that belongs to another school listed next to W&M.
        year_match = min(
            (match for match in YEAR_RANGE.finditer(window)
             if int(match.group(2) or match.group(1)) == year),
            key=lambda match: abs((match.start() + match.end()) / 2 - center),
        )
        start, end = sorted((center, (year_match.start() + year_match.end()) / 2))
        segment = window[int(start):int(end)]
        if re.search(r"\b(?:University|College)\b", segment, re.I) and "William" not in segment:
            continue
        found.setdefault(label, year)
    return found


def read_log(path=LOG):
    if not path.exists():
        return []
    entries = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            try:
                entries.append(json.loads(line))
            except ValueError:
                continue
    return entries


def search_person(person, firm_name, limit=6):
    queries = [
        f'"{person["name"]}" "{firm_name}" "William & Mary"',
        f'"{person["name"]}" "{firm_name}" "Marshall-Wythe"',
    ]
    results = []
    for query in queries:
        for result in web_results(query, limit):
            result["query"] = query
            results.append(result)
        if results:
            break
    return results


def choose(result, person, firm_host=""):
    """Return (degree map, evidence) or (None, reason)."""
    text = " ".join([result.get("title", ""), result.get("snippet", "")])
    tokens = [token.strip(".,") for token in person["name"].split() if len(token.strip(".,")) > 1]
    if not tokens or tokens[0].casefold() not in text.casefold() or tokens[-1].casefold() not in text.casefold():
        return None, "full name not in snippet"
    found = parse_evidence(text)
    if not found:
        return None, "no degree/year next to W&M"
    url = result.get("url", "")
    host = site_host(url).removeprefix("www.")
    if not (host == firm_host or any(host.endswith(item) for item in TRUSTED)):
        # A firm-hosted result is best; otherwise accept only known directories.
        return None, "untrusted result host"
    return found, result.get("snippet", "")[:400]


def decisions_from_log(entries, people, existing_ids):
    out = []
    for entry in entries:
        if not entry.get("found") or entry.get("ambiguous"):
            continue
        person = people.get(entry.get("id"))
        if not person:
            continue
        decision_id = "search-year-" + hashlib.sha1(entry["bio"].encode()).hexdigest()[:12]
        if decision_id in existing_ids:
            continue
        try:
            degrees = fill_years(person["degrees"], entry["found"], entry["evidence"], source="public search result")
        except ValueError:
            continue
        if not degrees:
            continue
        out.append({
            "id": decision_id,
            "action": "correct",
            "bio": entry["bio"],
            "reason": f"Graduation year found in a public search result ({entry.get('provider', 'search')}, "
                      f"checked {entry.get('checked', '')}); the firm bio gives no year.",
            "fields": {"degrees": degrees},
        })
    return out


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--limit", type=int, default=100)
    parser.add_argument("--firm", action="append", default=[])
    parser.add_argument("--refresh-days", type=int, default=180)
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--apply", action="store_true", help="Append year decisions to data/decisions.json.")
    args = parser.parse_args()

    if not providers():
        print("No search provider configured. Set BRAVE_SEARCH_API_KEY, SERPAPI_API_KEY, "
              "or GOOGLE_CSE_API_KEY and GOOGLE_CSE_ID.")
        return 0

    catalog = read_json(DATA / "catalog.json", {"people": {}})
    firms = load_firms()
    old = read_log()
    checked = {entry["bio"]: entry for entry in old if entry.get("bio")}
    today = date.today()
    due = []
    for person_id, person in catalog["people"].items():
        if args.firm and person["firm"] not in args.firm:
            continue
        if not any(degree.get("year") is None for degree in person["degrees"]):
            continue
        prior = checked.get(person["bio"])
        if prior and not args.force:
            try:
                age = (today - date.fromisoformat(prior.get("checked", "1970-01-01"))).days
            except ValueError:
                age = 10_000
            if age < args.refresh_days:
                continue
        due.append((person_id, person))
    due.sort(key=lambda item: (item[1]["firm"], item[1]["name"]))
    due = due[:args.limit]
    print(f"Looking up {len(due)} people with missing years.")

    new_entries = []
    by_bio = {entry["bio"]: entry for entry in old}
    def write_log():
        LOG.write_text("\n".join(json.dumps(entry, ensure_ascii=False) for entry in by_bio.values()) + "\n", encoding="utf-8")
    for person_id, person in due:
        firm = firms[person["firm"]]
        results = search_person(person, firm["name"])
        candidates = []
        reasons = []
        for result in results:
            found, reason = choose(result, person, site_host(firm["url"]).removeprefix("www."))
            if found:
                candidates.append((result, found))
            else:
                reasons.append(reason)
        ambiguous = False
        found = {}
        evidence = ""
        result_url = ""
        if candidates:
            # Only trust a year that is consistent across the useful results.
            first = candidates[0][1]
            if all(item == first for _, item in candidates[:4]):
                found = first
                result_url = candidates[0][0].get("url", "")
                evidence = candidates[0][0].get("snippet", "")[:400]
            else:
                ambiguous = True
                evidence = "Conflicting years in search results."
        entry = {
            "id": person_id,
            "bio": person["bio"],
            "name": person["name"],
            "firm": person["firm"],
            "checked": today.isoformat(),
            "provider": providers()[0],
            "found": found,
            "ambiguous": ambiguous,
            "evidence": evidence,
            "result": result_url,
            "queries": sorted({result.get("query", "") for result in results}),
            "reason": "; ".join(sorted(set(reasons)))[:300],
        }
        new_entries.append(entry)
        by_bio[person["bio"]] = entry
        print(f"{person['name']}: {found or ('ambiguous' if ambiguous else 'nothing found')}")
        if len(new_entries) % 20 == 0:
            write_log()
    write_log()

    if args.apply:
        decisions = read_json(DATA / "decisions.json", [])
        people = catalog["people"]
        added = decisions_from_log(new_entries, people, {d["id"] for d in decisions})
        if added:
            write_json(DATA / "decisions.json", decisions + added)
        print(f"Added {len(added)} year decisions.")
    else:
        print("Dry run. Re-run with --apply to turn the log into decisions.")


if __name__ == "__main__":
    sys.exit(main())
