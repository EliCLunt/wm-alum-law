import os
import re
import time
from dataclasses import dataclass
from email.utils import parsedate_to_datetime
from urllib.parse import parse_qs, urljoin, urlsplit, urlunsplit
from xml.etree import ElementTree

import requests
from bs4 import BeautifulSoup
from protego import Protego

from .common import site_host, url_path
from .extract import is_profile

BOT = "WMAlumniDirectory"
MAX_BODY = 8_000_000
INDEX_INTERVAL = 24 * 60 * 60
REDIRECTS = {301, 302, 303, 307, 308}
FALLBACK_SITEMAPS = ["/sitemap.xml", "/sitemap_index.xml", "/sitemap-index.xml", "/wp-sitemap.xml"]


@dataclass
class Response:
    status: int
    url: str
    body: bytes = b""
    etag: str = ""
    modified: str = ""
    issue: str = ""


class FirmClient:
    def __init__(self, firm):
        self.firm = firm
        self.hosts = {site_host(firm["url"]), *firm.get("hosts", [])}
        self.session = requests.Session()
        contact = os.getenv("CRAWLER_CONTACT", "").strip()
        user_agent = BOT + "/1.0" + (f" (+{contact})" if contact else "")
        self.session.headers["User-Agent"] = user_agent
        self.robots = {}
        self.next_request = {}
        self.throttled = set()
        self.forbidden = {}
        self.deadline = time.monotonic() + 240

    def raw(self, url, headers=None, delay=0.5):
        origin = urlsplit(url).netloc
        if time.monotonic() >= self.deadline:
            return Response(0, url, issue="firm time budget reached")
        if origin in self.throttled:
            return Response(0, url, issue="origin throttled")
        time.sleep(max(0, self.next_request.get(origin, 0) - time.monotonic()))
        self.next_request[origin] = time.monotonic() + delay
        try:
            with self.session.get(url, headers=headers, timeout=(5, 15), stream=True, allow_redirects=False) as reply:
                if reply.status_code in REDIRECTS:
                    target = urljoin(url, reply.headers.get("Location", ""))
                    return Response(reply.status_code, target)
                if reply.status_code == 403:
                    self.forbidden[origin] = self.forbidden.get(origin, 0) + 1
                if reply.status_code == 429 or self.forbidden.get(origin, 0) > 2:
                    self.throttled.add(origin)
                if reply.status_code < 400:
                    self.forbidden.pop(origin, None)
                if reply.status_code == 503 and reply.headers.get("Retry-After"):
                    header = reply.headers["Retry-After"]
                    try:
                        seconds = float(header) if header.isdecimal() else parsedate_to_datetime(header).timestamp() - time.time()
                    except (TypeError, ValueError, OverflowError):
                        seconds = 0
                    if seconds > 0:
                        self.throttled.add(origin)
                if reply.status_code != 200:
                    return Response(reply.status_code, url)
                content_type = reply.headers.get("Content-Type", "").lower()
                if content_type and not any(token in content_type for token in (
                    "html", "text", "xml", "gzip", "octet-stream"
                )):
                    return Response(0, url, issue="unexpected content type")
                body = bytearray()
                for piece in reply.iter_content(64_000):
                    body.extend(piece)
                    if len(body) > MAX_BODY:
                        return Response(0, url, issue="response exceeded size limit")
                return Response(200, url, bytes(body), reply.headers.get("ETag", ""),
                                reply.headers.get("Last-Modified", ""))
        except requests.RequestException as error:
            return Response(0, url, issue=type(error).__name__)

    def policy(self, url):
        parts = urlsplit(url)
        origin = f"{parts.scheme}://{parts.netloc}"
        if origin in self.robots:
            return self.robots[origin]
        robots_url = origin + "/robots.txt"
        for _ in range(5):
            response = self.raw(robots_url)
            if response.status not in REDIRECTS:
                break
            robots_url = response.url
            if site_host(robots_url) not in self.hosts:
                response = Response(0, robots_url, issue="off-site robots redirect")
                break
        if response.status == 200:
            rules = Protego.parse(response.body.decode("utf-8-sig", errors="replace"))
        elif response.status in {404, 410}:
            rules = Protego.parse("")
        else:
            rules = None
        self.robots[origin] = rules
        return rules

    def get(self, url, conditional=None):
        headers = {}
        if conditional:
            if conditional.get("etag"):
                headers["If-None-Match"] = conditional["etag"]
            if conditional.get("modified"):
                headers["If-Modified-Since"] = conditional["modified"]
        for _ in range(6):
            if site_host(url) not in self.hosts:
                return Response(0, url, issue="off-site redirect")
            rules = self.policy(url)
            if rules is None:
                return Response(0, url, issue="robots.txt unavailable")
            if not rules.can_fetch(url, BOT):
                return Response(0, url, issue="disallowed by robots.txt")
            delay = rules.crawl_delay(BOT) or 0.5
            request_rate = rules.request_rate(BOT)
            if request_rate:
                delay = max(delay, request_rate.seconds / request_rate.requests)
            # A long published delay is honored by ending this origin's batch early.
            if delay > 60:
                return Response(0, url, issue="crawl delay exceeds run budget")
            response = self.raw(url, headers, max(0.5, delay))
            if response.status not in REDIRECTS:
                return response
            url = response.url
            headers = {}
        return Response(0, url, issue="redirect limit")


def https_url(url):
    if url.startswith("http://"):
        return "https://" + url.removeprefix("http://")
    return url


def profile_url(url):
    url = https_url(url)
    if not site_host(url):
        return ""
    parts = urlsplit(url)
    return urlunsplit(("https", parts.netloc, parts.path, "", ""))


