import os
import re
import time
from dataclasses import dataclass
from email.utils import parsedate_to_datetime
from urllib.parse import parse_qs, urlencode, urljoin, urlsplit, urlunsplit
from xml.etree import ElementTree

import requests
from bs4 import BeautifulSoup
from protego import Protego

try:
    from curl_cffi import requests as browser_requests
except ImportError:  # The browser fallback is optional; the identified client still works.
    browser_requests = None

from .adapters import great_jakes_bio, great_jakes_people
from .common import site_host, url_path
from .extract import is_profile
from .search import web_results

BOT = "WMAlumniDirectory"
# Some firms answer the identified crawler with 403/429 but serve the same public
# page to a browser. The fallback still uses the same robots.txt rules and delays;
# it only changes the HTTP transport.
BROWSER_UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
              "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36 "
              + BOT + "/1.0")
MAX_BODY = 8_000_000
MAX_SITEMAP = 60_000_000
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
    def __init__(self, firm, budget=240):
        self.firm = firm
        self.hosts = {site_host(firm["url"]), *firm.get("hosts", [])}
        self.session = requests.Session()
        self.contact = os.getenv("CRAWLER_CONTACT", "").strip()
        user_agent = BOT + "/1.0" + (f" (+{self.contact})" if self.contact else "")
        self.session.headers["User-Agent"] = user_agent
        self.browser = browser_requests.Session(impersonate="chrome") if browser_requests else None
        self.browser_origins = set()
        self.browser_failed = set()
        self.robots = {}
        self.next_request = {}
        self.throttled = set()
        self.forbidden = {}
        self.deadline = time.monotonic() + budget

    def browser_headers(self, headers):
        merged = {
            "User-Agent": BROWSER_UA,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.9",
        }
        if self.contact:
            merged["From"] = self.contact
        if headers:
            merged.update(headers)
        return merged

    def request(self, session, url, headers, delay, limit, method):
        """One HTTP request, shared by the identified client and the browser fallback."""
        origin = urlsplit(url).netloc
        time.sleep(max(0, self.next_request.get(origin, 0) - time.monotonic()))
        self.next_request[origin] = time.monotonic() + delay
        try:
            reply = session.request(method, url, headers=headers, timeout=(5, 15),
                                    stream=True, allow_redirects=False)
        except Exception as error:
            return Response(0, url, issue=type(error).__name__)
        try:
            if reply.status_code in REDIRECTS:
                target = urljoin(url, reply.headers.get("Location", ""))
                return Response(reply.status_code, target)
            if reply.status_code == 403:
                self.forbidden[origin] = self.forbidden.get(origin, 0) + 1
            if reply.status_code == 429 or self.forbidden.get(origin, 0) > 2:
                self.throttled.add(origin)
            if reply.status_code < 400:
                self.forbidden.pop(origin, None)
                self.throttled.discard(origin)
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
                "html", "text", "xml", "json", "gzip", "octet-stream"
            )):
                return Response(0, url, issue="unexpected content type")
            body = bytearray()
            for piece in reply.iter_content(64_000):
                body.extend(piece)
                if len(body) > limit:
                    return Response(0, url, issue="response exceeded size limit")
            return Response(200, url, bytes(body), reply.headers.get("ETag", ""),
                            reply.headers.get("Last-Modified", ""))
        finally:
            reply.close()

    def raw(self, url, headers=None, delay=0.5, limit=MAX_BODY, method="GET"):
        origin = urlsplit(url).netloc
        if time.monotonic() >= self.deadline:
            return Response(0, url, issue="firm time budget reached")
        if origin in self.throttled:
            return Response(0, url, issue="origin throttled")
        blocked = {403, 429, 500, 502, 503, 504, 0}
        if self.browser and origin in self.browser_origins:
            response = self.request(self.browser, url, self.browser_headers(headers),
                                    delay, limit, method)
            if response.status not in blocked:
                return response
            # The browser transport can fail on pages the identified client can read.
            retry = self.request(self.session, url, headers, delay, limit, method)
            if retry.status not in blocked:
                self.browser_origins.discard(origin)
                return retry
            return response
        response = self.request(self.session, url, headers, delay, limit, method)
        if response.status not in blocked or not self.browser or origin in self.browser_failed:
            return response
        # Some firms block the identified client but serve the same public page to a
        # browser. Retry once per origin; robots.txt is still enforced by get().
        fallback = self.request(self.browser, url, self.browser_headers(headers),
                                max(delay, 1.0), limit, method)
        if fallback.status not in blocked:
            self.browser_origins.add(origin)
            return fallback
        self.browser_failed.add(origin)
        return response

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

    def get(self, url, conditional=None, limit=MAX_BODY, method="GET"):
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
            delay = max(rules.crawl_delay(BOT) or 0.5, self.firm.get("delay", 0))
            request_rate = rules.request_rate(BOT)
            if request_rate:
                delay = max(delay, request_rate.seconds / request_rate.requests)
            # A long published delay is honored by ending this origin's batch early.
            if delay > 60:
                return Response(0, url, issue="crawl delay exceeds run budget")
            if self.firm.get("api", {}).get("type") == "greatjakes":
                return great_jakes_bio(self, url)
            response = self.raw(url, headers, max(0.5, delay), limit, method)
            if response.status not in REDIRECTS:
                return response
            # Some firms redirect to an HTTP spelling of their HTTPS bio URL.
            url = https_url(response.url)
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


