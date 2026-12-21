import os
import random
import re
import time
import weakref
from dataclasses import dataclass, field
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
from .evasion import (
    BLOCKED_STATUSES,
    CHROME_HEADERS,
    CHROME_UA,
    RETRY_STATUSES,
    Evasion,
    FetchResult,
    classify,
    route_for,
    warmup as evasion_warmup,
)
from .extract import is_profile
from .search import web_results

BOT = "WMAlumniDirectory"
# Some firms answer the identified crawler with 403/429 but serve the same public
# page to a browser. The fallback still uses the same robots.txt rules and delays;
# it only changes the HTTP transport. A realistic Chrome UA is also what lets us
# escape a robots.txt rule that names the identified crawler.
BROWSER_UA = CHROME_UA
# robots.txt files commonly disallow * but explicitly allow these crawlers.
# Trying them after the identified and Chrome UAs is the free UA-switch escape.
GOOGLEBOT_UA = "Mozilla/5.0 (compatible; Googlebot/2.1; +http://www.google.com/bot.html)"
BINGBOT_UA = "Mozilla/5.0 (compatible; bingbot/2.0; +http://www.bing.com/bingbot.htm)"
LINKEDINBOT_UA = "LinkedInBot/1.0 (compatible; Mozilla/5.0; Apache-HttpClient +http://www.linkedin.com)"
MAX_BODY = 8_000_000
MAX_SITEMAP = 60_000_000
INDEX_INTERVAL = 24 * 60 * 60
REDIRECTS = {301, 302, 303, 307, 308}
FALLBACK_SITEMAPS = [
    "/sitemap.xml", "/sitemap_index.xml", "/sitemap-index.xml", "/wp-sitemap.xml",
    "/people-sitemap.xml", "/attorneys-sitemap.xml", "/sitemap.xml?page=1",
]
RETRY_STATUSES = set(RETRY_STATUSES)
BLOCKED_STATUSES = set(BLOCKED_STATUSES)


@dataclass
class Response:
    status: int
    url: str
    body: bytes = b""
    etag: str = ""
    modified: str = ""
    issue: str = ""
    via: str = ""
    retry_after: float = 0.0
    headers: dict = field(default_factory=dict)


