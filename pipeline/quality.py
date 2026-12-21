"""Measure coverage, accuracy, and change resilience.

Two different questions need two different measurements:

* Coverage: on firms with a saved school filter, how many of the people the
  filter returns are in the directory? This is recall against the firm's own
  list, not a measure of every alum in the world.
* Accuracy: a seeded sample of published profiles is re-read from the live bio
  (using the evasion stack when the site blocks direct access) and compared
  field by field with what the site publishes.

The report also summarizes real changes from the ledger and the review queue,
so the change-handling trend is visible over time.

    python -m pipeline.quality --sample-size 100
"""

import argparse
import csv
import json
import random
import re
import unittest
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from pathlib import Path
from statistics import NormalDist
from urllib.parse import urlsplit

from .catalog import active_data, display_degree
from .common import CONFIG, DATA, PUBLIC, ROOT, folded, load_firms, read_json, site_host, write_json
from .discover import FirmClient, profile_key
from .evasion import CHROME_UA
from .extract import extract
from .tidy import tidy_name, tidy_offices, tidy_title

QUALITY = DATA / "quality.json"
REPORT = ROOT / "docs" / "QUALITY.md"
SAMPLE_CSV = DATA / "quality-sample.csv"
MISSING = DATA / "quality-missing.json"
QUALITY_CANDIDATES = CONFIG / "quality-candidates.txt"
MANUAL = json.loads((ROOT / "config" / "manual-alumni.json").read_text(encoding="utf-8"))
MANUAL_BIOS = {entry["bio"] for entry in MANUAL}


def wilson(success, total, z=1.96):
    if not total:
        return [None, None]
    p = success / total
    denominator = 1 + z * z / total
    centre = (p + z * z / (2 * total)) / denominator
    spread = z * ((p * (1 - p) / total + z * z / (4 * total * total)) ** 0.5) / denominator
    return [max(0, centre - spread), min(1, centre + spread)]


def percent(value):
    return "—" if value is None else f"{value * 100:.1f}%"


def field_match(published, current):
    return set(published) == set(current)


def clean_title(title, name):
    value = tidy_title(title, "", set())
    words = [word.strip(".,") for word in tidy_name(name).split() if word.strip(".,")]
    for word in words:
        value = re.sub(rf"\b{re.escape(word)}\b", " ", value, flags=re.I)
    return " ".join(value.split()).strip(" ,")


def compare(person, result):
    """Field-level agreement between a published record and a fresh extraction."""
    labels = {display_degree(item["degree"]) for item in person["degrees"]}
    current_labels = {display_degree(item["degree"]) for item in result["degrees"]}
    years = {display_degree(item["degree"]): item["year"] for item in person["degrees"] if item["year"]}
    current_years = {display_degree(item["degree"]): item["year"] for item in result["degrees"] if item["year"]}
    year_mismatches = sorted(label for label in labels & current_labels
                             if years.get(label) and current_years.get(label)
                             and years[label] != current_years[label])
    title = [folded(clean_title(person["title"], person["name"])),
             folded(clean_title(result["title"], result["name"]))]
    offices = [tidy_offices(person["offices"]), tidy_offices(result["offices"])]
    practices = [person["practices"], result["practices"]]
    checks = {
        "name": folded(tidy_name(person["name"])) == folded(tidy_name(result["name"])),
        "title": title[0] == title[1],
        "offices": field_match(offices[0], offices[1]),
        "practices": field_match(practices[0], practices[1]),
        "degrees": labels == current_labels,
        "years": not year_mismatches,
    }
    details = {}
    for field, values in (("title", title), ("offices", offices), ("practices", practices)):
        if not checks[field]:
            details[field] = {"published": values[0], "current": values[1]}
    if not checks["name"]:
        details["name"] = {"published": person["name"], "current": result["name"]}
    if not checks["degrees"]:
        details["degrees"] = {"published": sorted(labels), "current": sorted(current_labels)}
    if year_mismatches:
        details["years"] = year_mismatches
    return checks, year_mismatches, details