def sitemap_entries(response):
    if response.status != 200:
        return [], [], {}
    body = response.body
    if body.startswith(b"\x1f\x8b"):
        import gzip
        import io
        try:
            with gzip.GzipFile(fileobj=io.BytesIO(body)) as compressed:
                body = compressed.read(MAX_SITEMAP + 1)
        except (EOFError, OSError):
            return [], [], {}
        if len(body) > MAX_SITEMAP:
            return [], [], {}
    try:
        root = ElementTree.fromstring(body)
    except ElementTree.ParseError:
        return [], [], {}
    root_type = root.tag.rsplit("}", 1)[-1]
    if root_type not in {"urlset", "sitemapindex"}:
        return [], [], {}
    index, pages, lastmods = [], [], {}
    for child in root:
        loc = next((node.text.strip() for node in child
                    if node.tag.rsplit("}", 1)[-1] == "loc" and node.text), "")
        if not loc:
            continue
        if root_type == "sitemapindex":
            index.append(loc)
        else:
            pages.append(loc)
            lastmod = next((node.text.strip()[:10] for node in child
                            if node.tag.rsplit("}", 1)[-1] == "lastmod" and node.text), "")
            if re.fullmatch(r"\d{4}-\d{2}-\d{2}", lastmod):
                lastmods[loc] = lastmod
    return index, pages, lastmods


def sitemap_urls(response):
    index, pages, _ = sitemap_entries(response)
    return index, pages


def firm_search(firm, key=""):
    host = site_host(firm["url"])
    quotes = ('"William & Mary"', '"William and Mary"', '"Marshall-Wythe" OR "Mason School of Business"')
    results = []
    for query in quotes:
        results.extend(item["url"] for item in web_results(f"site:{host} {query}", 20) if item.get("url"))
    return results

def school_search(client):
    """Bio links from the firm's own people search filtered by each W&M school name."""
    firm = client.firm
    config = firm["school_search"]
    found, failures = [], []
    for school in config["schools"]:
        seen = set()
        for page in range(1, config.get("pages", 20) + 1):
            params = {key: str(value).replace("{school}", school).replace("{page}", str(page))
                      for key, value in config.get("params", {}).items()}
            url = urljoin(firm["url"], config["url"]) + ("?" + urlencode(params) if params else "")
            response = client.get(url, method=config.get("method", "GET"))
            if response.status != 200:
                failures.append(response.issue or f"school search HTTP {response.status}")
                break
            body = response.body.decode("utf-8", "replace")
            if field := config.get("json_field"):
                try:
                    import json
                    body = json.loads(body).get(field, "")
                except (ValueError, AttributeError):
                    failures.append("school search response unreadable")
                    break
            body = body.replace("\\/", "/").replace('\\"', '"')
            hrefs = re.findall(r'(?:href=|"(?:link|url|href|path)"\s*:\s*)"([^"#]+)"', body, re.I)
            links = {https_url(urljoin(firm["url"], href)) for href in hrefs}
            links = {link for link in links if site_host(link) in client.hosts and is_profile(link, firm)}
            if not links - seen or "{page}" not in str(config.get("params", {})):
                seen |= links
                break
            seen |= links
        found.extend(seen)
    return found, failures


FILTER_NOISE = re.compile(
    r"(?:attorney-advertising|advertising|disclaimer|privacy|cookie|terms|about|contact|"
    r"pro-bono|sitemap|/people-search/?$|/people/?$|/professionals/?$)", re.I
)
FILTER_PAGE_KEYS = ("page", "p", "pagenum", "offset", "start")


