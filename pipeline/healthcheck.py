"""Daily health check for the published directory.

Run with ``python -m pipeline.healthcheck``.  The check verifies the refresh
heartbeat, the public data schema, live deployment consistency, aggregate
trends, and per-firm coverage/profile transitions against the previous commit.
It emails immediately on ALERT and sends a monthly OK digest on the 1st only
when every check in the previous month succeeded; healthy daily runs send no
email. Any error also gives the workflow a failing exit code so GitHub can
notify the repository owner.
"""

from __future__ import annotations

import argparse
import json
import os
import smtplib
import ssl
import subprocess
import sys
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from email.message import EmailMessage
from pathlib import Path
from urllib.error import URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parent.parent
STATUS = ROOT / "data" / "refresh-status.json"
PUBLIC = ROOT / "site" / "data" / "directory.json"
CATALOG = ROOT / "data" / "catalog.json"
LIVE_URL = "https://wmbiglaw.com/"
PROVENANCE_FIELDS = ("fetched_at", "source_url", "http_status", "final_url", "via", "proxy_asn")
PUBLIC_KEYS = {"version", "updated", "seniorities", "practices", "metros", "firms", "people"}
PROFILE_KEYS = {"name", "firm", "bio", "title", "seniority", "offices", "practices", "degrees"}
COVERAGE_SEVERITY = {
    "Discovery active": 0, "Profiles queued": 1, "Profile parsing needs review": 1,
    "Partial access": 2, "Source needs review": 3, "Discovery needs review": 3,
}
WORKFLOW_FILE = "healthcheck.yml"


def read_json(path, default=None):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError, OSError):
        return default


def parse_date(value):
    try:
        return date.fromisoformat(str(value)[:10])
    except (TypeError, ValueError):
        return None


def zero_profile_summary(directory, catalog):
    """Classify firms with zero published profiles by how much of their roster was parsed."""
    coverage = (catalog or {}).get("coverage") or {}
    rows = []
    for firm in (directory or {}).get("firms", []):
        if firm.get("profiles", 0):
            continue
        raw = coverage.get(firm["id"])
        detail = raw if isinstance(raw, dict) else {}
        discovered = int(detail.get("discovered") or 0)
        parsed = int(detail.get("parsed") or 0)
        ratio = parsed / discovered if discovered else 0.0
        issues = detail.get("issues") or []
        if firm.get("coverage") == "Partial access" or issues:
            kind = "partial_access"
        elif ratio >= 0.9:
            kind = "parsed_mostly_no_match"
        else:
            kind = "unparsed_gap"
        rows.append({
            "id": firm["id"], "name": firm["name"], "coverage": firm.get("coverage", ""),
            "discovered": discovered, "parsed": parsed, "ratio": round(ratio, 2),
            "issues": issues, "kind": kind,
        })
    counts = Counter(row["kind"] for row in rows)
    return {
        "total": len(rows),
        "counts": dict(counts),
        "gaps": [row for row in rows if row["kind"] == "unparsed_gap"],
        "partial": [row for row in rows if row["kind"] == "partial_access"],
        "parsed_mostly": [row for row in rows if row["kind"] == "parsed_mostly_no_match"],
    }


def coverage_snapshot(catalog):
    raw = (catalog or {}).get("coverage") or {}
    result = {}
    for firm_id, value in raw.items():
        if isinstance(value, dict):
            result[firm_id] = {
                "coverage": value.get("coverage", ""),
                "discovered": int(value.get("discovered") or 0),
                "parsed": int(value.get("parsed") or 0),
                "issues": list(value.get("issues") or []),
            }
    return result


def firm_profile_counts(directory=None, catalog=None):
    if isinstance(directory, dict) and directory.get("firms"):
        return {firm["id"]: int(firm.get("profiles") or 0) for firm in directory["firms"]}
    counts = Counter()
    for person in (catalog or {}).get("people", {}).values():
        counts[person.get("firm", "")] += 1
    return dict(counts)