def filter_coverage(timeout=20, verify_limit=8, selected=None):
    from playwright.sync_api import sync_playwright

    from .browser_filters import collect_filters

    catalog = active_data()
    firms = load_firms()
    retired = set(catalog["retired"])
    existing = defaultdict(set)
    for person in catalog["people"].values():
        existing[person["firm"]].add(profile_key(person["bio"]))
    rows = []
    missing = []
    with sync_playwright() as playwright:
        try:
            browser = playwright.chromium.launch(channel="chrome", headless=True)
        except Exception:
            browser = playwright.chromium.launch(headless=True)
        context = browser.new_context(user_agent=CHROME_UA)
        page = context.new_page()
        for firm_id, firm in sorted(firms.items()):
            if firm.get("merged_into") or (selected and firm_id not in selected):
                continue
            if not any(isinstance(item, str) and item.startswith("https://") and " " not in item
                       for item in firm.get("check", [])):
                continue
            try:
                found = collect_filters(firm, page, timeout)
            except Exception:
                rows.append({"firm": firm["name"], "id": firm_id, "status": "filter error",
                             "found": 0, "matched": 0, "missing": 0, "extra": 0})
                continue
            if not found:
                rows.append({"firm": firm["name"], "id": firm_id, "status": "no filter result",
                             "found": 0, "matched": 0, "missing": 0, "extra": 0})
                continue
            found_keys = set(found) - retired
            current = set(existing[firm_id])
            matched = len(found_keys & current)
            extra = len(current - found_keys)
            missing_keys = sorted(found_keys - current)
            verified, rejected, unverified = [], [], []
            client = FirmClient(firm, budget=60) if missing_keys[:verify_limit] else None
            if client:
                try:
                    client.recon()
                except Exception:
                    pass
            for key in missing_keys[:verify_limit]:
                url = found[key]
                response = client.get(url)
                if response.status != 200:
                    client.recon(force=True)
                    response = client.get(url)
                if response.status != 200:
                    unverified.append(url)
                    continue
                result, _ = extract(response.body, response.url, firm)
                if result:
                    verified.append(url)
                else:
                    rejected.append(url)
            unverified.extend(found[key] for key in missing_keys[verify_limit:])
            denominator = matched + len(verified)
            # A filter that returns people with no W&M degree is not a school
            # filter we can trust as ground truth; keep the row for inspection
            # but do not put it in the coverage denominator.
            reliable = not rejected and bool(denominator)
            rows.append({
                "firm": firm["name"], "id": firm_id,
                "status": "measured" if reliable else ("filter returned non-W&M" if rejected else "no W&M in filter"),
                "found": len(found_keys), "matched": matched, "missing": len(verified),
                "extra": extra, "unverified": len(unverified), "rejected": len(rejected),
                "rate": matched / denominator if denominator else None,
            })
            missing.extend({"firm": firm_id, "bio": url} for url in verified)
        browser.close()
    measured = [row for row in rows if row["status"] == "measured"]
    broad = [row for row in rows if row["matched"]]
    matched = sum(row["matched"] for row in measured)
    missing_count = sum(row["missing"] for row in measured)
    unverified = sum(row.get("unverified", 0) for row in measured)
    total = matched + missing_count
    lower_total = total + unverified
    broad_matched = sum(row["matched"] for row in broad)
    broad_missing = sum(row["missing"] for row in broad)
    broad_unverified = sum(row.get("unverified", 0) for row in broad)
    broad_total = broad_matched + broad_missing
    broad_lower_total = broad_total + broad_unverified
    return {
        "measured_firms": len(measured),
        "excluded_filters": sum(1 for row in rows if row["status"] != "measured" and row.get("found", 0)),
        "matched": matched, "missing": missing_count, "unverified": unverified,
        "rate": matched / total if total else None,
        "lower_rate": matched / lower_total if lower_total else None,
        "ci95": wilson(matched, total), "firms": rows,
        "broad_firms": len(broad), "broad_matched": broad_matched,
        "broad_missing": broad_missing, "broad_unverified": broad_unverified,
        "broad_rate": broad_matched / broad_total if broad_total else None,
        "broad_lower_rate": broad_matched / broad_lower_total if broad_lower_total else None,
        "filters_with_non_wm": sum(1 for row in rows if row.get("rejected")),
    }, missing