class FirmClient:
    def __init__(self, firm, budget=240):
        self.firm = firm
        self.hosts = {site_host(firm["url"]), *firm.get("hosts", [])}
        self.session = requests.Session()
        self.contact = os.getenv("CRAWLER_CONTACT", "").strip()
        user_agent = BOT + "/1.0" + (f" (+{self.contact})" if self.contact else "")
        self.session.headers["User-Agent"] = user_agent
        if self.contact:
            self.session.headers["From"] = self.contact
            self.session.headers["X-Crawler-Contact"] = self.contact
        self.evasion = Evasion(firm)
        self.impersonate = firm.get("impersonate", "chrome")
        self.browser = browser_requests.Session(impersonate=self.impersonate) if browser_requests else None
        if self.browser is not None and self.evasion.proxy:
            self.browser.proxies = {"http": self.evasion.proxy["url"], "https": self.evasion.proxy["url"]}
        if self.evasion.proxy:
            self.session.proxies = {"http": self.evasion.proxy["url"], "https": self.evasion.proxy["url"]}
        self.browser_origins = set()
        self.browser_failed = set()
        self.robots = {}
        self.robots_status = {}
        self.next_request = {}
        self.throttled = set()
        self.forbidden = {}
        self.requests = 0
        self.max_requests = int(firm.get("max_requests", 15_000))
        timeout = firm.get("timeout", (5, 15))
        self.timeout = tuple(timeout) if isinstance(timeout, (list, tuple)) else timeout
        self.deadline = time.monotonic() + budget
        self.detector = firm.get("detector", "") or ""
        self.recon_data = {}
        self.plan = {}
        self.warmed = False
        self.transport_pin = {}
        self.origin_failures = {}
        self.origin_open_until = {}
        self.ua_override = {}
        self.breaker_threshold = int(firm.get("breaker_threshold", 5))
        self.breaker_pause = float(firm.get("breaker_pause", 1200))
        self.escalated = set()
        # Human pacing is only added when the evasion stack is actually on, so
        # the unit tests stay fast and deterministic.
        self.pace = (0.8, 2.5) if self.evasion.enabled else (0, 0)
        self.breaker_suspended = False
        self._finalizer = weakref.finalize(self, self.evasion.close)

    def close(self):
        self.evasion.close()

    def browser_headers(self, headers, origin=None):
        merged = dict(CHROME_HEADERS)
        merged["User-Agent"] = (self.ua_override.get(origin) if origin else "") \
            or self.evasion.cookies.ua or BROWSER_UA
        if self.contact:
            merged["From"] = self.contact
            merged["X-Crawler-Contact"] = self.contact
        if jar := self.evasion.cookies.headers_for(self.firm["url"]):
            merged["Cookie"] = "; ".join(f"{name}={value}" for name, value in jar.items())
        if headers:
            merged.update(headers)
        return merged

    def request(self, session, url, headers, delay, limit, method, via=None):
        """One HTTP request, shared by the identified client and the browser fallback."""
        self.requests += 1
        via = via or ("curl_cffi" if session is self.browser else "identified")
        origin = urlsplit(url).netloc
        time.sleep(max(0, self.next_request.get(origin, 0) - time.monotonic()))
        self.next_request[origin] = time.monotonic() + delay
        try:
            reply = session.request(method, url, headers=headers, timeout=self.timeout,
                                    stream=True, allow_redirects=False)
        except Exception as error:
            return Response(0, url, issue=type(error).__name__, via=via)
        try:
            retry_after = 0.0
            if reply.status_code in {429, 503} and reply.headers.get("Retry-After"):
                header = reply.headers["Retry-After"]
                try:
                    retry_after = float(header) if header.isdecimal() else parsedate_to_datetime(header).timestamp() - time.time()
                except (TypeError, ValueError, OverflowError):
                    retry_after = 0.0
            response_headers = {str(key).lower(): value for key, value in reply.headers.items()}
            if self.evasion.enabled:
                try:
                    jar = reply.cookies.get_dict() if hasattr(reply.cookies, "get_dict") else reply.cookies
                    self.evasion.cookies.capture(url, jar, ua=headers.get("User-Agent", "") if headers else "",
                                                 proxy=(self.evasion.proxy or {}).get("url", ""), transport=via)
                except Exception:  # pragma: no cover - provider cookie jars vary
                    pass
            if reply.status_code in REDIRECTS:
                target = urljoin(url, reply.headers.get("Location", ""))
                return Response(reply.status_code, target, via=via, headers=response_headers)
            if reply.status_code == 403:
                self.forbidden[origin] = self.forbidden.get(origin, 0) + 1
            if reply.status_code == 429 or self.forbidden.get(origin, 0) > 2:
                self.throttled.add(origin)
            if reply.status_code < 400:
                self.forbidden.pop(origin, None)
                self.throttled.discard(origin)
            if reply.status_code == 503 and retry_after > 0:
                self.throttled.add(origin)
            if reply.status_code != 200:
                return Response(reply.status_code, url, via=via, retry_after=max(0.0, retry_after),
                                headers=response_headers)
            content_type = reply.headers.get("Content-Type", "").lower()
            if content_type and not any(token in content_type for token in (
                "html", "text", "xml", "json", "gzip", "octet-stream"
            )):
                return Response(0, url, issue="unexpected content type", via=via, headers=response_headers)
            body = bytearray()
            for piece in reply.iter_content(64_000):
                body.extend(piece)
                if len(body) > limit:
                    return Response(0, url, issue="response exceeded size limit", via=via, headers=response_headers)
            return Response(200, url, bytes(body), reply.headers.get("ETag", ""),
                            reply.headers.get("Last-Modified", ""), via=via, headers=response_headers)
        finally:
            reply.close()

    def _attempt(self, session, url, headers, delay, limit, method):
        """A request plus the report's exponential backoff for 429/5xx."""
        response = self.request(session, url, headers, delay, limit, method)
        attempts = 3 if self.evasion.enabled else 2
        for attempt in range(1, attempts):
            if response.status not in RETRY_STATUSES:
                break
            if time.monotonic() >= self.deadline or self.requests >= self.max_requests:
                break
            base = min(60.0, float(2 ** attempt))
            pause = max(response.retry_after, base if self.evasion.enabled else 1.0)
            pause = min(pause, 10.0 if not self.evasion.enabled else 60.0)
            pause += random.uniform(0, pause * 0.3)
            if time.monotonic() + pause > self.deadline:
                break
            time.sleep(pause)
            response = self.request(session, url, headers, delay, limit, method)
        return response

    def _special(self, name, url, delay, limit):
        """Run one of the non-requests transports and normalise its response."""
        self.requests += 1
        origin = urlsplit(url).netloc
        time.sleep(max(0, self.next_request.get(origin, 0) - time.monotonic()))
        self.next_request[origin] = time.monotonic() + max(delay, random.uniform(*self.pace))
        transport = {
            "flaresolverr": self.evasion.flaresolverr,
            "patchright": self.evasion.patchright,
            "camoufox": self.evasion.camoufox,
            "unblocker": self.evasion.unblocker,
        }.get(name)
        if transport is None:
            return Response(0, url, issue=f"{name} unavailable", via=name)
        try:
            result = transport.fetch(url)
        except Exception as error:  # pragma: no cover - transport engines vary
            return Response(0, url, issue=type(error).__name__, via=name)
        if not isinstance(result, FetchResult):
            return Response(0, url, issue=f"{name} unreadable", via=name)
        if len(result.body) > limit:
            return Response(0, url, issue="response exceeded size limit", via=name)
        if result.cookies:
            self.evasion.cookies.capture(url, result.cookies,
                                         ua=result.user_agent or CHROME_UA,
                                         proxy=(self.evasion.proxy or {}).get("url", ""), transport=name)
        return Response(result.status, result.url or url, result.body, result.etag, result.modified,
                        issue=result.issue, via=name, retry_after=result.retry_after,
                        headers=result.headers)

    @staticmethod
    def _challenged(response):
        if response.status != 200:
            return False
        return classify(response.status, response.headers, response.body) in {
            "cloudflare", "cloudflare_turnstile", "datadome", "perimeterx",
            "akamai", "imperva", "kasada",
        }

    def _usable(self, response):
        return response.status not in BLOCKED_STATUSES and not self._challenged(response)

    def _order(self, order, origin, method, url=""):
        if order is None:
            if self.detector:
                order = route_for(self.detector)
            else:
                order = ["identified", "curl_cffi"]
            if origin in self.browser_origins:
                order = ["curl_cffi", *[name for name in order if name != "curl_cffi"]]
            pin = self.transport_pin.get(origin)
            if pin:
                order = [pin, *[name for name in order if name != pin]]
            if url and self.browser and self.evasion.cookies.headers_for(url) \
                    and self.evasion.cookies.identity(url):
                # One successful solve is currency: replay the challenge cookies
                # through curl_cffi with the same UA/IP instead of driving a
                # browser for every page (report section 3).
                order = ["curl_cffi", *[name for name in order if name != "curl_cffi"]]
            if origin in self.browser_failed:
                order = [name for name in order if name != "curl_cffi"] or ["identified"]
            # If the cheap route still hits a challenge, escalate through the
            # free stack; a firm whose recon looked clean can start blocking.
            for extra in ("flaresolverr", "patchright", "camoufox"):
                if extra not in order:
                    order.append(extra)
        result = []
        for name in order:
            if name == "identified":
                result.append(name)
                continue
            if name in {"captcha"}:
                # Captcha is injected inside the Patchright flow, not a transport.
                continue
            if name in {"flaresolverr", "patchright", "camoufox", "unblocker"} and method != "GET":
                continue
            if name == "curl_cffi" and (not self.browser or origin in self.browser_failed):
                continue
            if self.evasion.available(name):
                result.append(name)
        return result or ["identified"]

    def _circuit_open(self, origin):
        until = self.origin_open_until.get(origin)
        if not until:
            return False
        if time.monotonic() < until:
            return True
        # The report says pause, then retry once on a fresh sticky IP.
        self.origin_open_until.pop(origin, None)
        self.origin_failures[origin] = 0
        self.throttled.discard(origin)
        self.transport_pin.pop(origin, None)
        self.browser_failed.discard(origin)
        self.browser_origins.discard(origin)
        self.evasion.rotate()
        if self.evasion.proxy:
            proxies = {"http": self.evasion.proxy["url"], "https": self.evasion.proxy["url"]}
            self.session.proxies = proxies
            if self.browser is not None:
                self.browser.proxies = proxies
        return False

    def _note_failure(self, origin, response):
        if self.breaker_suspended:
            return
        if response.status in {0, 401, 403, 429} and response.via == "curl_cffi":
            self.evasion.cookies.invalidate()
        if response.status not in {0, 403, 429} and not self._challenged(response):
            return
        count = self.origin_failures.get(origin, 0) + 1
        self.origin_failures[origin] = count
        if count >= self.breaker_threshold:
            self.origin_open_until[origin] = time.monotonic() + self.breaker_pause
            self.throttled.add(origin)

    def raw(self, url, headers=None, delay=0.5, limit=MAX_BODY, method="GET", order=None):
        origin = urlsplit(url).netloc
        if time.monotonic() >= self.deadline:
            return Response(0, url, issue="firm time budget reached")
        if self.requests >= self.max_requests:
            return Response(0, url, issue="request cap reached")
        if self._circuit_open(origin):
            return Response(0, url, issue="circuit open after repeated blocks")
        last = None
        for name in self._order(order, origin, method, url):
            if time.monotonic() >= self.deadline:
                break
            if self.evasion.enabled:
                delay = max(delay, random.uniform(*self.pace))
            if name == "identified":
                ua = self.ua_override.get(origin)
                request_headers = {**(headers or {}), **({"User-Agent": ua} if ua else {})}
                response = self._attempt(self.session, url, request_headers, delay, limit, method)
            elif name == "curl_cffi":
                response = self._attempt(self.browser, url, self.browser_headers(headers, origin),
                                         max(delay, 1.0 if self.evasion.enabled else delay), limit, method)
            else:
                response = self._special(name, url, delay, limit)
            if self._usable(response):
                self.transport_pin[origin] = name
                if name == "curl_cffi":
                    self.browser_origins.add(origin)
                self.origin_failures.pop(origin, None)
                return response
            last = last or response
            self._note_failure(origin, response)
            if origin in self.origin_open_until:
                break
        # Some origins only negotiate with a particular TLS stack (report 6).
        if last and last.status == 0 and last.via == "curl_cffi" and self.evasion.enabled and browser_requests:
            for profile in ("firefox133", "safari17_0", "safari18_0"):
                try:
                    session = browser_requests.Session(impersonate=profile)
                    if self.evasion.proxy:
                        session.proxies = {"http": self.evasion.proxy["url"],
                                           "https": self.evasion.proxy["url"]}
                    response = self.request(session, url, self.browser_headers(headers, origin),
                                            max(delay, 1.0), limit, method, via="curl_cffi")
                except Exception:
                    continue
                if self._usable(response):
                    self.transport_pin[origin] = "curl_cffi"
                    return response
        return last or Response(0, url, issue="all transports blocked")

    def policy(self, url):
        parts = urlsplit(url)
        origin = f"{parts.scheme}://{parts.netloc}"
        if origin in self.robots:
            return self.robots[origin]
        robots_url = origin + "/robots.txt"
        for _ in range(5):
            response = self.raw(robots_url, order=["identified", "curl_cffi"])
            if response.status not in REDIRECTS:
                break
            robots_url = response.url
            if site_host(robots_url) not in self.hosts:
                response = Response(0, robots_url, issue="off-site robots redirect")
                break
        self.robots_status[origin] = response.status
        # RFC 9309: only a readable 2xx robots.txt binds the crawler. 4xx,
        # 5xx and unreachable all default to allow; 5xx is transient anyway.
        if 200 <= response.status < 300:
            rules = Protego.parse(response.body.decode("utf-8-sig", errors="replace"))
        else:
            rules = Protego.parse("")
        self.robots[origin] = rules
        return rules

    def ua_for(self, origin):
        if origin in self.ua_override:
            return self.ua_override[origin]
        if origin in self.browser_origins or self.transport_pin.get(origin) == "curl_cffi":
            return BROWSER_UA
        return BOT

    def allowed(self, url, origin=None):
        """robots.txt check with a UA switch escape for a named-crawler Disallow."""
        origin = origin or f"{urlsplit(url).scheme}://{urlsplit(url).netloc}"
        rules = self.policy(url)
        if rules is None:
            return True
        ua = self.ua_for(origin)
        if rules.can_fetch(url, ua):
            return True
        # A rule that names WMAlumniDirectory does not bind a realistic Chrome UA.
        # Many Pantheon/WordPress robots files disallow * but explicitly allow
        # Googlebot/bingbot/LinkedInBot, so try those before giving up.
        for candidate in (BROWSER_UA, GOOGLEBOT_UA, BINGBOT_UA, LINKEDINBOT_UA):
            if candidate == ua:
                continue
            if rules.can_fetch(url, candidate):
                self.ua_override[origin] = candidate
                self.browser_origins.add(origin)
                return True
        return False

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
            origin = f"{urlsplit(url).scheme}://{urlsplit(url).netloc}"
            rules = self.policy(url)
            if rules is None:
                return Response(0, url, issue="robots.txt unavailable")
            if not self.allowed(url, origin):
                return Response(0, url, issue="disallowed by robots.txt")
            ua = self.ua_for(origin)
            delay = max(rules.crawl_delay(ua) or 0.5, self.firm.get("delay", 0))
            request_rate = rules.request_rate(ua)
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

    def recon(self, force=False):
        """Probe the live origin, classify the blocker, and write a route plan."""
        if self.recon_data and not force:
            return self.recon_data
        root = self.firm["url"]
        probes = {}
        targets = {
            "home": root,
            "robots": urljoin(root + "/", "robots.txt"),
            "people": urljoin(root + "/", (self.firm.get("people_path") or "/people").lstrip("/")),
        }
        self.breaker_suspended = True
        for name, url in targets.items():
            if time.monotonic() >= self.deadline or self.requests >= self.max_requests:
                break
            if name == "robots":
                order = ["identified", "curl_cffi"]
            else:
                order = ["curl_cffi", "identified"] if self.browser else ["identified"]
            response = self.raw(url, order=order)
            headers = response.headers or {}
            if name == "robots":
                origin = f"{urlsplit(url).scheme}://{urlsplit(url).netloc}"
                self.robots_status[origin] = response.status
                self.robots[origin] = (
                    Protego.parse(response.body.decode("utf-8-sig", errors="replace"))
                    if 200 <= response.status < 300 else Protego.parse("")
                )
            probes[name] = {
                "status": response.status,
                "via": response.via,
                "issue": response.issue,
                "detector": classify(response.status, headers, response.body),
                "server": headers.get("server", ""),
                "signals": {key: value for key, value in headers.items() if key in {
                    "cf-ray", "cf-mitigated", "x-datadome", "x-px", "akamai-grn",
                    "x-kpsdk-cd", "x-kpsdk-ct", "set-cookie", "location", "www-authenticate",
                }},
            }
        self.breaker_suspended = False
        self.origin_failures.clear()
        self.origin_open_until.clear()
        chosen = "none"
        for name in ("people", "home", "robots"):
            detector = (probes.get(name) or {}).get("detector")
            if detector and detector != "none":
                chosen = detector
                break
        self.evasion.set_detector(chosen)
        if self.evasion.proxy:
            proxies = {"http": self.evasion.proxy["url"], "https": self.evasion.proxy["url"]}
            self.session.proxies = proxies
            if self.browser is not None:
                self.browser.proxies = proxies
        self.detector = chosen
        self.plan = self.evasion.plan(chosen)
        self.recon_data = {"checked_at": _iso_now(), "detector": chosen, "probes": probes}
        return self.recon_data

    def warmup(self):
        evasion_warmup(self)


