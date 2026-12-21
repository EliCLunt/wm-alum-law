import argparse
import os
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from .catalog import active_data, apply_decisions, publish, reconcile, record_changes
from .common import CACHE, CONFIG, DATA, PUBLIC, read_json, site_host, write_json, load_firms
from .crawl import crawl_firm
from .discover import profile_key
from .extract import CONTACT_DETAIL
from .linkedin import build_queue
from .model import PracticeNormalizer
from .search import providers
from . import reports, sources_report


def get_args():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--firm", action="append", help="Firm ID or hostname, repeatable.")
    parser.add_argument("--workers", type=int, default=18, help="Number of firms scanned at once.")
    parser.add_argument("--per-firm", type=int, default=60, help="Maximum bio requests per firm.")
    parser.add_argument("--budget", type=int, default=240, help="Seconds of crawling allowed per firm.")
    parser.add_argument("--model-calls", type=int, default=60, help="Maximum optional model requests per run.")
    parser.add_argument("--cache", default=str(CACHE), help="Directory for resumable crawl data.")
    parser.add_argument("--discover", action="store_true", help="Rescan firm discovery sources.")
    parser.add_argument("--known-only", action="store_true", help="Skip discovery and revisit published, cached, and manually seeded candidates.")
    parser.add_argument("--force", action="store_true", help="Recheck profiles before their cache expires.")
    parser.add_argument("--recon", action="store_true", help="Force a fresh blocker recon for each firm.")
    parser.add_argument("--recheck", default="", help="Comma-separated statuses to recheck now, e.g. after a parser fix.")
    parser.add_argument("--publish-only", action="store_true", help="Apply editorial decisions with no network traffic.")
    parser.add_argument("--dry-run", action="store_true", help="Update the crawl cache and report only.")
    args = parser.parse_args()
    if min(args.workers, args.per_firm, args.model_calls) < 0 or args.workers == 0:
        parser.error("workers must be positive and request limits must be nonnegative")
    return args


