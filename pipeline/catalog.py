from collections import Counter, defaultdict
from datetime import date as calendar_date
from hashlib import sha256

from .common import DATA, PUBLIC, SENIORITIES, folded, read_json, site_host, write_json
from .discover import profile_key
from .extract import CITY_NAMES
from .tidy import metro_map, tidy_name, tidy_offices, tidy_title
from .extract import CONTACT_DETAIL, PRACTICES

ACTIVE_FIELDS = ("name", "firm", "bio", "title", "seniority", "offices", "practices", "degrees")
STALE_STATUS = {"gone", "redirected", "inactive_title", "no_profile", "no_school", "other_affiliation",
                "unclear_title", "unclear_degree"}


def active_data():
    return read_json(DATA / "catalog.json", {
        "people": {}, "retired": [], "missing": {}, "coverage": {}, "applied": [],
    })


def name_key(name):
    terms = folded(name).split()
    if len(terms) > 2 and terms[-1] in {"jr", "sr", "ii", "iii", "iv", "v"}:
        terms.pop()
    first = next((term for term in terms[:-1] if len(term) > 1), terms[0])
    return first + " " + terms[-1]


def records_match(old, new):
    old_degrees = {item["degree"]: item["year"] for item in old["degrees"] if item["year"]}
    new_degrees = {item["degree"]: item["year"] for item in new["degrees"] if item["year"]}
    overlap = old_degrees.keys() & new_degrees.keys()
    return bool(overlap) and all(old_degrees[label] == new_degrees[label] for label in overlap)


def review_item(record, reason):
    return {"firm": record["firm"], "bio": record["bio"], "reason": reason}


def make_record(candidate, date, old=None):
    old = old or {}
    record = {field: candidate[field] for field in ACTIVE_FIELDS}
    record["verified"] = max(date, old.get("verified", ""))
    record["added"] = old.get("added", date)
    for field in ("fetched_at", "source_url", "http_status", "final_url", "via", "proxy_asn"):
        if candidate.get(field) not in (None, ""):
            record[field] = candidate[field]
        elif old.get(field) not in (None, ""):
            record[field] = old[field]
    if "overrides" in old and old.get("bio") == candidate["bio"]:
        record["overrides"] = old["overrides"]
        record.update(old["overrides"])
    return record


def new_id(candidate):
    return sha256(profile_key(candidate["bio"]).encode()).hexdigest()[:16]