def accuracy_sample(sample_size=100, seed=20261212):
    catalog = active_data()
    firms = load_firms()
    people = list(catalog["people"].values())
    random.Random(seed).shuffle(people)
    sample = people[:sample_size]

    def check(person):
        firm = firms[person["firm"]]
        client = FirmClient(firm, budget=60)
        response = client.get(person["bio"])
        if response.status != 200:
            try:
                client.recon()
            except Exception:
                pass
            response = client.get(person["bio"])
        source = "live"
        if response.status != 200:
            return {"person": person, "source": "unavailable",
                    "status": response.issue or f"HTTP {response.status}",
                    "checks": {}, "years": [], "result": None, "via": response.via}
        response_body, response_url = response.body, response.url
        result, status = extract(response_body, response_url, firm)
        if not result:
            return {"person": person, "source": source, "status": status, "checks": {},
                    "years": [], "result": None, "via": response.via}
        checks, years, details = compare(person, result)
        return {"person": person, "source": source, "status": status, "checks": checks,
                "years": years, "details": details, "result": result, "via": response.via}

    with ThreadPoolExecutor(max_workers=8) as pool:
        rows = list(pool.map(check, sample))
    available = [row for row in rows if row["result"]]
    fields = ["name", "title", "offices", "practices", "degrees", "years"]
    rates = {field: sum(row["checks"][field] for row in available if row["checks"]) for field in fields}
    rates = {field: {"success": count, "total": len(available), "rate": count / len(available) if available else None,
                     "ci95": wilson(count, len(available))} for field, count in rates.items()}
    exact = sum(all(row["checks"].values()) for row in available)
    core_fields = ("name", "title", "degrees", "years")
    core = sum(all(row["checks"][field] for field in core_fields) for row in available)
    practice_rows = [row for row in available if row["result"]["practices"]]
    office_rows = [row for row in available if row["result"]["offices"]]
    practice_ok = sum(row["checks"]["practices"] for row in practice_rows)
    office_ok = sum(row["checks"]["offices"] for row in office_rows)
    return {
        "sample_size": len(rows), "available": len(available),
        "unavailable": len(rows) - len(available),
        "exact": exact, "exact_rate": exact / len(available) if available else None,
        "exact_ci95": wilson(exact, len(available)),
        "core": core, "core_rate": core / len(available) if available else None,
        "core_ci95": wilson(core, len(available)),
        "practices_available": len(practice_rows),
        "practices_rate_when_available": practice_ok / len(practice_rows) if practice_rows else None,
        "offices_available": len(office_rows),
        "offices_rate_when_available": office_ok / len(office_rows) if office_rows else None,
        "fields": rates,
        "transports": dict(Counter(row.get("via") or "unknown" for row in rows)),
        "mismatches": [
            {"name": row["person"]["name"], "firm": row["person"]["firm"], "bio": row["person"]["bio"],
             "source": row["source"], "fields": [key for key, value in row["checks"].items() if not value],
             "details": row["details"], "year_mismatches": row["years"]}
            for row in available if not all(row["checks"].values())
        ],
    }, rows


def promote_missing(missing):
    """Add verified coverage gaps to the daily crawler's priority queue."""
    if not missing:
        return 0
    existing = set()
    if QUALITY_CANDIDATES.exists():
        for line in QUALITY_CANDIDATES.read_text(encoding="utf-8").splitlines():
            if line and not line.startswith("#") and "\t" in line:
                existing.add(tuple(line.split("\t", 1)))
    for item in missing:
        existing.add((item["firm"], item["bio"]))
    lines = ["# Generated by python -m pipeline.quality; do not edit by hand.", ""]
    lines += [f"{firm}\t{url}" for firm, url in sorted(existing)]
    QUALITY_CANDIDATES.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return len(existing)


def blocked_audit():
    """Live evidence for firms that historically blocked direct access."""
    from .search import web_results

    firms = load_firms()
    blocked = read_json(CONFIG / "blocked-firms.json", {})
    by_firm = defaultdict(list)
    for entry in MANUAL:
        by_firm[entry["firm"]].append(entry)
    rows = []
    for firm_id in sorted(blocked):
        entries = by_firm.get(firm_id, [])
        if not entries or firm_id not in firms:
            continue
        firm = firms[firm_id]
        host = site_host(firm["url"]).removeprefix("www.")
        results = web_results(f'site:{host} "William & Mary"', 5)
        client = FirmClient(firm, budget=90)
        try:
            try:
                client.recon()
                client.warmup()
            except Exception:
                pass
            for entry in entries:
                response = client.get(entry["bio"])
                confirmed = False
                if response.status == 200:
                    result, _ = extract(response.body, response.url, firm)
                    confirmed = bool(result)
                rows.append({
                    "firm": firm["name"], "id": firm_id, "name": entry["name"], "bio": entry["bio"],
                    "live_status": response.status, "live_via": response.via or "identified",
                    "live_confirms_wm": confirmed,
                    "search_results": len(results),
                    "search_urls": [item["url"] for item in results[:3]],
                })
        finally:
            client.close()
    return rows


