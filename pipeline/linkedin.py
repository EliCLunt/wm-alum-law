"""Multi-account LinkedIn year lookups.

The daily crawl leaves people whose W&M degree has no graduation year in
``data/linkedin-queue.json``.  This module works that queue with several real
browser accounts, one sticky residential IP per account per day, batching all
lookups for a firm into one session to reduce Voyager throttling.

It writes the same log format as ``pipeline.linkedin_years``::

    {"bio": ..., "name": ..., "checked": "2026-12-14", "linkedin": url or null,
     "found": {"JD": 2015}, "evidence": "...", "reason": "..."}

and ``--apply`` turns those entries into catalog decisions.  Without
Patchright, or without a logged-in profile, the module still builds the queue
and is safe to run in CI (it exits cleanly).

Accounts are configured in the gitignored ``config/linkedin-accounts.json``::

    {"accounts": [{"id": "acct-1", "profile": ".wm-cache/profiles/linkedin-1",
                   "region": "US-VA", "daily_cap": 120}]}

Credentials and proxy URLs come only from environment variables:
``LINKEDIN_EMAIL_<ID>``, ``LINKEDIN_PASSWORD_<ID>``, ``LINKEDIN_PROXY_<ID>``
(or ``LINKEDIN_PROXY``).  Never put secrets in JSON or commit them.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import random
import re
import time
from dataclasses import dataclass
from datetime import date
from urllib.parse import quote_plus, urlsplit

from .catalog import display_degree
from .common import CACHE, CONFIG, DATA, load_firms, read_json, write_json
from .evasion import ProxyPool
from .linkedin_years import LOG as YEARS_LOG
from .linkedin_years import decisions_from_log, read_log as read_year_log
from .search import providers, web_results
from .search_years import parse_evidence

QUEUE = DATA / "linkedin-queue.json"
STATE = DATA / "linkedin-state.json"
ACCOUNTS = CONFIG / "linkedin-accounts.json"
HARD_CAP = 200
DEFAULT_CAP = 120


@dataclass
class Account:
    id: str
    profile: str = ""
    proxy: str = ""
    region: str = ""
    daily_cap: int = DEFAULT_CAP
    enabled: bool = True


def _queue_needs_year(person):
    return any(degree.get("year") is None for degree in person.get("degrees", []))


def build_queue(limit=0, refresh_days=30):
    """Write the residue of people with a missing year to the LinkedIn queue."""
    catalog = read_json(DATA / "catalog.json", {"people": {}})
    previous = {}
    for entry in read_year_log():
        if entry.get("bio"):
            previous[entry["bio"]] = entry
    today = date.today()
    people = []
    for person_id, person in catalog.get("people", {}).items():
        if not _queue_needs_year(person):
            continue
        prior = previous.get(person["bio"])
        if prior:
            try:
                age = (today - date.fromisoformat(prior.get("checked", "1970-01-01"))).days
            except ValueError:
                age = 10_000
            if age < refresh_days:
                continue
        people.append({
            "id": person_id,
            "firm": person["firm"],
            "name": person["name"],
            "title": person.get("title", ""),
            "bio": person["bio"],
            "missing": sorted({display_degree(item["degree"]) for item in person["degrees"]
                               if item.get("year") is None}),
            "state": "queued",
        })
    people.sort(key=lambda item: (item["firm"], item["name"]))
    if limit:
        people = people[:limit]
    write_json(QUEUE, {"generated": today.isoformat(), "people": people})
    return people


def load_accounts():
    """Return the configured account pool, or a single default account."""
    raw = os.getenv("LINKEDIN_ACCOUNTS", "").strip()
    data = None
    if raw:
        try:
            data = json.loads(raw)
        except ValueError:
            data = None
    if data is None:
        data = read_json(ACCOUNTS, {})
    if isinstance(data, dict):
        data = data.get("accounts", [])
    accounts = []
    for index, item in enumerate(data or []):
        if isinstance(item, str):
            item = {"id": item}
        account_id = str(item.get("id") or f"account-{index + 1}")
        cap = min(HARD_CAP, int(item.get("daily_cap", os.getenv("LINKEDIN_DAILY_CAP", DEFAULT_CAP))))
        proxy_key = account_id.upper().replace("-", "_")
        proxy = os.getenv(f"LINKEDIN_PROXY_{proxy_key}") or os.getenv("LINKEDIN_PROXY", "")
        profile = item.get("profile") or str(CACHE / "profiles" / f"linkedin-{account_id}")
        accounts.append(Account(account_id, profile, proxy, item.get("region", ""), cap,
                                bool(item.get("enabled", True))))
    if not accounts:
        accounts = [Account("default", str(CACHE / "profiles" / "linkedin-default"),
                            os.getenv("LINKEDIN_PROXY", ""), "", DEFAULT_CAP)]
    return [account for account in accounts if account.enabled]


def _assign_proxies(accounts):
    """Fill blank proxies from the shared pool, one sticky IP per account/day."""
    pool = ProxyPool()
    for account in accounts:
        if not account.proxy and pool:
            chosen = pool.for_firm(f"linkedin-{account.id}", "residential")
            account.proxy = (chosen or {}).get("url", "")
    return accounts


def load_state():
    today = date.today().isoformat()
    state = read_json(STATE, {}) or {}
    if state.get("date") != today:
        state = {"date": today, "accounts": {}, "ips": {}}
    state.setdefault("accounts", {})
    state.setdefault("ips", {})
    return state


def save_state(state):
    write_json(STATE, state)


def account_slot(account, state, ip):
    """Reserve one profile view, enforcing daily caps and one IP per account/day."""
    record = state["accounts"].setdefault(account.id, {"views": 0, "checkpoint": False})
    if record.get("checkpoint"):
        return None
    if record.get("views", 0) >= min(account.daily_cap, HARD_CAP):
        return None
    if ip and state["ips"].get(ip) not in (None, account.id):
        return None
    record["views"] = record.get("views", 0) + 1
    record["last_ip"] = ip
    record["last_used"] = date.today().isoformat()
    if ip:
        state["ips"][ip] = account.id
    return record


def account_available(account, state, ip):
    record = state["accounts"].setdefault(account.id, {"views": 0, "checkpoint": False})
    if record.get("checkpoint") or record.get("views", 0) >= min(account.daily_cap, HARD_CAP):
        return False
    if ip and state["ips"].get(ip) not in (None, account.id):
        return False
    return True


def ip_label(account):
    if not account.proxy:
        return "direct"
    parts = urlsplit(account.proxy)
    return parts.hostname or account.proxy


def _login(page, account):
    email = os.getenv(f"LINKEDIN_EMAIL_{account.id.upper().replace('-', '_')}", "").strip()
    password = os.getenv(f"LINKEDIN_PASSWORD_{account.id.upper().replace('-', '_')}", "").strip()
    if not email or not password:
        return False
    try:
        page.goto("https://www.linkedin.com/login", wait_until="domcontentloaded", timeout=45_000)
        page.fill("#username", email)
        page.fill("#password", password)
        page.click("button[type=submit]")
        page.wait_for_timeout(3500)
        return "/login" not in page.url and "authwall" not in page.url
    except Exception:
        return False


class LinkedInSession:
    """A persistent Patchright profile for one account."""

    def __init__(self, account, headless=True):
        self.account = account
        self.headless = headless
        self._playwright = None
        self._context = None
        self._page = None

    def __enter__(self):
        from patchright.sync_api import sync_playwright

        self._playwright = sync_playwright().start()
        kwargs = dict(
            user_data_dir=self.account.profile,
            channel=os.getenv("WM_CHROME_CHANNEL", "chrome"),
            headless=self.headless,
            viewport={"width": 1366 + (abs(hash(self.account.id)) % 180), "height": 768},
            locale="en-US",
            timezone_id="America/New_York",
        )
        if self.account.proxy:
            kwargs["proxy"] = {"server": self.account.proxy}
        try:
            self._context = self._playwright.chromium.launch_persistent_context(**kwargs)
        except Exception:
            kwargs.pop("channel", None)
            self._context = self._playwright.chromium.launch_persistent_context(**kwargs)
        self._page = self._context.pages[0] if self._context.pages else self._context.new_page()
        return self

    def __exit__(self, *exc):
        try:
            if self._context:
                self._context.close()
            if self._playwright:
                self._playwright.stop()
        except Exception:
            pass

    def logged_in(self):
        try:
            self._page.goto("https://www.linkedin.com/feed/", wait_until="domcontentloaded", timeout=45_000)
            self._page.wait_for_timeout(1500)
            if any(marker in self._page.url for marker in ("/login", "authwall", "checkpoint")):
                return _login(self._page, self.account) and not any(
                    marker in self._page.url for marker in ("/login", "authwall", "checkpoint"))
            return True
        except Exception:
            return False

    def find_profile(self, person, firm_name):
        if providers():
            for result in web_results(f'site:linkedin.com/in "{person["name"]}" "{firm_name}"', 5):
                url = result.get("url", "")
                if "linkedin.com/in/" in url:
                    return url.split("?", 1)[0]
        query = quote_plus(f'{person["name"]} {firm_name}')
        self._page.goto(f"https://www.linkedin.com/search/results/people/?keywords={query}",
                        wait_until="domcontentloaded", timeout=45_000)
        self._page.wait_for_timeout(2000)
        candidates = self._page.eval_on_selector_all(
            "a[href*='/in/']",
            "els => els.map(e => [e.href.split('?')[0], e.innerText || ''])",
        )
        last = person["name"].split()[-1].casefold()
        for url, text in candidates:
            if last in (text or "").casefold():
                return url
        return candidates[0][0] if candidates else ""

    def lookup(self, person, firm_name):
        url = self.find_profile(person, firm_name)
        if not url:
            return {"linkedin": None, "found": {}, "evidence": "", "reason": "no profile result"}
        self._page.goto(url, wait_until="domcontentloaded", timeout=45_000)
        self._page.wait_for_timeout(1800)
        for selector in (
            "button:has-text('Show all education')",
            "button:has-text('Show all')",
            "section:has(#education) button",
        ):
            try:
                self._page.locator(selector).first.click(timeout=1200)
                break
            except Exception:
                continue
        text = ""
        for selector in ("main", "body"):
            try:
                text = self._page.inner_text(selector)
                break
            except Exception:
                continue
        found = parse_evidence(text)
        evidence = ""
        if found:
            compact = re.sub(r"\s+", " ", text)
            index = compact.casefold().find("william")
            evidence = compact[max(0, index - 120):index + 260].strip()
        checkpoint = any(marker in self._page.url for marker in ("/checkpoint", "authwall", "/login")) \
            or "security verification" in text.casefold() or "unusual activity" in text.casefold()
        return {"linkedin": url, "found": found, "evidence": evidence,
                "reason": "checkpoint" if checkpoint else ("found" if found else "no W&M year")}


def _append_log(entry):
    existing = {item["bio"]: item for item in read_year_log() if item.get("bio")}
    existing[entry["bio"]] = entry
    YEARS_LOG.write_text("\n".join(json.dumps(item, ensure_ascii=False) for item in existing.values()) + "\n",
                         encoding="utf-8")


def run(limit=0, firms=(), dry_run=False, apply=False, headless=True, refresh_days=30):
    queue = read_json(QUEUE, {})
    people = (queue.get("people") if isinstance(queue, dict) else queue) or []
    if not people or (isinstance(queue, dict) and queue.get("generated") != date.today().isoformat()):
        people = build_queue(limit=limit, refresh_days=refresh_days)
    if firms:
        people = [person for person in people if person["firm"] in firms]
    if limit:
        people = people[:limit]
    accounts = _assign_proxies(load_accounts())
    if not accounts:
        print("No LinkedIn accounts configured.")
        return 0
    if importlib.util.find_spec("patchright") is None:
        print(f"Queued {len(people)} people. Install patchright to run the browser automation.")
        return 0
    state = load_state()
    done = 0
    by_firm = {}
    for person in people:
        by_firm.setdefault(person["firm"], []).append(person)
    firms = load_firms()
    for firm_id, batch in by_firm.items():
        if limit and done >= limit:
            break
        order = list(accounts)
        random.Random(f"{date.today().isoformat()}|{firm_id}").shuffle(order)
        for account in order:
            ip = ip_label(account)
            if not account_available(account, state, ip):
                continue
            try:
                with LinkedInSession(account, headless=headless) as session:
                    if not session.logged_in():
                        print(f"{account.id}: not signed in; skipping.")
                        continue
                    firm_name = firms.get(firm_id, {}).get("name", firm_id)
                    for person in batch:
                        if limit and done >= limit:
                            break
                        slot = account_slot(account, state, ip)
                        if slot is None:
                            break
                        result = session.lookup(person, firm_name)
                        entry = {
                            "bio": person["bio"], "name": person["name"], "firm": person["firm"],
                            "checked": date.today().isoformat(), "linkedin": result.get("linkedin"),
                            "found": result.get("found") or {}, "evidence": result.get("evidence", ""),
                            "reason": result.get("reason", ""),
                        }
                        done += 1
                        print(f"{person['name']}: {entry['found'] or entry['reason']}")
                        if not dry_run:
                            _append_log(entry)
                        if result.get("reason") == "checkpoint":
                            slot["checkpoint"] = True
                            break
                        time.sleep(random.uniform(2.0, 6.0))
                break  # one account per firm batch, for Voyager search throttling
            except Exception as error:
                print(f"{account.id}: {type(error).__name__}: {error}")
            finally:
                save_state(state)
    save_state(state)
    if apply and not dry_run:
        catalog = read_json(DATA / "catalog.json", {"people": {}})
        decisions = read_json(DATA / "decisions.json", [])
        added = decisions_from_log(read_year_log(), catalog["people"], {item["id"] for item in decisions})
        if added:
            write_json(DATA / "decisions.json", decisions + added)
        print(f"Added {len(added)} year decisions.")
    print(f"Looked up {done} people across {len(accounts)} account(s).")
    return done


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build-queue", action="store_true", help="Only rebuild data/linkedin-queue.json.")
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--firm", action="append", default=[])
    parser.add_argument("--refresh-days", type=int, default=30)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--apply", action="store_true", help="Append year decisions to data/decisions.json.")
    parser.add_argument("--headful", action="store_true", help="Run a visible browser (recommended on a desktop).")
    args = parser.parse_args()
    if args.build_queue:
        people = build_queue(limit=args.limit, refresh_days=args.refresh_days)
        print(f"Queued {len(people)} people in {QUEUE}.")
        return 0
    return run(args.limit, args.firm, args.dry_run, args.apply, not args.headful, args.refresh_days)


if __name__ == "__main__":
    raise SystemExit(main())
