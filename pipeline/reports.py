"""Back-end reports for checking the directory (never published on the site).

docs/CHANGE_LEDGER.md   Every addition, removal, move, promotion, and correction,
                        run by run, each with the reason it happened.
data/ledger.jsonl       The same entries as data, one JSON object per line; the
                        permanent record the ledger page is built from.
docs/AUDIT.md           Where the directory may be incomplete or wrong: firms with
                        gaps, people not rechecked automatically, inferences and
                        manual overrides, people held for review, missing fields,
                        and the standing assumptions.

Both pages are rebuilt after every refresh. To rebuild them by hand:

    python -m pipeline.reports
"""
import json
from collections import Counter, defaultdict
from datetime import date, datetime, timezone

from .common import CONFIG, DATA, PUBLIC, ROOT, load_firms, read_json
from .discover import profile_key
from .sources_report import crawl_numbers
from .tidy import tidy_name

LEDGER_DATA = DATA / "ledger.jsonl"
LEDGER_DOC = ROOT / "docs" / "CHANGE_LEDGER.md"
AUDIT_DOC = ROOT / "docs" / "AUDIT.md"
RANK = {"Support": 0, "Associate": 1, "Counsel": 2, "Partner": 3}
ORDER = ["Added", "Removed", "Moved firms", "Promotion", "Seniority change", "Title change",
         "Office change", "Degree change", "Name change", "Bio moved", "Practice areas"]
REASONS = {
    "unclear_degree": "Bio mentions W&M but the degree could not be read with confidence.",
    "unclear_title": "Bio mentions a W&M degree but the job title could not be read.",
    "existing_bio_unclear_title": "A listed person's bio no longer shows a clear title.",
    "existing_bio_unclear_degree": "A listed person's bio no longer shows a clear W&M degree.",
    "existing_bio_gone": "A listed person's bio returned an error (they may have left).",
    "existing_bio_inactive_title": "A listed person's bio now shows a retired/former title.",
    "existing_bio_redirected": "A listed person's bio now redirects elsewhere.",
    "existing_bio_no_school": "A listed person's bio no longer mentions W&M.",
    "existing_bio_other_affiliation": "A listed person's bio mentions W&M only as a non-degree affiliation.",
    "existing_bio_no_profile": "A listed person's bio page no longer looks like a bio.",
    "degrees_evidence_changed": "The bio's degree text changed; the published degrees were kept pending a check.",
    "offices_evidence_changed": "The bio no longer lists an office; the published office was kept pending a check.",
    "practices_evidence_changed": "The bio no longer lists practices; the published ones were kept pending a check.",
    "possible_lateral_or_same_name": "A new bio has the same name as someone already listed (a move or a namesake?).",
    "multiple_matching_new_bios": "Several new bios share one name; needs a person to sort out.",
    "name_changed_at_existing_url": "The name on an existing bio changed.",
}


def cell(text):
    return str(text).replace("|", "\\|").replace("\n", " ")


def degree_text(degrees):
    return ", ".join(f"{d['degree'].replace('.', '')}{' ' + str(d['year']) if d.get('year') else ''}"
                     for d in degrees) or "—"


def pair_text(pairs):
    return ", ".join(f"{label.replace('.', '')}{' ' + str(year) if year else ''}" for label, year in pairs) or "—"


# ---------------------------------------------------------------- ledger