def evaluate(status, directory, catalog=None, previous=None, now=None,
             previous_catalog=None, previous_directory=None,
             min_profiles=1500, min_firms_with_profiles=180, max_age_hours=36):
    """Return a report dict.  ``issues`` cause a failing exit code; ``warnings`` do not."""
    now = now or datetime.now(timezone.utc)
    issues, warnings = [], []

    def problem(code, message):
        issues.append({"code": code, "message": message})

    def warn(code, message):
        warnings.append({"code": code, "message": message})

    if not isinstance(status, dict):
        problem("status_missing", "data/refresh-status.json is missing or unreadable")
        status = {}
    if not isinstance(directory, dict):
        problem("directory_missing", "site/data/directory.json is missing or unreadable")
        directory = {}

    # Heartbeat freshness.
    refreshed = parse_date(status.get("refreshed"))
    if not refreshed:
        problem("refreshed_invalid", "refresh-status.json has no valid 'refreshed' date")
    else:
        age = now - datetime(refreshed.year, refreshed.month, refreshed.day, tzinfo=timezone.utc)
        if age > timedelta(hours=max_age_hours):
            problem("refresh_stale", f"Last refresh date is {refreshed}; exceeded {max_age_hours}h")
    failures = status.get("failures") or []
    if failures:
        names = ", ".join(str(item.get("firm", "?")) for item in failures[:10])
        problem("crawl_failures", f"{len(failures)} firm failure(s) recorded: {names}")

    # Public schema and telemetry allowlist.
    extra_keys = sorted(set(directory) - PUBLIC_KEYS) if directory else []
    if extra_keys:
        problem("public_schema", "Unexpected public top-level key(s): " + ", ".join(extra_keys))
    missing_keys = sorted(PUBLIC_KEYS - set(directory)) if directory else []
    if missing_keys:
        problem("public_schema", "Missing public top-level key(s): " + ", ".join(missing_keys))

    people = directory.get("people") or []
    firms = directory.get("firms") or []
    leaked = sorted({key for person in people for key in PROVENANCE_FIELDS if key in person})
    if leaked:
        problem("public_telemetry", "Public profiles expose provenance field(s): " + ", ".join(leaked))
    bad_profiles = [p.get("name", "?") for p in people[:] if not PROFILE_KEYS.issubset(p)]
    if bad_profiles:
        problem("profile_schema", f"{len(bad_profiles)} profile(s) missing required fields, e.g. {bad_profiles[0]}")

    # Counts and aggregation reconciliation.
    status_profiles = status.get("profiles")
    if status_profiles is not None and status_profiles != len(people):
        problem("profile_count", f"Heartbeat profiles ({status_profiles}) != directory people ({len(people)})")
    firm_sum = sum(int(firm.get("profiles") or 0) for firm in firms)
    if firm_sum != len(people):
        problem("firm_sum", f"Sum of firm profile counts ({firm_sum}) != directory people ({len(people)})")
    firm_ids = {firm.get("id") for firm in firms}
    orphans = [person.get("name", "?") for person in people if person.get("firm") not in firm_ids]
    if orphans:
        problem("orphan_profiles", f"{len(orphans)} profile(s) reference unknown firm IDs")
    with_profiles = sum(1 for firm in firms if firm.get("profiles", 0) > 0)
    if status.get("firms_with_profiles") not in (None, with_profiles):
        problem("firm_coverage_count",
                f"Heartbeat firms_with_profiles ({status.get('firms_with_profiles')}) != directory ({with_profiles})")
    if len(people) < min_profiles:
        problem("profile_floor", f"Published profiles ({len(people)}) below floor ({min_profiles})")
    if with_profiles < min_firms_with_profiles:
        problem("firm_floor", f"Firms with profiles ({with_profiles}) below floor ({min_firms_with_profiles})")

    updated = parse_date(directory.get("updated"))
    if not updated:
        problem("updated_invalid", "Public directory has no valid 'updated' date")
    elif (now.date() - updated).days > 14:
        warn("updated_old", f"Public directory 'updated' date is {updated} ({(now.date() - updated).days} days old)")

    # Trend checks against the previous refresh-status.
    deltas = {}
    if isinstance(previous, dict) and previous:
        prev_profiles = previous.get("profiles")
        if isinstance(prev_profiles, int):
            deltas["profiles"] = len(people) - prev_profiles
            if prev_profiles >= min_profiles and len(people) < prev_profiles * 0.98:
                problem("profile_drop", f"Profiles fell {prev_profiles} -> {len(people)} since previous refresh")
        prev_firms = previous.get("firms_with_profiles")
        if isinstance(prev_firms, int):
            deltas["firms_with_profiles"] = with_profiles - prev_firms
            if prev_firms >= min_firms_with_profiles and with_profiles < prev_firms - 3:
                problem("firm_drop", f"Firms with profiles fell {prev_firms} -> {with_profiles} since previous refresh")
        prev_review = previous.get("review_items")
        if isinstance(prev_review, int):
            deltas["review_items"] = int(status.get("review_items") or 0) - prev_review
            cur_review = int(status.get("review_items") or 0)
            if cur_review > 150 or (prev_review > 0 and cur_review > prev_review * 1.5 and cur_review - prev_review > 20):
                problem("review_spike", f"Review queue rose {prev_review} -> {cur_review} since previous refresh")
        prev_cov = previous.get("coverage") or {}
        cur_cov = status.get("coverage") or {}
        prev_active = int(prev_cov.get("Discovery active") or 0)
        cur_active = int(cur_cov.get("Discovery active") or 0)
        if prev_active:
            deltas["discovery_active"] = cur_active - prev_active
            if cur_active < prev_active - max(10, int(prev_active * 0.1)):
                problem("coverage_drop", f"Discovery-active firms fell {prev_active} -> {cur_active} since previous refresh")
        prev_review_sources = int(prev_cov.get("Source needs review") or 0)
        cur_review_sources = int(cur_cov.get("Source needs review") or 0)
        if prev_review_sources or cur_review_sources:
            deltas["source_needs_review"] = cur_review_sources - prev_review_sources
            if cur_review_sources > prev_review_sources + 10 or cur_review_sources > 30:
                problem("blocked_spike", f"Firms needing source review rose {prev_review_sources} -> {cur_review_sources}")

    # Per-firm transitions against the previous committed catalog/directory.
    firm_changes = {"coverage_worse": [], "coverage_improved": [], "profile_drops": []}
    prev_cov = coverage_snapshot(previous_catalog)
    cur_cov = coverage_snapshot(catalog)
    names = {firm.get("id"): firm.get("name", firm.get("id")) for firm in firms}
    if prev_cov and cur_cov:
        for firm_id, current in cur_cov.items():
            before = prev_cov.get(firm_id)
            if not before:
                continue
            name = names.get(firm_id, firm_id)
            old_label, new_label = before["coverage"], current["coverage"]
            old_rank = COVERAGE_SEVERITY.get(old_label, 1)
            new_rank = COVERAGE_SEVERITY.get(new_label, 1)
            new_issues = [item for item in current["issues"] if item not in before["issues"]]
            if new_rank > old_rank:
                detail = f"{name}: {old_label} -> {new_label}"
                if new_issues:
                    detail += " (" + ", ".join(new_issues[:3]) + ")"
                firm_changes["coverage_worse"].append(detail)
                problem("coverage_regression", detail)
            elif new_rank < old_rank:
                firm_changes["coverage_improved"].append(f"{name}: {old_label} -> {new_label}")
            elif new_issues:
                detail = f"{name}: new crawl issue(s): " + ", ".join(new_issues[:3])
                firm_changes["coverage_worse"].append(detail)
                problem("new_crawl_issue", detail)
            if before["discovered"] >= 20:
                old_ratio = before["parsed"] / before["discovered"]
                new_ratio = current["parsed"] / current["discovered"] if current["discovered"] else 0
                if old_ratio - new_ratio >= 0.10:
                    detail = (f"{name}: parsed coverage fell {int(old_ratio * 100)}% -> "
                              f"{int(new_ratio * 100)}% ({before['parsed']}/{before['discovered']} -> "
                              f"{current['parsed']}/{current['discovered']})")
                    firm_changes["coverage_worse"].append(detail)
                    problem("parse_ratio_drop", detail)

    old_counts = firm_profile_counts(previous_directory, previous_catalog if previous_catalog else None)
    new_counts = firm_profile_counts(directory)
    if old_counts and previous_directory is not None:
        for firm_id, before_count in old_counts.items():
            after_count = new_counts.get(firm_id)
            if after_count is None:
                continue
            if before_count > 0 and after_count == 0:
                detail = f"{names.get(firm_id, firm_id)}: profiles {before_count} -> 0"
                firm_changes["profile_drops"].append(detail)
                problem("firm_zeroed", detail)
            elif before_count >= 5 and after_count < before_count * 0.85 and before_count - after_count >= 2:
                detail = f"{names.get(firm_id, firm_id)}: profiles {before_count} -> {after_count}"
                firm_changes["profile_drops"].append(detail)
                problem("firm_profile_drop", detail)

    zero = zero_profile_summary(directory, catalog)
    if zero["counts"].get("unparsed_gap"):
        warn("zero_profile_gaps",
             f"{zero['counts']['unparsed_gap']} zero-profile firm(s) have large unparsed gaps: "
             + ", ".join(f"{row['name']} ({int(row['ratio'] * 100)}%)" for row in zero["gaps"]))
    if zero["counts"].get("partial_access"):
        warn("zero_profile_partial",
             f"{zero['counts']['partial_access']} zero-profile firm(s) are Partial access or have crawl issues")
    stale_cutoff = now.date() - timedelta(days=60)
    stale = [p for p in people if (parse_date(p.get("verified")) or date.min) < stale_cutoff]
    if stale:
        warn("stale_profiles", f"{len(stale)} profile(s) have not been verified in 60 days")

    return {
        "ok": not issues,
        "issues": issues,
        "warnings": warnings,
        "metrics": {
            "refreshed": status.get("refreshed"),
            "updated": directory.get("updated"),
            "profiles": len(people),
            "firms": len(firms),
            "firms_with_profiles": with_profiles,
            "review_items": status.get("review_items"),
            "coverage": status.get("coverage") or {},
            "coverage_actual": dict(Counter(firm.get("coverage", "") for firm in firms)),
            "deltas": deltas,
            "oldest_verified": min((p.get("verified") for p in people if p.get("verified")), default=None),
        },
        "firm_changes": firm_changes,
        "zero_profiles": zero,
    }