def filter_urls(client, urls, max_pages=4):
    """Read a firm's own school-filter result pages and return profile links.

    These are the saved "check" links in config/sources.json. Server-rendered
    filters work through the normal client; JavaScript-only filters simply
    return no links, and the audit report records the gap.
    """
    found, failures = [], []
    for raw_url in urls:
        if not raw_url.startswith("https://") or site_host(raw_url) not in client.hosts:
            continue
        url = raw_url.replace("{page}", "1")
        seen = set()
        for page in range(1, max_pages + 1):
            response = client.get(url)
            if response.status != 200:
                failures.append(response.issue or f"filter HTTP {response.status}")
                break
            soup = BeautifulSoup(response.body, "html.parser")
            links = []
            for anchor in soup.select("a[href]"):
                href = https_url(urljoin(response.url, anchor["href"]))
                if is_profile(href, client.firm) and not FILTER_NOISE.search(url_path(href)):
                    links.append(href)
            for payload in soup.select("script[type='application/json']"):
                data = (payload.string or "").replace(r"\/", "/")
                for value in re.findall(r'"((?:https?://[^"/ ]+)?/[A-Za-z0-9/_%.\-]+)"', data):
                    candidate = https_url(urljoin(response.url, value))
                    if is_profile(candidate, client.firm) and not FILTER_NOISE.search(url_path(candidate)):
                        links.append(candidate)
            new = {profile_key(link) for link in links} - seen
            if not new:
                break
            seen |= new
            found.extend(links)
            if page == max_pages or client.throttled or time.monotonic() >= client.deadline:
                break
            parts = urlsplit(raw_url)
            query = parse_qs(parts.query)
            page_key = next((key for key in FILTER_PAGE_KEYS if key in query), "")
            if "{page}" in raw_url:
                url = raw_url.replace("{page}", str(page + 1))
            elif page_key:
                values = query[page_key]
                try:
                    step = 20 if page_key in {"offset", "start"} else 1
                    query[page_key] = [str(int(values[0]) + step)]
                except (ValueError, IndexError):
                    break
                url = urlunsplit((parts.scheme, parts.netloc, parts.path,
                                  urlencode(query, doseq=True), parts.fragment))
            else:
                break
    return found, list(dict.fromkeys(failures))[:5]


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
        if selector := client.firm.get("directory_profile_selector"):
            links = main.select(selector)
            if not links:
                failures.append("directory profile links not found")
            found.extend(https_url(urljoin(response.url, link["href"])) for link in links)
            continue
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


def discover(client, search_key="", use_search=False, use_filters=False):
    firm = client.firm
    root = firm["url"]
    rules = client.policy(root)
    if rules is None:
        return {}, {}, ["robots.txt unavailable"]
    if firm.get("api", {}).get("type") == "greatjakes":
        links, failures = great_jakes_people(client)
        prioritized = unique_profiles(firm_search(firm, search_key), firm) if use_search else {}
        return unique_profiles(links, firm), prioritized, failures[:5]
    waiting = []
    fallbacks = []
    if not firm.get("skip_sitemaps"):
        waiting = [urljoin(root, item) for item in firm.get("sitemaps", [])]
        # robots.txt may declare a relative sitemap path.
        waiting += [urljoin(root, item) for item in rules.sitemaps]
        fallbacks = [urljoin(root, item) for item in FALLBACK_SITEMAPS]
        if not waiting:
            waiting, fallbacks = fallbacks, []
    visited = set()
    indexed = []
    lastmods = {}
    failures = []
    while time.monotonic() < client.deadline and len(visited) < firm.get("max_sitemaps", 60):
        if not waiting:
            if indexed or not fallbacks:
                break
            waiting, fallbacks = fallbacks, []
        url = https_url(waiting.pop(0))
        if url in visited or site_host(url) not in client.hosts:
            continue
        visited.add(url)
        response = client.get(url, limit=MAX_SITEMAP)
        index, pages, dates = sitemap_entries(response)
        indexed.extend(pages)
        lastmods.update(dates)
        waiting.extend(
            sorted(index, key=lambda entry: (
                not bool(re.search(r"people|person|profession|attorney|lawyer|en[-._/]|sitemap[0-9]",
                                   entry, re.I)), entry
            ))
        )
        if response.status not in {200, 404, 410}:
            failures.append(response.issue or f"sitemap HTTP {response.status}")
    people_pages = []
    for path in firm.get("people_sitemaps", []):
        # A sitemap that lists only bios: trust every URL in it.
        response = client.get(urljoin(root, path), limit=MAX_SITEMAP)
        _, pages, dates = sitemap_entries(response)
        people_pages.extend(pages)
        lastmods.update(dates)
        if response.status != 200:
            failures.append(response.issue or f"people sitemap HTTP {response.status}")
    roster = list(firm.get("directories", [firm["people_path"]]))
    for path in roster:
        if client.throttled or time.monotonic() >= client.deadline:
            break
        links, errors = html_directory(client, urljoin(root, path))
        indexed.extend(links)
        failures.extend(errors)
    discovered = unique_profiles(indexed, firm)
    discovered.update(unique_profiles(people_pages, {**firm, "profile_patterns": [r"/.+"]}))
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
    if firm.get("school_search"):
        links, errors = school_search(client)
        failures.extend(errors)
        prioritized.update(unique_profiles(links, firm))
    if use_filters:
        checks = [item for item in firm.get("check", [])
                  if isinstance(item, str) and item.startswith("https://") and " " not in item]
        if checks:
            links, errors = filter_urls(client, checks)
            failures.extend(errors)
            prioritized.update(unique_profiles(links, firm))
    client.lastmods = {}
    known_keys = set(discovered)
    for url, date in lastmods.items():
        for key in unique_profiles([url], firm):
            if key in known_keys:
                client.lastmods[key] = date
        for key in unique_profiles([url], {**firm, "profile_patterns": [r"/.+"]}):
            if key in known_keys:
                client.lastmods[key] = date
    return discovered, prioritized, list(dict.fromkeys(failures))[:5]
