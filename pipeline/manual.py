"""Turn alumni verified by hand on bot-protected firm sites into approve decisions.

Some firms block automated requests. For those, a person checks the firm's own
people search (usually its school filter) or the public bio, and records each
alum in config/manual-alumni.json. This module converts those records into
approve decisions in data/decisions.json so they publish through the usual
editorial path, with evidence that names where the fact came from.

    python -m pipeline.manual
"""
import re

from .common import CONFIG, DATA, read_json, write_json, load_firms, site_host, url_path
from .extract import city_label, get_title, school_degrees

SOURCE = CONFIG / "manual-alumni.json"


def degree_for(entry):
    if entry.get("evidence"):
        # Several W&M degrees can be recorded in one evidence string, separated by "; ".
        degrees, _ = school_degrees(entry["evidence"].split("; "), infer=False)
        if degrees:
            return degrees
        return [{"degree": entry.get("degree", "Degree"), "year": entry.get("year"),
                 "evidence": entry["evidence"]}]
    school = entry["school"]
    if entry.get("degree"):
        label = entry["degree"]
    elif re.search(r"law|marshall", school, re.I):
        label = "Law degree"
    else:
        label = "Degree"
    return [{"degree": label, "year": entry.get("year"),
             "evidence": f"Listed under {school} in the firm's people-search school filter"}]


def decision_for(entry, firms):
    firm = firms[entry["firm"]]
    if site_host(entry["bio"]) not in {site_host(firm["url"]), *firm.get("hosts", [])}:
        raise SystemExit(f"Bio host does not match {entry['firm']}: {entry['bio']}")
    # An entry may set seniority when the firm's title is idiosyncratic
    # (e.g. Sterne Kessler calls its partners "Directors").
    seniority = entry.get("seniority") or get_title(entry["title"]) or "Support"
    offices = sorted({city for label in entry.get("offices", []) if (city := city_label(label))})
    slug = re.sub(r"[^a-z0-9]+", "-", url_path(entry["bio"]).casefold()).strip("-")
    how = "the public bio" if entry.get("evidence") else "the firm's school filter"
    return {
        "id": f"manual-{entry['firm']}-{slug}",
        "action": "approve",
        "bio": entry["bio"],
        "reason": entry.get("note") or f"Verified by hand from {how}; the firm's site blocks automated requests.",
        "fields": {
            "name": entry["name"], "firm": entry["firm"], "title": entry["title"],
            "seniority": seniority, "offices": offices, "practices": [],
            "degrees": degree_for(entry),
        },
    }


def main():
    firms = load_firms()
    decisions = read_json(DATA / "decisions.json", [])
    known = {decision["id"] for decision in decisions}
    added = [decision_for(entry, firms) for entry in read_json(SOURCE, [])]
    new = [decision for decision in added if decision["id"] not in known]
    write_json(DATA / "decisions.json", decisions + new)
    print(f"Added {len(new)} approve decisions ({len(added) - len(new)} already present).")


if __name__ == "__main__":
    main()
