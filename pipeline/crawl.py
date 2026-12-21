import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from .common import CACHE, CONFIG, read_json, write_json
from .discover import FirmClient, discover, profile_key, unique_profiles
from .evasion import budget_for
from .extract import extract, is_profile

DAY = 86_400
CACHE_VERSION = 2


def filter_candidates():
    """Links found by the browser, quality, and zero-profile audits, grouped by firm."""
    result = {}
    for name in ("filter-candidates.txt", "quality-candidates.txt", "zero-profile-candidates.txt"):
        try:
            lines = (CONFIG / name).read_text(encoding="utf-8").splitlines()
        except FileNotFoundError:
            continue
        for line in lines:
            if line and not line.startswith("#") and "\t" in line:
                firm_id, url = line.split("\t", 1)
                result.setdefault(firm_id, []).append(url.strip())
    return result


def fetch_bio(client, url, firm, conditional=None):
    """Fetch a bio; when the firm's detail suffix page is missing, read the plain bio.

    Cooley serves the full bio at /people/<name>/in-depth, but for some people
    only /people/<name> exists and it carries the education section.
    """
    outcome = client.get(url, conditional)
    suffix = firm.get("bio_suffix")
    if outcome.status == 404 and suffix and url.rstrip("/").lower().endswith("/" + suffix):
        plain = url.rstrip("/")[: -len(suffix) - 1]
        fallback = client.get(plain, None)
        if fallback.status == 200:
            return fallback
    return outcome