def ledger_entries(changes, before, people, firms, decisions, applied_now, mode, when=None):
    """Turn one run's raw field changes into plain-language ledger entries."""
    when = when or datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    by_bio = {}
    for decision in decisions:
        if decision["id"] in applied_now:
            by_bio[profile_key(decision["bio"])] = decision
    entries = []
    for change in changes:
        old = before.get(change["id"])
        new = people.get(change["id"])
        person = new or old
        fields = change["fields"]
        decision = by_bio.get(profile_key(person["bio"])) or (old and by_bio.get(profile_key(old["bio"])))
        firm = firms.get(person["firm"], {}).get("name", person["firm"])
        details, kinds = [], []
        if "listing" in fields and new and not old:
            kinds.append("Added")
            details.append(f"{new['title']}; W&M {degree_text(new['degrees'])}")
            evidence = "; ".join(d["evidence"][:120] for d in new["degrees"])
            why = (f"Manual decision: {decision['reason']}" if decision else
                   f"New bio found on the firm's website. Degree evidence: \"{evidence}\"")
        elif "listing" in fields and old and not new:
            kinds.append("Removed")
            details.append(f"Was {old['title']}; W&M {degree_text(old['degrees'])}")
            why = (f"Manual decision: {decision['reason']}" if decision else
                   "Removed without a recorded decision — check this.")
        else:
            if "firm" in fields:
                kinds.append("Moved firms")
                details.append(f"{firms.get(old['firm'], {}).get('name', old['firm'])} → {firm}")
            elif "bio" in fields:
                kinds.append("Bio moved")
                details.append("Firm moved the bio to a new web address")
            if "seniority" in fields:
                up = RANK.get(fields["seniority"]["after"], 0) > RANK.get(fields["seniority"]["before"], 0)
                kinds.append("Promotion" if up and not decision else "Seniority change")
                details.append(f"{fields['seniority']['before']} → {fields['seniority']['after']}")
            if "title" in fields:
                kinds.append("Title change")
                details.append(f"Title \"{fields['title']['before']}\" → \"{fields['title']['after']}\"")
            if "offices" in fields:
                kinds.append("Office change")
                details.append(f"{', '.join(fields['offices']['before']) or '—'} → {', '.join(fields['offices']['after']) or '—'}")
            if "degrees" in fields:
                kinds.append("Degree change")
                details.append(f"{pair_text(fields['degrees']['before'])} → {pair_text(fields['degrees']['after'])}")
            if "name" in fields:
                kinds.append("Name change")
                details.append(f"\"{fields['name']['before']}\" → \"{fields['name']['after']}\"")
            if "practices" in fields:
                kinds.append("Practice areas")
                details.append(f"Practice areas: {', '.join(fields['practices']['after']) or '—'}")
            if "Moved firms" in kinds and not decision:
                why = ("A new bio at the new firm matches this person's name and W&M degree year, "
                       "and the old bio is confirmed gone.")
            elif decision:
                why = f"Manual decision: {decision['reason']}"
            else:
                why = f"The firm's bio, re-read on {person['verified']}, now shows this."
        kind = min(kinds, key=ORDER.index) if kinds else "Other"
        entries.append({
            "run": when, "mode": mode, "type": kind, "name": tidy_name(person["name"]), "firm": firm,
            "bio": person["bio"], "details": "; ".join(details), "why": why,
            "decision": decision["id"] if decision else None,
        })
    entries.sort(key=lambda item: (ORDER.index(item["type"]) if item["type"] in ORDER else 99, item["name"]))
    return entries


def append_ledger(entries):
    if not entries:
        return
    LEDGER_DATA.parent.mkdir(parents=True, exist_ok=True)
    with LEDGER_DATA.open("a", encoding="utf-8") as handle:
        for entry in entries:
            handle.write(json.dumps(entry, ensure_ascii=False) + "\n")


def read_ledger():
    if not LEDGER_DATA.exists():
        return []
    return [json.loads(line) for line in LEDGER_DATA.read_text(encoding="utf-8").splitlines() if line.strip()]


def write_ledger_doc():
    entries = read_ledger()
    runs = defaultdict(list)
    for entry in entries:
        runs[(entry["run"], entry["mode"])].append(entry)
    lines = [
        "# Change ledger",
        "",
        "Every change to the directory, newest first. Each run of the pipeline gets a section;",
        "each row says who changed, what changed, and why. *Manual decision* means a person",
        "entered the change in `data/decisions.json` (the reason is quoted). Anything else came",
        "from re-reading the firm's own bio. Click a name to open the bio and check it yourself.",
        "",
        "Generated by `python -m pipeline.reports` from `data/ledger.jsonl`. Not shown on the website.",
        "",
    ]
    # Newest run first, in the order runs were written to the ledger.
    for (run, mode), items in reversed(list(runs.items())):
        label = {"crawl": "Daily refresh", "editorial": "Manual edits", "baseline": "Ledger started"}.get(mode, mode)
        counts = Counter(item["type"] for item in items)
        summary = " · ".join(f"{counts[kind]} {kind.lower()}" for kind in ORDER + ["Other", "Baseline"] if counts[kind])
        lines += [f"## {run} — {label}", "", f"**{summary}**", ""]
        baseline = [item for item in items if item["type"] == "Baseline"]
        for item in baseline:
            lines += [item["details"], ""]
        rows = [item for item in items if item["type"] != "Baseline"]
        if rows:
            lines += ["| Change | Person | Firm | What changed | Why |", "| --- | --- | --- | --- | --- |"]
            for item in rows:
                lines.append(f"| {item['type']} | [{cell(item['name'])}]({item['bio']}) | {cell(item['firm'])} "
                             f"| {cell(item['details'])} | {cell(item['why'])} |")
            lines.append("")
    LEDGER_DOC.parent.mkdir(exist_ok=True)
    LEDGER_DOC.write_text("\n".join(lines), encoding="utf-8")


