"""Display clean-up applied when the directory is published.

Firm sites format names, titles, and office labels inconsistently. These rules
give the site one style without touching the stored crawl data, so change
detection still compares what the firms actually publish.
"""
import json
import re
from html import unescape

from .common import CONFIG, read_json

LOCATIONS = read_json(CONFIG / "locations.json", {})
SUFFIXES = r"Jr\.|Sr\.|II|III|IV|V"
CREDENTIALS = r"P\.\s?C\.|Ph\.\s?D\.?|PhD|CPA|CCGP|LL\.\s?M\.|Esq\.?"
ROLES = (
    "Senior Managing Associate", "Senior Associate", "Managing Associate", "Associate",
    "Senior Counsel", "Special Counsel", "Of Counsel", "Counsel",
    "Partner", "Shareholder", "Member", "Principal",
)
# Words that continue a role ("Associate Attorney") rather than name a practice.
ROLE_CONTINUATIONS = r"Attorney|Director|General|Counsel|Partner|Principal|of|in|and|at"


def tidy_name(name):
    name = re.sub(r"\s*Play Audio Recording of Name Pronunciation\s*", " ", name)
    name = re.sub(r"^(?:Dr|Ambassador|Hon|The Honorable)\.?\s+", "", name.strip())
    previous = None
    while previous != name:
        previous = name
        name = re.sub(rf",?\s+(?:{CREDENTIALS})$", "", name)
    name = re.sub(rf",\s*({SUFFIXES})$", r" \1", name)
    name = re.sub(r"''(.+?)''|\"(.+?)\"", lambda m: "“" + (m.group(1) or m.group(2)) + "”", name)
    return " ".join(name.split())


def place_pattern(places):
    names = sorted({place for place in places if place}, key=len, reverse=True)
    names += ["Washington, D.C.", "Washington D.C."]
    return "|".join(re.escape(place) for place in names)


def tidy_title(title, firm_name="", places=()):
    title = unescape(title).strip()
    listed = re.fullmatch(r"\[\{\"name\":\s*\"(.+?)\"\}\]", title)
    if listed:
        title = listed.group(1)
    # Contact details and firm names that some templates run into the title.
    title = re.sub(r"\s+(?:T\s*\+|Email\b|V-?card\b).*$", "", title, flags=re.I)
    title = re.sub(r"\s+(?:of\s+)?(?:Fehérváry\b|Baker (?:& )?McKenzie\b).*$", "", title)
    if firm_name:
        firm = r"[\s&,.]+".join(re.escape(word) for word in firm_name.replace("&", " ").split())
        title = re.sub(rf"\s+(?:of\s+)?{firm}(?:\s+(?:LLP|LLC|PC|P\.C\.))?$", "", title)
    place = place_pattern(places)
    # "Partner | Boston" and "Associate Chicago": the office is shown separately.
    parts = [part.strip() for part in title.split("|")]
    parts = [part for part in parts if not re.fullmatch(rf"(?:{place})(?:\s*\([^)]*\))?", part)]
    title = ", ".join(parts)
    title = re.sub(rf"(?<![–-])\s+(?:{place})(?:\s*\([^)]*\))?$", "", title)
    title = re.sub(r"\s*\*+$", "", title)
    title = re.sub(r"(Group|Practice)(Chair)\b", r"\1; \2", title)
    title = re.sub(r"\s+,", ",", title)
    title = re.sub(r",(?=\S)", ", ", title)
    title = re.sub(r"\bAttorney At Law\b", "Attorney at Law", title)
    for role in ROLES:
        match = re.match(rf"({re.escape(role)})\s+(?!(?:{ROLE_CONTINUATIONS})\b)([A-Z].*)$", title)
        if match:
            title = f"{match.group(1)}, {match.group(2)}"
            break
    return title.strip(" ,;-–")


def tidy_offices(offices):
    aliases = LOCATIONS.get("aliases", {})
    drop = set(LOCATIONS.get("drop", []))
    tidy = []
    for office in offices:
        office = aliases.get(office, office)
        if office not in drop and office not in tidy:
            tidy.append(office)
    return tidy


def metro_map():
    """Office label -> the metro area shown in the location filter."""
    return {office: metro for metro, offices in LOCATIONS.get("metros", {}).items() for office in offices}


if __name__ == "__main__":
    print(json.dumps(metro_map(), indent=1))