def profile_key(url):
    return site_host(url) + url_path(url).casefold()


def unique_profiles(urls, firm):
    result = {}
    for raw_url in urls:
        url = profile_url(raw_url)
        if url and is_profile(url, firm):
            if suffix := firm.get("bio_suffix"):
                if not url_path(url).lower().endswith("/" + suffix):
                    url = url.rstrip("/") + "/" + suffix
            result.setdefault(profile_key(url), url)
    return result


def sitemap_urls(response):
    if response.status != 200:
        return [], []
    body = response.body
    if body.startswith(b"\x1f\x8b"):
        import gzip
        import io
        try:
            with gzip.GzipFile(fileobj=io.BytesIO(body)) as compressed:
                body = compressed.read(MAX_BODY + 1)
        except (EOFError, OSError):
            return [], []
        if len(body) > MAX_BODY:
            return [], []
    try:
        root = ElementTree.fromstring(body)
    except ElementTree.ParseError:
        return [], []
    root_type = root.tag.rsplit("}", 1)[-1]
    if root_type not in {"urlset", "sitemapindex"}:
        return [], []
    links = [
        node.text.strip() for child in root for node in child
        if node.tag.rsplit("}", 1)[-1] == "loc" and node.text
    ]
    return (links, []) if root_type == "sitemapindex" else ([], links)


def firm_search(firm, key):
    if not key:
        return []
    host = site_host(firm["url"])
    quotes = ('"William & Mary"', '"William and Mary"', '"Marshall-Wythe" OR "Mason School of Business"')
    results = []
    for query in quotes:
        for offset in range(2):
            try:
                response = requests.get(
                    "https://api.search.brave.com/res/v1/web/search",
                    headers={"X-Subscription-Token": key, "Accept": "application/json"},
                    params={"q": f"site:{host} {query}", "count": 20, "offset": offset}, timeout=12,
                )
                response.raise_for_status()
                payload = response.json()
            except (requests.RequestException, ValueError):
                return results
            results.extend(item["url"] for item in payload.get("web", {}).get("results", []) if item.get("url"))
            if not payload.get("query", {}).get("more_results_available"):
                break
    return results


def html_directory(client, start, limit=12):
    waiting = [start]
    visited = set()
    found = []
    failures = []
    while waiting and len(visited) < limit:
        url = waiting.pop(0)
        if url in visited:
            continue
        visited.add(url)
        response = client.get(url)
        if response.status != 200:
            failures.append(response.issue or f"HTTP {response.status}")
            continue
        soup = BeautifulSoup(response.body, "html.parser")
        main = soup.find("main") or soup.find(attrs={"role": "main"}) or soup
        for link in main.select("a[href]"):
            href = https_url(urljoin(response.url, link["href"]))
            if site_host(href) not in client.hosts:
                continue
            if url_path(href).casefold() == url_path(response.url).casefold() and (
                "next" in link.get("rel", []) or
                set(parse_qs(urlsplit(href).query)) & {"page", "p", "offset", "letter", "alpha"}
            ):
                waiting.append(href)
            else:
                found.append(href)
        # Some public directories put profile URLs in server-rendered hydration
        # JSON and create their links after loading the page.
        for payload in main.select("script[type='application/json']"):
            data = (payload.string or "").replace(r"\/", "/")
            for value in re.findall(r'"((?:https?://[^"/ ]+)?/[A-Za-z0-9/_%.\-]+)"', data):
                candidate = https_url(urljoin(response.url, value))
                if is_profile(candidate, client.firm):
                    found.append(candidate)
    return found, failures


def discover(client, search_key="", use_search=False):
    firm = client.firm
    root = firm["url"]
    rules = client.policy(root)
    if rules is None:
        return {}, {}, ["robots.txt unavailable"]
    waiting = []
    if not firm.get("skip_sitemaps"):
        waiting = [urljoin(root, item) for item in firm.get("sitemaps", [])]
        waiting += list(rules.sitemaps)
        if not waiting:
            waiting = [urljoin(root, item) for item in FALLBACK_SITEMAPS]
    visited = set()
    indexed = []
    failures = []
    while waiting and len(visited) < 28 and time.monotonic() < client.deadline:
        url = https_url(waiting.pop(0))
        if url in visited or site_host(url) not in client.hosts:
            continue
        visited.add(url)
        response = client.get(url)
        index, pages = sitemap_urls(response)
        indexed.extend(pages)
        waiting.extend(
            sorted(index, key=lambda entry: (
                not bool(re.search(r"people|person|profession|attorney|lawyer|en[-._/]|sitemap[0-9]",
                                   entry, re.I)), entry
            ))
        )
        if response.status not in {200, 404, 410}:
            failures.append(response.issue or f"sitemap HTTP {response.status}")
    roster = list(firm.get("directories", [firm["people_path"]]))
    for path in roster:
        if client.throttled or time.monotonic() >= client.deadline:
            break
        links, errors = html_directory(client, urljoin(root, path))
        indexed.extend(links)
        failures.extend(errors)
    discovered = unique_profiles(indexed, firm)
    if not discovered and not client.throttled and not firm.get("directories"):
        for path in ["/people", "/professionals", "/attorneys"]:
            if path.casefold() in {item.casefold() for item in roster} or time.monotonic() >= client.deadline:
                continue
            links, errors = html_directory(client, urljoin(root, path), limit=4)
            discovered.update(unique_profiles(links, firm))
            failures.extend(error for error in errors if error != "HTTP 404")
            if discovered or client.throttled:
                break
    prioritized = {}
    if use_search:
        prioritized = unique_profiles(firm_search(firm, search_key), firm)
    return discovered, prioritized, list(dict.fromkeys(failures))[:5]