# ---------------------------------------------------------------- audit

def write_audit():
    firms = load_firms()
    catalog = read_json(DATA / "catalog.json", {})
    people = catalog.get("people", {})
    directory = read_json(PUBLIC, {})
    published = directory.get("people", [])
    manual = read_json(CONFIG / "manual-alumni.json", [])
    decisions = read_json(DATA / "decisions.json", [])
    review = read_json(DATA / "latest-review.json", {})
    spot_check = read_json(DATA / "audit-spot-check.json", {})
    coverage = catalog.get("coverage", {})
    today = date.today()
    in_scope = {key: firm for key, firm in firms.items() if not firm.get("merged_into")}
    manual_bios = {profile_key(entry["bio"]) for entry in manual}
    manual_by_firm = Counter(person["firm"] for person in published if profile_key(person["bio"]) in manual_bios)
    count_by_firm = Counter(person["firm"] for person in published)
    overridden = {key: person for key, person in people.items() if person.get("overrides")}
    firm_name = lambda key: firms.get(key, {}).get("name", key)
    link = lambda name, url: f"[{cell(tidy_name(name))}]({url})"

    lines = [
        "# Audit: where the directory may be wrong or incomplete",
        "",
        f"Rebuilt after every refresh; last rebuilt {today.isoformat()}. Not shown on the website.",
        "Use this page to decide what to double-check. Each section says what the risk is and",
        "lists the exact firms, people, or rules involved.",
        "",
        "## At a glance",
        "",
        f"- **{len(published):,} people** published across **{sum(1 for k in in_scope if count_by_firm[k])}** of "
        f"**{len(in_scope)}** firms in scope.",
        f"- **{sum(1 for p in people.values() if profile_key(p['bio']) not in manual_bios):,}** found and re-checked "
        f"automatically from firm bios; **{sum(manual_by_firm.values()):,}** listed through manual verification.",
        f"- **{len(overridden)}** people have at least one field set by hand (see *Manual overrides*).",
        f"- **{len(review.get('items', []))}** items are waiting for review (possible alumni not yet published, "
        "or published people whose bios changed).",
        "",
    ]

    if spot_check:
        lines.extend([f"## Manual spot-check ({spot_check['date']})", "", spot_check["method"], ""])
        lines.extend(f"- {finding}" for finding in spot_check["findings"])
        lines.append("")

    # Firms with gaps
    not_covered, partial, unread, no_route, hand_only = [], [], [], [], []
    totals = Counter()
    for key, firm in sorted(in_scope.items(), key=lambda item: (item[1]["rank"] or 999, item[1]["name"])):
        scan = crawl_numbers(key)
        status = coverage.get(key, {})
        issues = ", ".join(status.get("issues", []))
        label = f"{firm['rank'] or 'Boutique'}. {firm['name']}"
        if not scan.found and not manual_by_firm[key]:
            not_covered.append(f"- **{label}** — no bios collected and none checked by hand"
                               + (f" ({issues})" if issues else ""))
        elif manual_by_firm[key] and manual_by_firm[key] == count_by_firm[key] and not scan.read:
            count = manual_by_firm[key]
            hand_only.append(f"- **{label}** — {count} {'person' if count == 1 else 'people'}, all checked by hand"
                             + (f"; site issue: {issues}" if issues else ""))
        else:
            totals.update(scan._asdict())
            if issues:
                partial.append(f"{firm['name']} ({issues})")
            unresolved = scan.queued + scan.failed + scan.unconfirmed
            if scan.found and unresolved / scan.found > 0.05:
                row = (f"| {label} | {scan.found:,} | {scan.queued:,} | {scan.failed:,} "
                       f"| {scan.unconfirmed:,} |")
                unread.append((unresolved, row))
        if not firm.get("check"):
            no_route.append(f"{firm['name']}")
    lines += [
        "## Firms with gaps",
        "",
        f"The crawl cache has **{totals['found']:,}** candidate URLs outside the hand-only firms. "
        f"It records **{totals['read']:,}** assessed pages, **{totals['queued']:,}** queued URLs, "
        f"**{totals['failed']:,}** fetch failures, **{totals['unconfirmed']:,}** redirects or unconfirmed bios, "
        f"and **{totals['gone']:,}** URLs that returned 404 or 410. Candidate URLs can include duplicates, stale links, "
        "and pages outside the current roster. The size of the full eligible population is unknown.",
        "",
        "### Not covered at all",
        "No alumni can be listed for these firms until a way to read their bios is found. "
        "Any W&M alumni there are missing.",
        "",
        *(not_covered or ["- None."]), "",
        "### Covered only by hand",
        "These firms have manually verified listings and no assessed bios in the current crawl cache. "
        "Use the firm sources to recheck their rosters.",
        "",
        *(hand_only or ["- None."]), "",
        "### Discovery warnings",
        f"For {len(partial)} firms, the cache records an error during discovery or a limited crawl. "
        "A failed directory or sitemap can leave current bios outside the cache entirely.",
        "",
        "<details><summary>Show the firms</summary>",
        "",
        *([f"- {item}" for item in partial] or ["- None."]),
        "",
        "</details>",
        "",
        "### Unresolved candidate URLs",
        "More than 5% of the firm's candidate URLs are queued, failed to load, redirected away from a bio, "
        "or could not be identified as a bio.",
        "",
        *(["| Firm | Candidate URLs | Queued | Fetch failures | Redirected or unconfirmed |",
           "| --- | ---: | ---: | ---: | ---: |", *[row for _, row in sorted(unread, reverse=True)]]
          if unread else ["- None."]), "",
        "### Firms without a recorded verification route",
        f"{len(no_route)} firms have no recorded link for checking the count against the firm's own "
        "site: " + (", ".join(no_route) if no_route else "none") + ".",
        "",
    ]

    # People not re-checked automatically
    hand = sorted((p for p in people.values() if profile_key(p["bio"]) in manual_bios),
                  key=lambda p: (firm_name(p["firm"]), p["name"]))
    stale = sorted((p for p in people.values() if profile_key(p["bio"]) not in manual_bios
                    and (today - date.fromisoformat(p["verified"])).days > 30),
                   key=lambda p: p["verified"])
    lines += [
        "## People not re-checked recently",
        "",
        f"### Checked by hand ({len(hand)})",
        "Verified once from the firm's people search or bio; not re-checked automatically.",
        "",
        "<details><summary>Show the list</summary>",
        "",
        *[f"- {link(p['name'], p['bio'])} — {firm_name(p['firm'])}, {degree_text(p['degrees'])}" for p in hand],
        "",
        "</details>",
        "",
        f"### Automatically tracked but not confirmed in over 30 days ({len(stale)})",
        "The crawler has not re-read these bios recently, so a departure or change may be missed.",
        "",
        *([f"- {link(p['name'], p['bio'])} — {firm_name(p['firm'])}, last confirmed {p['verified']}" for p in stale]
          or ["- None."]),
        "",
    ]

    # Inferences and overrides
    published_bios = {profile_key(person["bio"]) for person in published}
    school_filter_only = [entry for entry in manual if entry.get("source") == "school_filter"
                          and profile_key(entry["bio"]) in published_bios]
    lines += [
        "## Inferences and manual overrides",
        "",
        f"### School-filter matches awaiting individual degree evidence ({len(school_filter_only)})",
        "A firm's school filter matched W&M for these listings. Their degree type and year still need "
        "individual confirmation.",
        "",
        "<details><summary>Show the list</summary>",
        "",
        *[f"- {link(e['name'], e['bio'])} — {firm_name(e['firm'])} (filter: {e['school']})"
          for e in school_filter_only],
        "",
        "</details>",
        "",
        f"### Manual overrides ({len(overridden)})",
        "Fields set by hand that the crawler will not change while the bio stays the same. The reason is "
        "the one recorded in `data/decisions.json`.",
        "",
    ]
    reasons = {}
    for decision in decisions:
        if decision["action"] == "correct":
            reasons.setdefault(profile_key(decision["bio"]), []).append(decision)
    rows = []
    for person in sorted(overridden.values(), key=lambda p: (firm_name(p["firm"]), p["name"])):
        fields = ", ".join(sorted(person["overrides"]))
        why = " / ".join(d["reason"] for d in reasons.get(profile_key(person["bio"]), [])) or "—"
        rows.append(f"| {link(person['name'], person['bio'])} | {cell(firm_name(person['firm']))} | {fields} | {cell(why)} |")
    lines += ["<details><summary>Show the list</summary>", "",
              "| Person | Firm | Fields set by hand | Why |", "| --- | --- | --- | --- |", *rows, "", "</details>", ""]
    hidden = [d for d in decisions if d["action"] == "hide"]
    lines += [
        f"### Removed or blocked by hand ({len(hidden)})",
        "These bios are kept off the directory on purpose.",
        "",
        *[f"- <{d['bio']}> — {cell(d['reason'])}" for d in hidden],
        "",
    ]

    # Review queue
    groups = defaultdict(list)
    for item in review.get("items", []):
        groups[item["reason"]].append(item)
    lines += [
        "## Waiting for review",
        "",
        "The pipeline held these entries for review. Possible alumni "
        "without a verified listing remain unpublished. Reviewed corrections are recorded in `data/decisions.json`.",
        "",
    ]
    for reason, items in sorted(groups.items(), key=lambda kv: -len(kv[1])):
        lines += [f"### {REASONS.get(reason, reason)} ({len(items)})", ""]
        lines += [f"- {firm_name(item['firm'])}: <{item['bio']}>" for item in items]
        lines.append("")
    if not groups:
        lines += ["- Nothing waiting.", ""]

    # Missing fields
    no_year = sum(1 for p in published if not any(d["year"] for d in p["degrees"]))
    no_office = sum(1 for p in published if not p["offices"])
    no_practice = sum(1 for p in published if not p["practices"])
    generic = [p for p in published if any(d["degree"] in {"Bachelor’s", "Master’s", "Degree", "Law degree"}
                                            for d in p["degrees"])]
    lines += [
        "## Missing or vague details",
        "",
        f"- **{no_year:,}** listings have no recorded graduation year (they sort last by year).",
        f"- **{no_office:,}** listings have no recorded office.",
        f"- **{no_practice:,}** listings have no recorded practice category.",
        f"- **{len(generic)}** people have a degree without a specific type"
        + (": " + ", ".join(link(p["name"], p["bio"]) for p in generic) if generic else "") + ".",
        "",
    ]

    # Standing assumptions
    lines += [
        "## Standing assumptions",
        "",
        "- **Scope.** Only the 2026 Am Law 200 and 25 selected boutiques (`config/firms.tsv`). Alumni at "
        "other firms, in-house, or in government are out of scope.",
        "- **W&M degree must be on the firm bio.** Someone whose bio omits William & Mary is not listed, "
        "even if they are an alum. The exceptions are hand decisions that cite another source "
        "(listed under *Manual overrides*).",
        "- **Every degree type and every role counts**, including non-lawyer staff with a W&M degree.",
        "- **Departures are slow to show.** A person is removed only after their bio is confirmed gone "
        "(HTTP 410, two separate 404s, or a retired/former title) or by a hand decision.",
        "- **Moves between firms** are linked automatically only when the name and a W&M degree year "
        "match exactly; anything less goes to review.",
        "- **Seniority is inferred from the title**: partner/member/shareholder/principal/chair → Partner; "
        "counsel → Counsel; associate/attorney/law clerk → Associate; everything else → Support.",
        "- **Locations.** Offices are shown as the firm names them; the location filter groups suburbs "
        "into metro areas as defined in `config/locations.json`.",
        "- **Practice areas** are mapped from each firm's own labels to 36 shared categories, sometimes "
        "with an AI model; unmapped labels are dropped.",
        "- **Firm school filters can miss people.** Some firms' own W&M filters omit alumni who are in "
        "the bios (see the notes in `docs/FIRM_SOURCES.md`), so a filter count is a check, not proof.",
        "",
    ]
    AUDIT_DOC.parent.mkdir(exist_ok=True)
    AUDIT_DOC.write_text("\n".join(lines), encoding="utf-8")


def main():
    write_ledger_doc()
    write_audit()
    print(f"Wrote {LEDGER_DOC.relative_to(ROOT)} ({len(read_ledger())} ledger entries) and {AUDIT_DOC.relative_to(ROOT)}.")


if __name__ == "__main__":
    main()