def fetch_live(base_url, timeout=25):
    base = base_url.rstrip("/")
    request = Request(base + "/", headers={"User-Agent": "wmbiglaw-healthcheck/1.0"})
    with urlopen(request, timeout=timeout) as response:
        home = response.read(250_000).decode("utf-8", errors="replace")
        home_status = response.status
    request = Request(base + "/data/directory.json", headers={"User-Agent": "wmbiglaw-healthcheck/1.0"})
    with urlopen(request, timeout=timeout) as response:
        live = json.loads(response.read().decode("utf-8"))
        data_status = response.status
    return {"home_status": home_status, "data_status": data_status, "home": home, "directory": live}


def check_live(live_result, directory):
    issues = []
    if live_result.get("home_status") != 200 or "William &amp; Mary" not in live_result.get("home", ""):
        issues.append({"code": "live_home", "message": "Live home page is not returning the expected HTML"})
    if live_result.get("data_status") != 200:
        issues.append({"code": "live_data", "message": f"Live directory returned HTTP {live_result.get('data_status')}"})
    live = live_result.get("directory") or {}
    if not isinstance(live, dict):
        issues.append({"code": "live_json", "message": "Live directory JSON is not an object"})
        return issues
    live_people = live.get("people") or []
    local_people = directory.get("people") or []
    if len(live_people) != len(local_people):
        issues.append({"code": "live_count",
                       "message": f"Live directory has {len(live_people)} profiles; repo has {len(local_people)}"})
    if live.get("updated") != directory.get("updated"):
        issues.append({"code": "live_updated",
                       "message": f"Live updated date ({live.get('updated')}) != repo ({directory.get('updated')})"})
    leaked = sorted({key for person in live_people for key in PROVENANCE_FIELDS if key in person})
    if leaked:
        issues.append({"code": "live_telemetry", "message": "Live profiles expose: " + ", ".join(leaked)})
    return issues


