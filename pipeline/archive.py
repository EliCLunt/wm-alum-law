"""Read public pages from the Internet Archive when the live site blocks us.

This is a verification and discovery fallback, not a live crawl substitute.
Snapshots carry a timestamp; callers should treat old snapshots as evidence to
review, not as proof that a person is still at the firm.
"""

from dataclasses import dataclass
from time import sleep
from urllib.parse import quote

import requests

UA = "WMAlumniDirectory/1.0 (+https://github.com/EliCLunt/wm-alum-law)"
TIMEOUT = 25


@dataclass
class Snapshot:
    url: str
    timestamp: str
    status: int
    body: bytes = b""


def latest(url, timeout=TIMEOUT):
    """Return the closest archived snapshot metadata for a URL, or None."""
    closest = None
    for attempt in range(2):
        try:
            response = requests.get(
                "https://archive.org/wayback/available",
                params={"url": url},
                headers={"User-Agent": UA},
                timeout=timeout,
            )
            response.raise_for_status()
            closest = response.json().get("archived_snapshots", {}).get("closest")
            break
        except (requests.RequestException, ValueError):
            if attempt == 0:
                sleep(0.75)
    if not closest or not closest.get("available") or not closest.get("url"):
        return None
    return Snapshot(closest["url"], closest.get("timestamp", ""), int(closest.get("status", 200)))


def fetch(url, timeout=TIMEOUT):
    """Fetch the latest archived HTML for a URL, preferring the raw snapshot."""
    snapshot = latest(url, timeout)
    if not snapshot:
        return None
    raw = snapshot.url
    if "/web/" in raw and "id_" not in raw.split("/web/", 1)[1][:30]:
        # The availability API returns the display URL; request the raw copy.
        parts = raw.split("/web/", 1)
        raw = parts[0] + "/web/" + parts[1].split("/", 1)[0] + "id_/" + quote(url, safe=":/?&=%")
    try:
        response = requests.get(raw, headers={"User-Agent": UA}, timeout=timeout)
    except requests.RequestException:
        return None
    return Snapshot(url, snapshot.timestamp, response.status_code, response.content)


def age_days(timestamp):
    """Approximate age of a YYYYMMDDhhmmss archive timestamp."""
    from datetime import datetime, timezone
    try:
        then = datetime.strptime(timestamp[:8], "%Y%m%d").replace(tzinfo=timezone.utc)
    except ValueError:
        return None
    return (datetime.now(timezone.utc) - then).days
