"""Turn graduation years looked up on LinkedIn into correct decisions.

Firm bios often omit the year of a W&M degree. Years found by hand on a person's
LinkedIn education section are logged in data/linkedin-years.jsonl, one lookup per
line (including lookups that found nothing, so they are not repeated):

    {"bio": ..., "name": ..., "checked": "2026-12-01", "linkedin": url or null,
     "found": {"JD": 2015}, "evidence": "William & Mary Law School, J.D., 2012 – 2015"}

`found` keys are the degree labels shown on the site (JD, BA, BBA, ...). This module
fills only years that are missing and leaves every other field to the bio.

    python -m pipeline.linkedin_years
"""
import hashlib
from datetime import date

from .catalog import display_degree
from .common import DATA, read_json, write_json

LOG = DATA / "linkedin-years.jsonl"


def read_log(path=LOG):
    import json
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def fill_years(degrees, found, evidence, source="LinkedIn"):
    """Return the degrees with missing years filled from `found`, or None if nothing changes."""
    filled = [dict(degree) for degree in degrees]
    changed = False
    for label, year in found.items():
        if not 1940 <= int(year) <= date.today().year:
            raise ValueError(f"Implausible year {year} for {label}")
        open_ = [d for d in filled if d.get("year") is None]
        match = [d for d in open_ if display_degree(d["degree"]) == label]
        if not match and len(open_) == 1:
            match = open_
        if len(match) != 1:
            continue
        match[0]["year"] = int(year)
        match[0]["evidence"] = f"{match[0].get('evidence', '')}; year per {source}: {evidence}".lstrip("; ")
        changed = True
    years = {display_degree(d["degree"]): d["year"] for d in filled if d.get("year")}
    for undergrad in ("BA", "BS", "BBA"):
        if undergrad in years and "JD" in years and years[undergrad] > years["JD"]:
            raise ValueError(f"{undergrad} year {years[undergrad]} is after JD year {years['JD']}")
    return filled if changed else None


def decisions_from_log(entries, people, existing_ids):
    by_bio = {person["bio"]: person for person in people.values()}
    out = []
    for entry in entries:
        person = by_bio.get(entry["bio"])
        if not entry.get("found") or not person:
            continue
        decision_id = "linkedin-year-" + hashlib.sha1(entry["bio"].encode()).hexdigest()[:12]
        if decision_id in existing_ids:
            continue
        degrees = fill_years(person["degrees"], entry["found"], entry["evidence"])
        if degrees:
            out.append({
                "id": decision_id,
                "action": "correct",
                "bio": entry["bio"],
                "reason": f"Graduation year from the person's LinkedIn education section "
                          f"(checked {entry.get('checked', '')}); the firm bio gives no year.",
                "fields": {"degrees": degrees},
            })
    return out


def main():
    catalog = read_json(DATA / "catalog.json")
    decisions = read_json(DATA / "decisions.json", [])
    new = decisions_from_log(read_log(), catalog["people"], {d["id"] for d in decisions})
    write_json(DATA / "decisions.json", decisions + new)
    print(f"Added {len(new)} year decisions from {LOG.name}.")


if __name__ == "__main__":
    main()