def render_email(report, live_checked=True, kind="alert", monthly_runs=None):
    metrics = report["metrics"]
    cov = metrics["coverage"]
    zero = report["zero_profiles"]
    changes = report.get("firm_changes") or {}
    lines = []
    labels = {
        "alert": ("ALERT", "wmbiglaw.com health check: ALERT"),
        "monthly": ("Monthly health OK", "wmbiglaw.com monthly health check: OK"),
        "test": ("Test — Health OK", "wmbiglaw.com health check: TEST (OK)"),
        "ok": ("OK", "wmbiglaw.com health check: OK"),
    }
    label, heading = labels.get(kind, labels["alert"])
    lines.append(heading)
    lines.append(f"Generated: {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}")
    if kind == "monthly" and monthly_runs:
        lines.append(f"Previous month: {monthly_runs['successful']}/{monthly_runs['total']} health-check runs succeeded.")
    lines.append("")
    lines.append(f"Refresh heartbeat: {metrics.get('refreshed')}")
    lines.append(f"Public directory: {metrics.get('profiles')} profiles across {metrics.get('firms')} firms "
                 f"({metrics.get('firms_with_profiles')} with profiles), updated {metrics.get('updated')}")
    if metrics.get("review_items") is not None:
        lines.append(f"Review queue: {metrics.get('review_items')} item(s)")
    lines.append(f"Coverage: Discovery active {cov.get('Discovery active', 0)}, "
                 f"Partial access {cov.get('Partial access', 0)}, "
                 f"Source needs review {cov.get('Source needs review', 0)}")
    if metrics.get("oldest_verified"):
        lines.append(f"Oldest profile verification date: {metrics['oldest_verified']}")
    if metrics.get("deltas"):
        lines.append("Changes since previous refresh: " + ", ".join(
            f"{key} {value:+d}" for key, value in metrics["deltas"].items()))
    lines.append("")
    if report["issues"]:
        lines.append("ISSUES (need attention):")
        lines.extend(f"- [{item['code']}] {item['message']}" for item in report["issues"])
    else:
        lines.append("Issues: none")
    if changes.get("coverage_worse") or changes.get("profile_drops"):
        lines.append("")
        lines.append("PER-FIRM REGRESSIONS:")
        lines.extend(f"- {item}" for item in (changes.get("coverage_worse") or [])[:25])
        lines.extend(f"- {item}" for item in (changes.get("profile_drops") or [])[:25])
    if changes.get("coverage_improved"):
        lines.append("")
        lines.append("RECOVERED / IMPROVED:")
        lines.extend(f"- {item}" for item in changes["coverage_improved"][:20])
    if report["warnings"]:
        lines.append("")
        lines.append("WATCHLIST (not failing):")
        lines.extend(f"- [{item['code']}] {item['message']}" for item in report["warnings"])
    if zero.get("total") is not None:
        counts = zero.get("counts") or {}
        lines.append("")
        lines.append(f"Zero-profile firms ({zero.get('total', 0)} total): "
                     f"{counts.get('parsed_mostly_no_match', 0)} parsed with no W&M match, "
                     f"{counts.get('unparsed_gap', 0)} with unparsed gaps, "
                     f"{counts.get('partial_access', 0)} partial/with issues.")
        for row in zero.get("gaps", []):
            lines.append(f"  - gap: {row['name']} — parsed {row['parsed']}/{row['discovered']} ({int(row['ratio'] * 100)}%)")
        for row in zero.get("partial", [])[:10]:
            lines.append(f"  - partial: {row['name']} — {', '.join(row['issues']) or row['coverage']}")
    if live_checked:
        lines.append("")
        lines.append("Live site checked: yes")
    lines.append("")
    lines.append("This email is sent only for alerts or the monthly all-clear. A green check means the pipeline and "
                 "deployment are healthy, not that every profile is accurate. Use the monthly quality report and "
                 "manual spot checks for truth.")
    subject = f"[wmbiglaw] {label} — {metrics.get('profiles')} profiles, updated {metrics.get('updated')}"
    return subject, "\n".join(lines) + "\n"