def main():
    options = get_args()
    firms = load_firms()
    selected = [firm_id for firm_id, firm in firms.items() if not firm.get("merged_into")]
    if options.firm:
        hosts = {site_host(firm["url"]): key for key, firm in firms.items()}
        selected = list(dict.fromkeys(hosts.get(key.removeprefix("www."), key) for key in options.firm))
        if unknown := set(selected) - firms.keys():
            raise SystemExit("Unknown firms: " + ", ".join(sorted(unknown)))
    if len(firms) != 225 or {firm["rank"] for firm in firms.values() if firm["rank"]} != set(range(1, 201)):
        raise SystemExit("The firm roster must contain ranks 1–200 and 25 additional boutiques.")

    # Dates follow Williamsburg time, so a late-evening refresh is not stamped with tomorrow's UTC date.
    day = datetime.now(ZoneInfo("America/New_York")).date().isoformat()
    catalog = active_data()
    before = dict(catalog["people"])
    old_directory = read_json(PUBLIC, {})
    decisions = read_json(DATA / "decisions.json", [])
    previous = set(catalog["applied"])
    apply_decisions(catalog, decisions, firms, day)
    by_firm = defaultdict(list)
    seeds = defaultdict(list)
    firm_lookup = {host: key for key, firm in firms.items()
                   for host in [site_host(firm["url"]), *firm.get("hosts", [])]}
    for person in catalog["people"].values():
        by_firm[person["firm"]].append(person)
    for line in (CONFIG / "seed-bios.txt").read_text(encoding="utf-8").splitlines():
        url = line.strip()
        if url and not url.startswith("#"):
            if firm_id := firm_lookup.get(site_host(url)):
                seeds[firm_id].append(url)
            else:
                raise SystemExit("Seed bio must use a configured firm host: " + url)

    observations = {}
    pending = []
    failures = []
    events = Counter()
    model = PracticeNormalizer(0 if options.publish_only else options.model_calls)
    if not options.publish_only:
        key = ",".join(providers())
        with ThreadPoolExecutor(max_workers=options.workers) as pool:
            jobs = {
                pool.submit(crawl_firm, firms[firm_id], by_firm[firm_id], seeds[firm_id], options, model, key): firm_id
                for firm_id in selected
            }
            for future in as_completed(jobs):
                firm_id = jobs[future]
                try:
                    latest, review, summary = future.result()
                except Exception as error:
                    failures.append({"firm": firm_id, "error": f"{type(error).__name__}: {error}"})
                    print(f"{firm_id}: failed ({type(error).__name__}: {error})", flush=True)
                    continue
                for source, observation in latest.items():
                    candidate = observation.get("candidate")
                    if candidate and CONTACT_DETAIL.search(candidate["title"]):
                        pending.append({"firm": firm_id, "bio": candidate["bio"], "reason": "unclear_title"})
                        continue
                    observations[source] = observation
                pending.extend(review)
                catalog["coverage"][firm_id] = summary
                print(f"{firm_id}: {summary['coverage']}, {summary['discovered']} discovered, "
                      f"{summary['checked']} checked, {summary['parsed']} parsed to date", flush=True)
        held, events = reconcile(catalog, observations)
        pending.extend(held)

    # Preserve outstanding issues for firms outside a targeted refresh; current
    # failures are never taken as proof that a previously published bio is gone.
    old_report = read_json(DATA / "latest-review.json", {})
    failed_firms = {item["firm"] for item in failures}
    pending.extend(item for item in old_report.get("items", [])
                   if options.publish_only or item["firm"] not in selected or item["firm"] in failed_firms)
    active_sources = {profile_key(person["bio"]): person for person in catalog["people"].values()}
    reviewed_fields = {
        "existing_bio_unclear_title": "title",
        "degrees_evidence_changed": "degrees",
        "offices_evidence_changed": "offices",
        "practices_evidence_changed": "practices",
    }
    retired = set(catalog["retired"])
    unique = {
        (item["bio"], item["reason"]): item for item in pending
        if (source := profile_key(item["bio"])) not in retired
        and not (source in active_sources and item["reason"] in {"unclear_title", "unclear_degree"})
        and reviewed_fields.get(item["reason"]) not in active_sources.get(source, {}).get("overrides", {})
    }
    changes = record_changes(catalog, before, day)
    mode = "editorial" if options.publish_only else "crawl"
    ledger = reports.ledger_entries(changes, before, catalog["people"], firms, decisions,
                                    set(catalog["applied"]) - previous, mode)
    report = {
        "date": day, "mode": "editorial" if options.publish_only else "crawl",
        "items": sorted(unique.values(), key=lambda item: (item["firm"], item["bio"], item["reason"])),
        "events": dict(events), "changes": changes, "failures": failures, "llm_calls": model.calls, "llm_errors": model.errors,
    }
    report_path = DATA / "latest-review.json"
    if options.dry_run:
        report_path = Path(options.cache) / "review.json"
    write_json(report_path, report)
    if failures and len(failures) == len(selected):
        raise SystemExit("Every selected firm raised an unexpected exception.")
    if not options.dry_run:
        fresh = any(person["verified"] == day for person in catalog["people"].values())
        updated = day if catalog["applied"] != sorted(previous) or fresh else old_directory.get("updated")
        repository = os.getenv("GITHUB_REPOSITORY") or old_directory.get("repository", "")
        payload = publish(catalog, firms, updated)
        print(f"Published {len(payload['people'])} profiles across {sum(bool(f['profiles']) for f in payload['firms'])} firms.")
        # Residue for the LinkedIn year queue: people whose bio omits a year.
        try:
            queued = build_queue()
            print(f"LinkedIn queue: {len(queued)} people with a missing year.")
        except Exception as error:
            print(f"LinkedIn queue skipped ({type(error).__name__}: {error}).")
        # A small heartbeat file gives the next run a visible success record and
        # keeps the repository active, so GitHub does not disable the schedule
        # after 60 quiet days. Editorial-only runs do not touch it, so a
        # push-triggered deployment cannot create a commit loop.
        if not options.publish_only:
            utc_day = datetime.now(timezone.utc).date().isoformat()
            records = list(catalog["people"].values())
            status = {
                "refreshed": day,
                "profiles": len(payload["people"]),
                "firms": len(payload["firms"]),
                "firms_with_profiles": sum(bool(f["profiles"]) for f in payload["firms"]),
                "review_items": len(unique),
                "failures": failures,
                "coverage": dict(Counter(f["coverage"] for f in payload["firms"])),
                "freshness": {
                    "fetched_today": sum(person.get("fetched_at", "")[:10] == utc_day for person in records),
                    "identified": sum(person.get("via") == "identified" for person in records),
                    "curl_cffi": sum(person.get("via") == "curl_cffi" for person in records),
                    "browser": sum(person.get("via") == "browser" for person in records),
                    "patchright": sum(person.get("via") == "patchright" for person in records),
                    "camoufox": sum(person.get("via") == "camoufox" for person in records),
                    "flaresolverr": sum(person.get("via") == "flaresolverr" for person in records),
                    "unblocker": sum(person.get("via") == "unblocker" for person in records),
                    "transports": dict(Counter(person.get("via") or "unknown" for person in records)),
                    "without_timestamp": sum(not person.get("fetched_at") for person in records),
                },
                "repository": repository,
                "run": os.getenv("GITHUB_RUN_ID", ""),
                "search_discovery": bool(providers()),
            }
            write_json(DATA / "refresh-status.json", status)
        # Back-end reports (never on the website): the change ledger, the audit, and firm sources.
        reports.append_ledger(ledger)
        reports.write_ledger_doc()
        # The audit and firm-sources pages use crawl numbers from the crawl cache, which
        # push-triggered runs do not restore; leave those pages as they are then.
        if any(Path(options.cache).glob("*.json")):
            reports.write_audit()
            sources_report.main()
        print(f"Ledger: {len(ledger)} new entries.")
    print(f"Review items: {len(unique)}. Crawl exceptions: {len(failures)}. Changes: {dict(events)}.")


if __name__ == "__main__":
    main()