def reconcile(catalog, observations):
    people = catalog["people"]
    by_bio = {profile_key(person["bio"]): key for key, person in people.items()}
    retired = set(catalog["retired"])
    pending = []
    events = Counter()
    new = {}
    current_once = set()
    observation_day = max((obs["date"] for obs in observations.values()), default="")
    # Handle every current source before pairing records across firms.
    for source, observation in observations.items():
        person_id = by_bio.get(source)
        status = observation["status"]
        date = observation["date"]
        if status == "verified":
            candidate = observation["candidate"]
            canonical = profile_key(candidate["bio"])
            person_id = person_id or by_bio.get(canonical)
            if canonical in retired or source in retired:
                continue
            if not person_id:
                if canonical not in new or date >= new[canonical]["date"]:
                    new[canonical] = observation
                continue
            current_once.add(person_id)
            old = people[person_id]
            if date < old["verified"]:
                continue
            if folded(tidy_name(candidate["name"])) != folded(tidy_name(old["name"])):
                pending.append(review_item(candidate, "name_changed_at_existing_url"))
                continue
            updated = make_record(candidate, date, old)
            # Empty parsed fields and reduced degree evidence warrant a check
            # before replacing existing source-backed values.
            old_degrees = {item["degree"]: item["year"] for item in old["degrees"]}
            new_degrees = {item["degree"]: item["year"] for item in updated["degrees"]}
            local_fields = {
                "offices": bool(old["offices"] and not updated["offices"]),
                "practices": bool(old["practices"] and not updated["practices"]),
                "degrees": any(name not in new_degrees or (year and new_degrees[name] != year)
                               for name, year in old_degrees.items()),
            }
            for field, should_hold in local_fields.items():
                if should_hold:
                    updated[field] = old[field]
                    pending.append(review_item(old, f"{field}_evidence_changed"))
            if canonical != profile_key(old["bio"]):
                retired.add(profile_key(old["bio"]))
                events["bio_url_changes"] += 1
            if old["title"] != updated["title"] or old["seniority"] != updated["seniority"]:
                events["role_changes"] += 1
            if old["offices"] != updated["offices"]:
                events["office_changes"] += 1
            people[person_id] = updated
            catalog["missing"].pop(person_id, None)
        elif person_id and status in STALE_STATUS:
            person = people[person_id]
            if date < person["verified"]:
                continue
            pending.append(review_item(person, f"existing_bio_{status}"))
            if status in {"gone", "inactive_title"}:
                missing = catalog["missing"].get(person_id, {})
                if date > missing.get("last", ""):
                    catalog["missing"][person_id] = {
                        "last": date, "count": missing.get("count", 0) + 1,
                        "confirmed": observation.get("http") == 410 or status == "inactive_title",
                    }

    by_name = defaultdict(list)
    for person_id, person in people.items():
        by_name[name_key(person["name"])].append(person_id)

    incoming = defaultdict(list)
    active_bios = {profile_key(person["bio"]) for person in people.values()}
    for source, observation in new.items():
        if source not in active_bios:
            incoming[name_key(observation["candidate"]["name"])].append(observation)
    for name, candidates in incoming.items():
        if len(candidates) > 1:
            pending.extend(review_item(item["candidate"], "multiple_matching_new_bios") for item in candidates)
            continue
        item = candidates[0]
        person = item["candidate"]
        identity = by_name.get(name, [])
        if identity:
            matches = [
                key for key in identity
                if key not in current_once and records_match(people[key], person)
                and folded(people[key]["name"]) == folded(person["name"])
                and (calendar_date.fromisoformat(observation_day) - calendar_date.fromisoformat(item["date"])).days <= 14
                and ((catalog["missing"].get(key, {}).get("count", 0) >= 2)
                     or catalog["missing"].get(key, {}).get("confirmed"))
            ]
            if len(identity) != 1 or len(matches) != 1:
                issue = review_item(person, "possible_lateral_or_same_name")
                issue["related_bios"] = [people[key]["bio"] for key in identity]
                pending.append(issue)
                continue
            person_id = matches[0]
            previous = people[person_id]
            retired.add(profile_key(previous["bio"]))
            people[person_id] = make_record(person, item["date"], previous)
            catalog["missing"].pop(person_id, None)
            events["lateral_moves" if previous["firm"] != person["firm"] else "bio_url_changes"] += 1
        else:
            people[new_id(person)] = make_record(person, item["date"])
            events["new_listings"] += 1
    catalog["retired"] = sorted(retired)
    return pending, events


def validate_person(person, firms):
    if set(ACTIVE_FIELDS) - person.keys():
        raise ValueError("Profile missing required fields")
    firm = firms.get(person["firm"])
    if not firm or site_host(person["bio"]) not in {site_host(firm["url"]), *firm.get("hosts", [])}:
        raise ValueError(f"Bio host does not match the configured firm for {person['name']}")
    if (not person["name"].strip() or not person["title"].strip() or CONTACT_DETAIL.search(person["title"])
            or person["seniority"] not in SENIORITIES or not person["degrees"]):
        raise ValueError(f"Incomplete profile for {person['name']}")
    for degree in person["degrees"]:
        if not degree["degree"].strip() or not degree["evidence"].strip():
            raise ValueError(f"Degree evidence is required for {person['name']}")
        if degree.get("year") is not None and (type(degree["year"]) is not int or not 1800 <= degree["year"] <= 2100):
            raise ValueError(f"Invalid degree year for {person['name']}")
    if len({degree["degree"] for degree in person["degrees"]}) != len(person["degrees"]):
        raise ValueError(f"Duplicate degree for {person['name']}")
    if any(tag not in PRACTICES for tag in person["practices"]):
        raise ValueError(f"Unrecognized practice for {person['name']}")


