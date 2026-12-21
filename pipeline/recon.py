"""Recon and route every firm against its live origin.

This is the standalone version of the probe that the daily crawl performs
before fetching bios (docs/BYPASS_REPORT.md sections 2 and 5).  It writes
``<cache>/<firm>.recon.json`` and ``<cache>/<firm>.plan.json`` for inspection
and prints the per-firm routing table:

    python -m pipeline.recon
    python -m pipeline.recon --firm omm.com --firm fenwick.com

No bios are fetched, so this is cheap enough to run before a big crawl.
"""

import argparse
import json
from concurrent.futures import ThreadPoolExecutor, as_completed

from .common import CACHE, load_firms, site_host, write_json
from .discover import FirmClient
from .evasion import budget_for


def recon_firm(firm):
    client = FirmClient(firm, budget_for(firm, 120))
    try:
        data = client.recon(force=True)
        plan = client.plan
        write_json(CACHE / (firm["id"] + ".recon.json"), data)
        write_json(CACHE / (firm["id"] + ".plan.json"), plan)
        return firm, data, plan
    finally:
        client.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--firm", action="append", default=[], help="Firm ID or hostname, repeatable.")
    parser.add_argument("--workers", type=int, default=8)
    parser.add_argument("--json", action="store_true", help="Print machine-readable JSON.")
    args = parser.parse_args()

    firms = load_firms()
    selected = list(firms.values())
    if args.firm:
        hosts = {site_host(firm["url"]): key for key, firm in firms.items()}
        ids = {hosts.get(item.removeprefix("www."), item) for item in args.firm}
        selected = [firms[item] for item in ids if item in firms]
    rows = []
    with ThreadPoolExecutor(max_workers=max(1, args.workers)) as pool:
        jobs = {pool.submit(recon_firm, firm): firm for firm in selected}
        for future in as_completed(jobs):
            try:
                firm, data, plan = future.result()
            except Exception as error:
                firm = jobs[future]
                data = {"detector": "error", "error": f"{type(error).__name__}: {error}"}
                plan = {"transports": []}
            rows.append({
                "firm": firm["id"],
                "name": firm["name"],
                "detector": data.get("detector"),
                "transports": plan.get("transports", []),
                "fallbacks": plan.get("fallbacks", []),
                "proxy": plan.get("proxy", ""),
                "proxy_tier": plan.get("proxy_tier", ""),
            })
    rows.sort(key=lambda item: item["firm"])
    if args.json:
        print(json.dumps(rows, indent=2))
        return
    print(f"{'Firm':34} {'Detector':20} {'Route':60} Proxy")
    for row in rows:
        route = ",".join(row["transports"])
        if row.get("fallbacks"):
            route += " -> " + ",".join(row["fallbacks"])
        print(f"{row['firm'][:34]:34} {str(row['detector'])[:20]:20} "
              f"{route[:60]:60} {row['proxy'] or row['proxy_tier'] or '—'}")
    print(f"\nWrote {len(rows)} recon/plan pairs under {CACHE}.")


if __name__ == "__main__":
    main()