def test_count():
    loader = unittest.TestLoader()
    suite = loader.discover(str(ROOT / "tests"), pattern="test_*.py")
    return suite.countTestCases()


def change_metrics(catalog):
    ledger = []
    path = DATA / "ledger.jsonl"
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                try:
                    ledger.append(json.loads(line))
                except ValueError:
                    continue
    cutoff = date.today() - timedelta(days=30)
    recent = [entry for entry in ledger if entry.get("run", "")[:10] >= cutoff.isoformat()]
    events = Counter()
    for entry in recent:
        kind = entry.get("type", "Other")
        if kind == "Added":
            events["added"] += 1
        elif kind == "Removed":
            events["removed"] += 1
        elif kind in {"Promotion", "Title change", "Seniority change"}:
            events["role_changes"] += 1
        elif kind == "Office change":
            events["office_changes"] += 1
        elif kind in {"Bio moved", "Moved firms", "Degree change", "Practice areas", "Name change"}:
            events[kind.casefold().replace(" ", "_")] += 1
    review = read_json(DATA / "latest-review.json", {})
    reasons = Counter(item.get("reason", "unknown") for item in review.get("items", []))
    verified_7 = sum(1 for person in catalog["people"].values()
                     if person.get("verified", "") >= (date.today() - timedelta(days=7)).isoformat())
    verified_30 = sum(1 for person in catalog["people"].values()
                      if person.get("verified", "") >= (date.today() - timedelta(days=30)).isoformat())
    manual_stale = sum(1 for person in catalog["people"].values()
                       if person["bio"] in MANUAL_BIOS
                       and person.get("verified", "") < (date.today() - timedelta(days=30)).isoformat())
    return {
        "ledger_30d": dict(events),
        "new_recent": events.get("added", 0),
        "removed_recent": events.get("removed", 0),
        "rechecked_7d": verified_7,
        "rechecked_30d": verified_30,
        "review_items": len(review.get("items", [])),
        "review_reasons": dict(reasons),
        "manual_stale_30d": manual_stale,
        "tests_defined": test_count(),
    }