def crawl_firm(firm, existing, seed_urls, options, model, search_key):
    now = int(time.time())
    day = datetime.now(timezone.utc).date().isoformat()
    utc_day = day
    path = Path(options.cache) / (firm["id"] + ".json")
    state = read_json(path, {})
    if state.get("version") != CACHE_VERSION:
        state = {"version": CACHE_VERSION, "pages": {}}
    pages = state["pages"]
    client = FirmClient(firm, budget_for(firm, getattr(options, "budget", 240)))
    # Recon every run: probe the live origin, classify the blocker, then warm up
    # the sticky session before any /people request (report sections 2 and 10).
    try:
        state["recon"] = client.recon(force=getattr(options, "recon", False))
        state["plan"] = client.plan
        write_json(Path(options.cache) / (firm["id"] + ".recon.json"), state["recon"])
        write_json(Path(options.cache) / (firm["id"] + ".plan.json"), state["plan"])
        client.warmup()
    except Exception as error:  # Recon must never stop a firm's crawl.
        state["recon"] = {"checked_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                          "detector": "unknown", "error": f"{type(error).__name__}: {error}"}
    via = Counter()
    originals = unique_profiles((record["bio"] for record in existing), firm)
    seeds = unique_profiles(seed_urls, firm)
    tracked = set(originals)
    for key, url in {**seeds, **originals}.items():
        pages.setdefault(key, {"url": url, "seen": now})
    for url in filter_candidates().get(firm["id"], []):
        key = profile_key(url)
        page = pages.setdefault(key, {"url": url, "first_seen": now})
        page["search"] = now
    if not options.known_only and (options.discover or now - state.get("indexed_at", 0) >= DAY):
        run_search = search_key and now - state.get("searched_at", 0) >= 7 * DAY
        run_filters = (getattr(options, "discover", False) or getattr(options, "force", False)
                       or now - state.get("filters_at", 0) >= 7 * DAY)
        found, prioritized, errors = discover(client, search_key, bool(run_search), run_filters)
        for key, url in {**found, **prioritized}.items():
            page = pages.setdefault(key, {"url": url, "first_seen": now})
            if state.get("indexed_at") and page.get("first_seen") == now:
                page["new_since_index"] = now
            page["seen"] = now
            if key in prioritized:
                page["search"] = now
            if date := getattr(client, "lastmods", {}).get(key):
                page["lastmod"] = date
        state["indexed_at"] = now
        state["discovery_errors"] = errors
        state["indexed_profiles"] = len(found)
        if run_search:
            state["searched_at"] = now
        if run_filters:
            state["filters_at"] = now

    for key, page in list(pages.items()):
        if key not in tracked and key not in seeds and now - page.get("seen", now) > 120 * DAY:
            del pages[key]

    ready = []
    recheck = {item for item in getattr(options, "recheck", "").split(",") if item}
    for key, page in pages.items():
        if recheck:
            if page.get("status") in recheck:
                ready.append((0, page.get("checked", 0), key))
            continue
        if options.known_only and key not in tracked and key not in seeds and not page.get("candidate"):
            continue
        chosen = (
            key in tracked or key in seeds or page.get("candidate") or page.get("search")
            or now - page.get("new_since_index", 0) < 7 * DAY
        )
        interval = 3 * DAY if chosen else 28 * DAY
        if page.get("status") in {"error", "gone", "unclear_degree", "unclear_title", "no_profile"}:
            interval = DAY
        if options.force or now - page.get("checked", 0) >= interval:
            priority = 0 if key in tracked else 1 if chosen else 2
            lastmod = page.get("lastmod", "")
            recency = int(lastmod.replace("-", "")) if lastmod else 0
            ready.append((priority, page.get("checked", 0), -recency, key))
    ready.sort()

    observations = {}
    transient = 0
    for _, _, _, key in ready[:options.per_firm]:
        if client.throttled or time.monotonic() >= client.deadline or transient >= 3:
            break
        page = pages[key]
        if page.get("status") == "verified" and not page.get("candidate"):
            page.pop("etag", None)
            page.pop("modified", None)
        outcome = fetch_bio(client, page["url"], firm, None if options.force or recheck else page)
        via[outcome.via or "identified"] += 1
        fetched_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        transient = transient + 1 if outcome.status in {0, 500, 502, 503, 504} else 0
        if outcome.status == 304:
            page["checked"] = now
            page["fetched_at"] = fetched_at
            if page.get("candidate"):
                page["candidate"].update({
                    "fetched_at": fetched_at, "http_status": 304,
                    "source_url": page["url"], "final_url": outcome.url,
                    "via": outcome.via or "identified",
                    "proxy_asn": (client.evasion.proxy or {}).get("label", ""),
                })
                page["verified_on"] = day
                if model.version and page.get("taxonomy_by") != model.version and model.enrich(page["candidate"]):
                    page["taxonomy_by"] = model.version
                observations[key] = {"status": "verified", "candidate": page["candidate"], "date": day}
            continue
        if outcome.status in {404, 410}:
            status = "gone"
        elif outcome.status != 200:
            status = "error"
        elif outcome.url.rstrip("/") != page["url"].rstrip("/") and not is_profile(outcome.url, firm):
            # Only a redirect away from the bio means it moved; trusted bio URLs
            # from a people sitemap need not match the URL patterns.
            status = "redirected"
        else:
            result, status = extract(outcome.body, outcome.url, firm)
            if result:
                prior = page.get("candidate") or {}
                if prior.get("practice_labels") == result["practice_labels"]:
                    result["practices"] = sorted(set(result["practices"]) | set(prior["practices"]))
                else:
                    page.pop("taxonomy_by", None)
                if model.version and page.get("taxonomy_by") != model.version and model.enrich(result):
                    page["taxonomy_by"] = model.version
                result.update({
                    "firm": firm["id"], "bio": outcome.url,
                    "fetched_at": fetched_at, "http_status": outcome.status,
                    "source_url": page["url"], "final_url": outcome.url,
                    "via": outcome.via or "identified",
                    "proxy_asn": (client.evasion.proxy or {}).get("label", ""),
                })
                page["candidate"] = result
                page["verified_on"] = day
                page["fetched_at"] = fetched_at
        page["checked"] = now
        page["status"] = status
        page["checked_on"] = day
        page["http"] = outcome.status
        if outcome.status == 200 and status != "redirected":
            page["etag"], page["modified"] = outcome.etag, outcome.modified
        else:
            page.pop("etag", None)
            page.pop("modified", None)
        if status not in {"verified", "error"}:
            page.pop("candidate", None)
        observations[key] = {"status": status, "date": day, "http": outcome.status,
                             "redirect": outcome.url if outcome.url != page["url"] else "",
                             "reason": outcome.issue}
        if status == "verified":
            observations[key]["candidate"] = page["candidate"]

    held = []
    for key, page in pages.items():
        if page.get("status") == "verified" and key not in observations and page.get("candidate"):
            observations[key] = {"status": "verified", "candidate": page["candidate"], "date": page["verified_on"]}
        if key in tracked and key not in observations and page.get("status") in {
            "gone", "redirected", "inactive_title", "no_profile", "no_school", "other_affiliation",
            "unclear_degree", "unclear_title",
        }:
            observations[key] = {
                "status": page["status"], "date": page["checked_on"], "http": page.get("http", 0),
            }
        if page.get("status") in {"unclear_degree", "unclear_title"}:
            held.append({"firm": firm["id"], "bio": page["url"], "reason": page["status"]})

    errors = state.get("discovery_errors", [])
    if transient >= 3:
        errors = [*errors, "repeated request errors"]
    if time.monotonic() >= client.deadline:
        errors = [*errors, "firm time budget reached"]
    indexed = state.get("indexed_profiles", 0)
    statuses = [page.get("status") for page in pages.values()]
    parsed = sum(status in {"verified", "no_school", "other_affiliation", "unclear_degree", "unclear_title"}
                 for status in statuses)
    if parsed and not errors and not client.throttled:
        status = "Discovery active"
    elif parsed:
        status = "Partial access"
    elif indexed and not client.throttled:
        status = "Profile parsing needs review" if any(statuses) else "Profiles queued"
    elif errors or client.throttled:
        status = "Source needs review"
    else:
        status = "Discovery needs review"
    state["summary"] = {
        "coverage": status, "discovered": len(pages), "parsed": parsed,
        "checked": sum(page.get("checked") == now for page in pages.values()),
        "issues": errors,
        "detector": (state.get("recon") or {}).get("detector", ""),
        "transports": dict(via),
        "fresh": sum(page.get("fetched_at", "")[:10] == utc_day for page in pages.values()),
    }
    write_json(path, state, compact=True)
    client.close()
    return observations, held, state["summary"]