def apply_decisions(catalog, decisions, firms, day):
    people = catalog["people"]
    retired = set(catalog["retired"])
    applied = set(catalog["applied"])
    for decision in decisions:
        decision_id = decision["id"]
        if decision_id in applied:
            continue
        action = decision["action"]
        if not decision.get("reason", "").strip():
            raise ValueError(f"Decision {decision_id} requires an explanation")
        source = profile_key(decision["bio"])
        person_id = next((key for key, person in people.items() if profile_key(person["bio"]) == source), None)
        if action == "hide":
            retired.add(source)
            if person_id:
                del people[person_id]
                catalog["missing"].pop(person_id, None)
        elif action in {"approve", "correct"}:
            fields = decision["fields"]
            if action == "correct" and (not person_id or set(fields) - (set(ACTIVE_FIELDS) - {"firm", "bio"})):
                raise ValueError(f"Decision {decision_id} requires an existing profile and editable fields")
            old = people.get(person_id, {})
            if decision.get("replace"):
                replaced_source = profile_key(decision["replace"])
                if replaced_source == source:
                    raise ValueError(f"Decision {decision_id} must use a different replacement bio")
                previous_id = next((key for key, person in people.items()
                                    if profile_key(person["bio"]) == replaced_source), None)
                if not previous_id or person_id:
                    raise ValueError(f"Decision {decision_id} requires an existing profile to replace and a new bio")
                person_id = previous_id
                old = people[person_id]
                retired.add(replaced_source)
                catalog["missing"].pop(person_id, None)
            candidate = {**old, **fields, "bio": decision["bio"]}
            validate_person(candidate, firms)
            record = make_record(candidate, day, old if action == "correct" else {
                "verified": old.get("verified", ""), "added": old.get("added", day),
            })
            if action == "correct":
                record["overrides"] = {**old.get("overrides", {}), **fields}
                record.update(record["overrides"])
            people[person_id or new_id(candidate)] = record
            retired.discard(source)
        elif action == "unlock":
            if not person_id:
                raise ValueError(f"Decision {decision_id} requires an existing profile")
            people[person_id].pop("overrides", None)
        else:
            raise ValueError(f"Unknown decision action {action}")
        applied.add(decision_id)
    catalog["applied"] = sorted(applied)
    catalog["retired"] = sorted(retired)


def record_changes(catalog, before, day):
    fields = ("firm", "bio", "name", "title", "seniority", "offices", "practices", "degrees")
    changes = []
    for person_id, person in catalog["people"].items():
        old = before.get(person_id)
        if not old:
            changed = {"listing": {"after": person["bio"]}}
        else:
            changed = {}
            for field in fields:
                previous, current = old[field], person[field]
                if field == "degrees":
                    previous = [(item["degree"], item["year"]) for item in previous]
                    current = [(item["degree"], item["year"]) for item in current]
                if previous != current:
                    changed[field] = {"before": previous, "after": current}
        person["changed"] = day if changed else (old.get("changed") or old["added"])
        if changed:
            changes.append({"date": day, "id": person_id, "bio": person["bio"], "fields": changed})
    for person_id in before.keys() - catalog["people"].keys():
        bio = before[person_id]["bio"]
        changes.append({"date": day, "id": person_id, "bio": bio, "fields": {"listing": {"before": bio}}})
    history = catalog.get("changes", [])
    catalog["changes"] = (history + changes)[-500:]
    return changes


def display_degree(label):
    """Show degree abbreviations without periods (J.D. -> JD, LL.M. -> LLM, Ph.D. -> PhD)."""
    return label.replace(".", "") if "." in label else label


def publish(catalog, firms, updated):
    people = []
    seen = set()
    places = set(CITY_NAMES) | {office for record in catalog["people"].values() for office in record["offices"]}
    for person_id, record in sorted(catalog["people"].items(), key=lambda item: folded(tidy_name(item[1]["name"]))):
        validate_person(record, firms)
        key = profile_key(record["bio"])
        if key in seen:
            raise ValueError(f"Duplicate published bio: {record['bio']}")
        seen.add(key)
        person = {field: record[field] for field in ACTIVE_FIELDS if field != "degrees"}
        person["name"] = tidy_name(person["name"])
        person["title"] = tidy_title(person["title"], firms[record["firm"]]["name"], places)
        person["offices"] = tidy_offices(person["offices"])
        person["degrees"] = [{"degree": display_degree(item["degree"]), "year": item["year"]}
                             for item in record["degrees"]]
        people.append({**person, "id": person_id, "verified": record["verified"],
                       "changed": record.get("changed", record["added"])})
    counts = Counter(person["firm"] for person in people)
    friendly_firms = [{
        "id": firm["id"], "name": firm["name"], "url": firm["url"],
        "rank": firm["rank"], "profiles": counts[firm["id"]],
        "coverage": catalog["coverage"].get(firm["id"], {}).get("coverage", "Awaiting initial scan"),
    } for firm in sorted(firms.values(), key=lambda item: folded(item["name"])) if not firm.get("merged_into")]
    payload = {
        "version": 1, "updated": updated, "seniorities": SENIORITIES,
        "practices": list(PRACTICES), "metros": metro_map(), "firms": friendly_firms, "people": people,
    }
    write_json(DATA / "catalog.json", catalog)
    write_json(PUBLIC, payload, compact=True)
    return payload