def send_email(subject, body):
    host = os.getenv("SMTP_HOST", "").strip()
    to = [item.strip() for item in os.getenv("ALERT_TO", "").replace(";", ",").split(",") if item.strip()]
    if not host or not to:
        print("Email skipped: set SMTP_HOST and ALERT_TO secrets to enable health alert emails.", file=sys.stderr)
        return False
    port = int(os.getenv("SMTP_PORT", "587"))
    username = os.getenv("SMTP_USERNAME", "").strip()
    password = os.getenv("SMTP_PASSWORD", "")
    sender = os.getenv("ALERT_FROM", "").strip() or username or "wmbiglaw-healthcheck@localhost"
    message = EmailMessage()
    message["Subject"] = subject
    message["From"] = sender
    message["To"] = ", ".join(to)
    message.set_content(body)
    context = ssl.create_default_context()
    use_ssl = port == 465 or os.getenv("SMTP_SSL", "").lower() in {"1", "true", "yes"}
    if use_ssl:
        with smtplib.SMTP_SSL(host, port, timeout=30, context=context) as smtp:
            if username:
                smtp.login(username, password)
            smtp.send_message(message)
    else:
        with smtplib.SMTP(host, port, timeout=30) as smtp:
            smtp.ehlo()
            if smtp.has_extn("starttls"):
                smtp.starttls(context=context)
                smtp.ehlo()
            elif username and os.getenv("SMTP_ALLOW_INSECURE", "").lower() not in {"1", "true", "yes"}:
                raise RuntimeError("SMTP server does not advertise STARTTLS; refusing to send credentials in clear text")
            if username:
                smtp.login(username, password)
            smtp.send_message(message)
    print(f"Health email sent to {len(to)} recipient(s).")
    return True