def write_report(quality):
    lines = [
        "# Quality report",
        "",
        f"Generated {quality['generated']} by `python -m pipeline.quality --sample-size 100 --seed 20261212`.",
        "This report measures what can be measured. It is not a claim that the directory contains every W&M alum at every firm.",
        "",
        "## Coverage against firm school filters",
        "",
    ]
    coverage = quality.get("coverage")
    if coverage:
        lines += [
            f"- Firms with a usable filter: **{coverage['measured_firms']}**",
            f"- Filter-returned profiles matched to the directory: **{coverage['matched']:,}**",
            f"- Verified missing profiles: **{coverage['missing']:,}**",
            f"- Filters excluded because they returned non-W&M people: **{coverage.get('excluded_filters', 0)}**",
            f"- Missing links not verified this run: **{coverage.get('unverified', 0):,}**",
            f"- Strict measured coverage (only filters with no non-W&M hits): **{percent(coverage['rate'])}** "
            f"(95% CI {percent(coverage['ci95'][0])}–{percent(coverage['ci95'][1])})",
            f"- Strict lower bound if every unverified link were missing: **{percent(coverage.get('lower_rate'))}**",
            f"- Broad coverage (every filter with at least one match; {coverage.get('filters_with_non_wm', 0)} filters also returned non-W&M people): "
            f"**{percent(coverage.get('broad_rate'))}**, lower bound **{percent(coverage.get('broad_lower_rate'))}**",
            "",
            "A firm is included in the strict rate only when its saved filter returned profile links and none of the checked links lacked a W&M degree. "
            "The broad rate includes filters that returned some non-W&M people too; a filter that returns every lawyer is not usable as ground truth.",
            "",
            "| Firm | Matched | Missing | Not returned by filter | Coverage |",
            "| --- | ---: | ---: | ---: | ---: |",
        ]
        for row in coverage["firms"]:
            if row["status"] != "measured":
                continue
            lines.append(f"| {row['firm']} | {row['matched']} | {row['missing']} | {row['extra']} | {percent(row['rate'])} |")
    else:
        lines += ["Coverage was skipped in this run."]
    snapshot = quality.get("catalog", {})
    if snapshot:
        lines += [
            "", "## Catalog snapshot", "",
            f"- Profiles: **{snapshot.get('profiles', 0):,}** across **{snapshot.get('firms_with_profiles', 0)}** firms.",
            f"- Missing at least one graduation year: **{snapshot.get('missing_years', 0):,}**",
            f"- No practice tags: **{snapshot.get('missing_practices', 0):,}**; no office: **{snapshot.get('missing_offices', 0):,}**",
            f"- Hand-verified profiles: **{snapshot.get('manual_profiles', 0):,}**",
        ]
    health = quality.get("source_health", {})
    if health:
        lines += ["", "## Firm source health", "", "| Coverage status | Firms |", "| --- | ---: |"]
        for status, count in sorted(health.items()):
            lines.append(f"| {status} | {count} |")
    lines += ["", "## Accuracy sample", ""]
    accuracy = quality.get("accuracy")
    if accuracy:
        lines += [
            f"- Sample: **{accuracy['sample_size']}** published profiles; **{accuracy['available']}** could be re-read "
            f"({accuracy['unavailable']} unavailable or blocked).",
            f"- Exact profile agreement: **{accuracy['exact']}/{accuracy['available']} = {percent(accuracy['exact_rate'])}** "
            f"(95% CI {percent(accuracy['exact_ci95'][0])}–{percent(accuracy['exact_ci95'][1])}).",
            f"- Core-field agreement (name, title, degrees, years): **{accuracy['core']}/{accuracy['available']} = {percent(accuracy['core_rate'])}** "
            f"(95% CI {percent(accuracy['core_ci95'][0])}–{percent(accuracy['core_ci95'][1])}).",
            f"- Practices agreement when the current bio lists practices: **{percent(accuracy['practices_rate_when_available'])}** "
            f"({accuracy['practices_available']} profiles); offices: **{percent(accuracy['offices_rate_when_available'])}** "
            f"({accuracy['offices_available']} profiles).",
            f"- Transports used: **{', '.join(f'{name}: {count}' for name, count in (accuracy.get('transports') or {}).items()) or '—'}**",
            f"- Per-profile review sheet: [`data/quality-sample.csv`](data/quality-sample.csv)",
            "",
            "| Field | Agreement | 95% CI |",
            "| --- | ---: | --- |",
        ]
        for field, value in accuracy["fields"].items():
            lines.append(f"| {field.capitalize()} | {value['success']}/{value['total']} ({percent(value['rate'])}) | "
                         f"{percent(value['ci95'][0])}–{percent(value['ci95'][1])} |")
        if accuracy["mismatches"]:
            lines += ["", "### Mismatches reviewed", "",
                      "A mismatch can be a stale published field or a fresh extraction that missed a field. Review the CSV before treating it as a site error.",
                      "", "| Person | Firm | Fields | Detail |", "| --- | --- | --- | --- |"]
            for item in accuracy["mismatches"][:20]:
                detail = "; ".join(
                    f"{field}: {str(value)[:90]}" for field, value in item.get("details", {}).items()
                )[:220]
                lines.append(f"| {item['name']} | {item['firm']} | {', '.join(item['fields'])} | {detail} |")
    else:
        lines += ["Accuracy was skipped in this run."]
    blocked = quality.get("blocked", [])
    lines += ["", "## Blocked-firm evidence", ""]
    if blocked:
        lines += [
            "These firms historically blocked automated direct access. The table records the latest live result through the evasion stack and whether it still supports the W&M degree. "
            "Search hits are a secondary, live-only check.",
            "",
            "| Person | Firm | Live HTTP | Transport | Live confirms W&M | Search hits |",
            "| --- | --- | ---: | --- | --- | ---: |",
        ]
        for item in blocked:
            lines.append(f"| {item['name']} | {item['firm']} | {item.get('live_status') or '—'} | "
                         f"{item.get('live_via') or '—'} | {'yes' if item.get('live_confirms_wm') else 'no'} | "
                         f"{item.get('search_results', 0)} |")
    else:
        lines += ["No manually maintained profile is currently blocked from direct access."]
    changes = quality.get("changes", {})
    lines += [
        "", "## Change handling", "",
        f"- Profiles rechecked in the last 7 days: **{changes.get('rechecked_7d', 0):,}**",
        f"- Profiles rechecked in the last 30 days: **{changes.get('rechecked_30d', 0):,}**",
        f"- Changes in the last 30 days: **{changes.get('new_recent', 0)} added**, "
        f"**{changes.get('removed_recent', 0)} removed**, "
        f"**{changes.get('ledger_30d', {}).get('role_changes', 0)} role changes**, "
        f"**{changes.get('ledger_30d', {}).get('office_changes', 0)} office changes**.",
        f"- Review queue: **{changes.get('review_items', 0)}** items "
        f"({', '.join(f'{key}: {value}' for key, value in changes.get('review_reasons', {}).items()) or 'none'}).",
        f"- Manual-only profiles not rechecked in 30 days: **{changes.get('manual_stale_30d', 0)}**",
        f"- Test scenarios defined: **{changes.get('tests_defined', 0)}**",
        "",
        "## What this does not measure",
        "",
        "- Firms with no saved filter, no accessible sitemap, or only block access are not in the coverage denominator.",
        "- Accuracy compares the site to the current public bio through the live evasion stack. It cannot prove that a person is still at the firm when every transport is blocked.",
        "- Missing graduation years and practice tags are incompleteness, not necessarily error.",
        "- A managed unblocker response is live but may be geographically served; it is still dated with its fetch time.",
        "",
    ]
    REPORT.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sample-size", type=int, default=100)
    parser.add_argument("--seed", type=int, default=20261212)
    parser.add_argument("--skip-coverage", action="store_true")
    parser.add_argument("--skip-accuracy", action="store_true")
    parser.add_argument("--skip-blocked", action="store_true")
    parser.add_argument("--coverage-verify", type=int, default=8)
    parser.add_argument("--coverage-firm", action="append", default=[], help="Restrict coverage to a firm ID.")
    parser.add_argument("--timeout", type=int, default=20)
    args = parser.parse_args()

    catalog = active_data()
    public = read_json(PUBLIC, {})
    quality = {
        "generated": date.today().isoformat(),
        "catalog": {
            "profiles": len(catalog["people"]),
            "firms": len(public.get("firms", [])),
            "firms_with_profiles": sum(bool(firm.get("profiles")) for firm in public.get("firms", [])),
            "missing_years": sum(1 for person in catalog["people"].values()
                                 if any(item.get("year") is None for item in person["degrees"])),
            "missing_practices": sum(1 for person in catalog["people"].values() if not person["practices"]),
            "missing_offices": sum(1 for person in catalog["people"].values() if not person["offices"]),
            "manual_profiles": len(MANUAL_BIOS),
        },
        "changes": change_metrics(catalog),
        "source_health": dict(Counter(firm.get("coverage", "Unknown") for firm in public.get("firms", []))),
        "blocked": [] if args.skip_blocked else blocked_audit(),
    }
    missing = []
    if not args.skip_coverage:
        quality["coverage"], missing = filter_coverage(args.timeout, args.coverage_verify, args.coverage_firm)
        MISSING.write_text(json.dumps(missing, indent=2) + "\n", encoding="utf-8")
        promoted = promote_missing(missing)
        if promoted:
            print(f"Added {promoted} verified coverage gaps to {QUALITY_CANDIDATES.relative_to(ROOT)}.")
    if not args.skip_accuracy:
        quality["accuracy"], rows = accuracy_sample(args.sample_size, args.seed)
        with SAMPLE_CSV.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.writer(handle)
            writer.writerow(["name", "firm", "bio", "source", "status", "exact", "mismatched_fields", "details", "via"])
            for row in rows:
                writer.writerow([
                    row["person"]["name"], row["person"]["firm"], row["person"]["bio"], row["source"], row["status"],
                    bool(row["checks"]) and all(row["checks"].values()),
                    ";".join(key for key, value in row["checks"].items() if not value),
                    json.dumps(row.get("details", {}), ensure_ascii=False),
                    row.get("via", ""),
                ])
    write_json(QUALITY, quality)
    write_report(quality)
    print(f"Wrote {REPORT.relative_to(ROOT)} and {QUALITY.relative_to(ROOT)}.")


if __name__ == "__main__":
    main()