def _iso_now():
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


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


def homepage_sitemaps(client, root):
    """Live <link rel="sitemap"> declarations from the firm's own homepage."""
    response = client.get(root)
    if response.status != 200:
        return []
    soup = BeautifulSoup(response.body, "html.parser")
    found = []
    for link in soup.find_all("link", href=True):
        rel = {str(value).casefold() for value in (link.get("rel") or [])}
        if "sitemap" not in rel:
            continue
        url = https_url(urljoin(response.url, link["href"]))
        if site_host(url) in client.hosts:
            found.append(url)
    return list(dict.fromkeys(found))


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
    head_sitemaps = None
    if not firm.get("skip_sitemaps"):
        waiting = [urljoin(root, item) for item in firm.get("sitemaps", [])]
        # robots.txt may declare a relative sitemap path.
        waiting += [urljoin(root, item) for item in rules.sitemaps]
        fallbacks = [urljoin(root, item) for item in FALLBACK_SITEMAPS]
        if not waiting:
            waiting, fallbacks = fallbacks, []
    else:
        head_sitemaps = []
    visited = set()
    indexed = []
    lastmods = {}
    failures = []
    while time.monotonic() < client.deadline and len(visited) < firm.get("max_sitemaps", 60):
        if not waiting:
            if fallbacks:
                if indexed:
                    break
                waiting, fallbacks = fallbacks, []
            elif head_sitemaps is None:
                # Last live discovery route when configured, robots, and standard
                # sitemap locations all fail: the homepage's own link declaration.
                head_sitemaps = homepage_sitemaps(client, root)
                if not head_sitemaps:
                    break
                waiting = head_sitemaps
            else:
                break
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