def previous_file(relative, root=ROOT, head_only=False, now=None, max_head_age_hours=24):
    """Return a JSON file from the previous commit that changed it, if available.

    With ``head_only`` the diff is only returned when HEAD itself changed the
    file within the last ``max_head_age_hours``. That prevents both a manual run
    after a code push and a day with no new data commit from re-alerting the
    same old transition against an older snapshot.
    """
    try:
        commits = subprocess.check_output(
            ["git", "log", "--format=%H", "-n", "4", "--", relative],
            cwd=root, text=True, stderr=subprocess.DEVNULL,
        ).split()
        if len(commits) < 2:
            return None
        if head_only:
            head = subprocess.check_output(
                ["git", "rev-parse", "HEAD"], cwd=root, text=True, stderr=subprocess.DEVNULL,
            ).strip()
            if commits[0] != head:
                return None
            stamp = int(subprocess.check_output(
                ["git", "show", "-s", "--format=%ct", head], cwd=root, text=True, stderr=subprocess.DEVNULL,
            ).strip())
            current = (now or datetime.now(timezone.utc)).timestamp()
            if current - stamp > max_head_age_hours * 3600:
                return None
        raw = subprocess.check_output(
            ["git", "show", f"{commits[1]}:{relative}"],
            cwd=root, text=True, stderr=subprocess.DEVNULL,
        )
        return json.loads(raw)
    except (OSError, subprocess.SubprocessError, ValueError):
        return None


def previous_status(root=ROOT):
    return previous_file("data/refresh-status.json", root)


def previous_month_window(now):
    first_this_month = now.date().replace(day=1)
    last_previous = first_this_month - timedelta(days=1)
    return last_previous.replace(day=1), last_previous


def fetch_workflow_runs(repo, token, since, until, timeout=25):
    query = urlencode({
        "created": f"{since.isoformat()}T00:00:00Z..{until.isoformat()}T23:59:59Z",
        "per_page": 100,
    })
    url = f"https://api.github.com/repos/{repo}/actions/workflows/{WORKFLOW_FILE}/runs?{query}"
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "wmbiglaw-healthcheck/1.0"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    with urlopen(Request(url, headers=headers), timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8")).get("workflow_runs") or []


def monthly_ok(runs, min_runs=25):
    if runs is None:
        return False
    return (len(runs) >= min_runs
            and all(run.get("status") == "completed" and run.get("conclusion") == "success" for run in runs))


def notification_decision(ok, now, monthly_all_ok=False, test_email=False):
    if not ok:
        return "alert"
    if test_email:
        return "test"
    if now.day == 1 and monthly_all_ok:
        return "monthly"
    return None


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live-url", default=LIVE_URL)
    parser.add_argument("--skip-live", action="store_true", help="Skip the live website fetch.")
    parser.add_argument("--no-email", action="store_true", help="Print the report without sending email.")
    parser.add_argument("--test-email", action="store_true", help="Send a test OK digest regardless of the date.")
    parser.add_argument("--min-profiles", type=int, default=1500)
    parser.add_argument("--min-firms-with-profiles", type=int, default=180)
    parser.add_argument("--max-age-hours", type=int, default=36)
    args = parser.parse_args(argv)

    now = datetime.now(timezone.utc)
    status = read_json(STATUS, {})
    directory = read_json(PUBLIC, {})
    catalog = read_json(CATALOG, {})
    report = evaluate(status, directory, catalog, previous_status(), now=now,
                      previous_catalog=previous_file("data/catalog.json", head_only=True, now=now),
                      previous_directory=previous_file("site/data/directory.json", head_only=True, now=now),
                      min_profiles=args.min_profiles,
                      min_firms_with_profiles=args.min_firms_with_profiles,
                      max_age_hours=args.max_age_hours)
    if not args.skip_live:
        try:
            live = fetch_live(args.live_url)
            report["issues"].extend(check_live(live, directory))
            report["ok"] = not report["issues"]
        except (URLError, TimeoutError, OSError, ValueError) as error:
            report["issues"].append({"code": "live_fetch", "message": f"Live site check failed: {type(error).__name__}: {error}"})
            report["ok"] = False

    monthly_runs = None
    monthly_all_ok = False
    if report["ok"] and now.day == 1 and not args.test_email:
        repo = os.getenv("GITHUB_REPOSITORY", "").strip()
        token = os.getenv("GITHUB_TOKEN", "").strip()
        if repo and token:
            try:
                since, until = previous_month_window(now)
                runs = fetch_workflow_runs(repo, token, since, until)
                monthly_runs = {"total": len(runs),
                                "successful": sum(run.get("conclusion") == "success" for run in runs)}
                monthly_all_ok = monthly_ok(runs)
            except (URLError, TimeoutError, OSError, ValueError) as error:
                print(f"Monthly digest skipped: run history unavailable ({type(error).__name__}: {error})", file=sys.stderr)
        else:
            print("Monthly digest skipped: GITHUB_REPOSITORY/GITHUB_TOKEN not set.", file=sys.stderr)

    decision = notification_decision(report["ok"], now, monthly_all_ok, args.test_email)
    subject, body = render_email(report, live_checked=not args.skip_live,
                                 kind=decision or "ok", monthly_runs=monthly_runs)
    print(subject)
    print(body)
    exit_code = 0 if report["ok"] else 1
    if decision:
        if not args.no_email:
            try:
                send_email(subject, body)
            except Exception as error:  # noqa: BLE001 - report any SMTP failure as a failed check
                print(f"Email delivery failed: {type(error).__name__}: {error}", file=sys.stderr)
                exit_code = 1
    else:
        print("No email sent (healthy; next OK email is the monthly all-clear on the 1st).")
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
