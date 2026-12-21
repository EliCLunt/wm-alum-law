"""Live evasion stack for blocked firm sites.

This module implements the ladder in docs/BYPASS_REPORT.md:

* detector classification from live probes (Cloudflare, DataDome, PerimeterX,
  Akamai, Imperva, Kasada, plain WAF, origin rate limits);
* detector -> transport routing (identified HTTP, curl_cffi TLS impersonation,
  Patchright, Camoufox, FlareSolverr, managed unblockers);
* sticky residential/mobile proxy sessions, one per firm per run;
* challenge-cookie capture/replay, including FlareSolverr and browser exports;
* CAPTCHA solving hooks (2Captcha and CapSolver);
* homepage/robots/sitemap warmup before people pages.

Every piece is optional and lazy: without credentials or installed browser
engines the pipeline keeps its previous behaviour.  That keeps the unit tests
(and small local runs) fast while production can switch on the full stack with
environment variables or config/evasion.json.
"""

from __future__ import annotations

import base64
import hashlib
import importlib.util
import json
import os
import random
import re
import threading
import time
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from pathlib import Path
from urllib.parse import urljoin, urlsplit

import requests

from .common import CACHE, CONFIG, read_json

try:  # TLS/HTTP2 impersonation. The base requirements already install it.
    from curl_cffi import requests as curl_requests
except ImportError:  # pragma: no cover - the identified client still works
    curl_requests = None

CHROME_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36"
)
CHROME_HEADERS = {
    "User-Agent": CHROME_UA,
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
    "sec-ch-ua": '"Chromium";v="140", "Google Chrome";v="140", "Not?A_Brand";v="99"',
    "sec-ch-ua-mobile": "?0",
    "sec-ch-ua-platform": '"Windows"',
    "Upgrade-Insecure-Requests": "1",
    "Sec-Fetch-Dest": "document",
    "Sec-Fetch-Mode": "navigate",
    "Sec-Fetch-Site": "none",
    "Sec-Fetch-User": "?1",
}
IMPERSONATIONS = ("chrome", "chrome136", "chrome131", "chrome124", "firefox133", "safari17_0", "safari18_0")
HARD_FIRMS = {
    "omm.com", "fenwick.com", "brownrudnick.com", "ropesgray.com",
    "wachtell.com", "sullcrom.com", "stblaw.com",
}
BLOCKED_STATUSES = {0, 401, 403, 405, 406, 409, 418, 429, 500, 502, 503, 504}
RETRY_STATUSES = {429, 502, 503, 504}

# Detector -> ordered transport ladder. Names map to the implementations below.
ROUTES = {
    "plain_waf": ["curl_cffi", "identified", "patchright"],
    "cloudflare": ["flaresolverr", "curl_cffi", "patchright", "camoufox"],
    "cloudflare_turnstile": ["patchright", "captcha", "camoufox", "flaresolverr"],
    "datadome": ["camoufox", "patchright", "unblocker"],
    "perimeterx": ["patchright", "camoufox", "unblocker"],
    "akamai": ["patchright", "camoufox", "unblocker"],
    "imperva": ["patchright", "curl_cffi", "camoufox"],
    "kasada": ["camoufox", "patchright", "unblocker"],
    "rate_limit": ["identified", "curl_cffi"],
    "server_error": ["identified", "curl_cffi", "patchright"],
    "none": ["identified", "curl_cffi"],
}


@dataclass
class FetchResult:
    """Transport-neutral response used by the evasion layer."""

    status: int = 0
    url: str = ""
    body: bytes = b""
    etag: str = ""
    modified: str = ""
    issue: str = ""
    via: str = ""
    headers: dict = field(default_factory=dict)
    cookies: list = field(default_factory=list)
    user_agent: str = ""
    retry_after: float = 0.0


def _env_bool(name, default=False):
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() not in {"0", "false", "no", "off", ""}


def _config():
    return read_json(CONFIG / "evasion.json", {}) or {}


def _now_iso():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _origin(url):
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}"


def _host(url):
    return (urlsplit(url).hostname or "").lower().removeprefix("www.")


def classify(status, headers, body):
    """Return the blocker label for a probe response.

    The table in docs/BYPASS_REPORT.md is the source of truth: signatures are
    checked before status codes so a challenge page that happens to return 200
    is still routed as a challenge.
    """
    headers = {str(key).lower(): str(value).lower() for key, value in (headers or {}).items()}
    text = (body or b"")[:400_000].decode("utf-8", "replace").lower()
    size = len(body or b"")
    blob = " ".join(f"{key}:{value}" for key, value in headers.items())
    server = headers.get("server", "")

    if "datadome" in blob or "dd_cookie_test" in text:
        return "datadome"
    if "_pxhd" in blob or "x-px" in blob or "_px2" in blob or "px-captcha" in text:
        return "perimeterx"
    if "_abck" in blob or "bm_sz" in blob or "akamai-grn" in blob or "sensor_data" in text \
            or ("akamai" in server and status in {403, 429, 503}):
        return "akamai"
    if "incap_ses" in blob or "visid_incap" in blob or "incapsula" in text:
        return "imperva"
    if "kpsdk" in blob or "kasada" in text:
        return "kasada"
    # A normal page can carry a Turnstile widget without being a challenge;
    # require either a blocking status or a small interstitial body.
    challenge_sized = size < 120_000 or status in {403, 429, 503}
    if "cf-turnstile" in text and challenge_sized:
        return "cloudflare_turnstile"
    if ("cf-mitigated" in headers and "challenge" in headers["cf-mitigated"]) \
            or (challenge_sized and ("challenge-platform" in text or "_cf_chl" in text
                                     or "just a moment" in text)):
        return "cloudflare"
    if status in {403, 429, 503} and ("cf-ray" in headers or "cloudflare" in server):
        return "cloudflare"
    if status == 429:
        return "rate_limit"
    if status >= 500:
        return "server_error"
    if status in {401, 403, 405, 406, 409, 418}:
        return "plain_waf"
    return "none"


def route_for(detector):
    return list(ROUTES.get(detector or "none", ROUTES["none"]))


class ProxyPool:
    """A small, thread-safe pool of sticky residential/mobile proxies.

    Accepted inputs (all optional):

        WM_PROXY_POOL='["http://user:pass@host:port", ...]'
        WM_PROXY_POOL='mobile:http://user:pass@host:port,http://...'
        WM_RESIDENTIAL_PROXY=...
        WM_MOBILE_PROXY=...

    A `{session}` or `{firm}` placeholder in the URL is expanded with a sticky
    token.  When the provider uses Bright Data's `-session-<id>` convention the
    token is appended the same way.  One token is used for the whole firm crawl.
    """

    def __init__(self, config=None, config_path=None):
        self.lock = threading.Lock()
        self.entries = []
        self.nonces = {}
        config = config if config is not None else _config().get("proxy", {})
        self.session_placeholder = config.get("session_template", "{session}")
        self.hard_firms = set(config.get("hard_firms", HARD_FIRMS))
        spec = os.getenv("WM_PROXY_POOL", "").strip()
        if spec:
            try:
                data = json.loads(spec)
            except ValueError:
                data = None
            if isinstance(data, dict):
                for tier, values in data.items():
                    for value in values if isinstance(values, list) else [values]:
                        self._add(value, "mobile" if "mobile" in tier.lower() else "residential")
            elif isinstance(data, list):
                for value in data:
                    if isinstance(value, dict):
                        self._add(value.get("url") or value.get("proxy"), value.get("tier", "residential"),
                                  value.get("label", ""))
                    else:
                        self._add(value, "residential")
            else:
                for value in spec.split(","):
                    value = value.strip()
                    if not value:
                        continue
                    tier = "mobile" if value.lower().startswith("mobile:") else "residential"
                    self._add(value.split(":", 1)[1].strip() if value.lower().startswith("mobile:") else value, tier)
        for env_name, tier in (("WM_RESIDENTIAL_PROXY", "residential"), ("WM_MOBILE_PROXY", "mobile")):
            if value := os.getenv(env_name, "").strip():
                self._add(value, tier)

    def _add(self, url, tier, label=""):
        if not url or not isinstance(url, str):
            return
        if url.lower().startswith("mobile:"):
            url, tier = url.split(":", 1)[1].strip(), "mobile"
        self.entries.append({"url": url, "tier": tier, "label": label or f"{tier}-{len(self.entries) + 1}"})

    def __bool__(self):
        return bool(self.entries)

    def for_firm(self, firm_id, tier="residential", detector=""):
        if not self.entries:
            return None
        if detector in {"datadome", "kasada"} or firm_id in self.hard_firms:
            tier = "mobile"
        candidates = [item for item in self.entries if item["tier"] == tier] or self.entries
        index = int(hashlib.sha1(firm_id.encode()).hexdigest(), 16) % len(candidates)
        with self.lock:
            nonce = self.nonces.get(firm_id, 0)
            session = hashlib.sha1(f"{firm_id}|{date.today()}|{nonce}".encode()).hexdigest()[:12]
        return self._expand(candidates[index], firm_id, session)

    def rotate(self, firm_id, tier="residential", detector=""):
        with self.lock:
            self.nonces[firm_id] = self.nonces.get(firm_id, 0) + 1
        return self.for_firm(firm_id, tier, detector)

    def _expand(self, entry, firm_id, session):
        url = entry["url"]
        if "{session}" in url:
            url = url.replace("{session}", session)
        elif "{firm}" in url:
            url = url.replace("{firm}", re.sub(r"[^a-z0-9]+", "-", firm_id.lower()).strip("-"))
        elif "-session-" not in url and "{user" in url:
            # Bright Data style: user-session-<id>.
            url = re.sub(r"//([^:]+):", rf"//\1-session-{session}:", url, count=1)
        return {"url": url, "tier": entry["tier"], "label": entry["label"], "session": session}


class CookieStore:
    """Persist one firm's challenge cookies and replay them with the same UA."""

    def __init__(self, cache_dir, firm_id):
        self.path = Path(cache_dir) / f"{firm_id}.cookies.json"
        self.firm_id = firm_id
        self.data = read_json(self.path, {}) or {}
        self.lock = threading.Lock()

    def _jar(self):
        return self.data.get("cookies") or []

    @property
    def ua(self):
        return self.data.get("ua", "")

    def headers_for(self, url):
        host = _host(url)
        jar = {}
        for cookie in self._jar():
            domain = str(cookie.get("domain", "")).lstrip(".").lower()
            if not domain or host == domain or host.endswith("." + domain):
                jar[cookie.get("name", "")] = cookie.get("value", "")
        return jar

    def identity(self, url):
        if self.data.get("origin"):
            stored = _host(self.data["origin"])
            host = _host(url)
            if not (host == stored or host.endswith("." + stored) or stored.endswith("." + host)):
                return {}
        return {"ua": self.data.get("ua", ""), "proxy": self.data.get("proxy", ""),
                "transport": self.data.get("transport", "")}

    def capture(self, url, cookies, ua="", proxy="", transport=""):
        normalized = []
        if isinstance(cookies, dict):
            cookies = [{"name": key, "value": value} for key, value in cookies.items()]
        for cookie in cookies or []:
            if isinstance(cookie, str):
                pieces = cookie.split(";", 1)[0].split("=", 1)
                if len(pieces) != 2:
                    continue
                normalized.append({"name": pieces[0].strip(), "value": pieces[1].strip(),
                                   "domain": _host(url)})
                continue
            if not isinstance(cookie, dict):
                continue
            name = cookie.get("name")
            if not name:
                continue
            normalized.append({
                "name": name, "value": cookie.get("value", ""),
                "domain": cookie.get("domain") or _host(url), "path": cookie.get("path", "/"),
                "expires": cookie.get("expires", cookie.get("expiry", "")),
                "httpOnly": cookie.get("httpOnly", False),
                "secure": cookie.get("secure", False),
                "sameSite": cookie.get("sameSite", ""),
            })
        if not normalized:
            return
        with self.lock:
            existing = {item.get("name"): item for item in self._jar()}
            for item in normalized:
                existing[item["name"]] = item
            self.data = {
                "origin": _origin(url),
                "saved_at": _now_iso(),
                "ua": ua or self.data.get("ua", ""),
                "proxy": proxy or self.data.get("proxy", ""),
                "transport": transport or self.data.get("transport", ""),
                "cookies": list(existing.values()),
            }
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                self.path.write_text(json.dumps(self.data, indent=2) + "\n", encoding="utf-8")
            except OSError:
                pass

    def invalidate(self):
        with self.lock:
            self.data = {}


class CaptchaSolver:
    """2Captcha / CapSolver Turnstile and reCAPTCHA solvers."""

    def __init__(self, config=None):
        config = config or _config().get("captcha", {})
        self.provider = (os.getenv("CAPTCHA_PROVIDER") or config.get("provider") or "").lower()
        self.two_key = os.getenv("TWOCAPTCHA_API_KEY", "")
        self.cap_key = os.getenv("CAPSOLVER_API_KEY", "")
        self.timeout = int(os.getenv("CAPTCHA_TIMEOUT", config.get("timeout", 180)))

    def available(self):
        return bool(self.two_key or self.cap_key)

    def solve_turnstile(self, sitekey, page_url):
        if self.two_key and (self.provider in {"", "2captcha"}):
            return self._two("turnstile", {"sitekey": sitekey, "pageurl": page_url})
        if self.cap_key:
            return self._cap("AntiTurnstileTaskProxyLess", {"websiteURL": page_url, "websiteKey": sitekey})
        return ""

    def solve_recaptcha(self, sitekey, page_url):
        if self.two_key and (self.provider in {"", "2captcha"}):
            return self._two("userrecaptcha", {"googlekey": sitekey, "pageurl": page_url})
        if self.cap_key:
            return self._cap("ReCaptchaV2TaskProxyLess", {"websiteURL": page_url, "websiteKey": sitekey})
        return ""

    def _two(self, method, params):
        payload = {"key": self.two_key, "method": method, "json": 1, **params}
        try:
            reply = requests.post("https://2captcha.com/in.php", data=payload, timeout=30).json()
            if reply.get("status") != 1:
                return ""
            task_id = reply.get("request")
        except (requests.RequestException, ValueError):
            return ""
        deadline = time.monotonic() + self.timeout
        while time.monotonic() < deadline:
            time.sleep(5)
            try:
                reply = requests.get("https://2captcha.com/res.php", params={
                    "key": self.two_key, "action": "get", "id": task_id, "json": 1,
                }, timeout=30).json()
            except (requests.RequestException, ValueError):
                continue
            if reply.get("status") == 1:
                return reply.get("request", "")
            if reply.get("request") not in {"CAPCHA_NOT_READY", "CAPTCHA_NOT_READY"}:
                return ""
        return ""

    def _cap(self, task_type, params):
        try:
            reply = requests.post("https://api.capsolver.com/createTask", json={
                "clientKey": self.cap_key, "task": {"type": task_type, **params},
            }, timeout=30).json()
            task_id = reply.get("taskId")
        except (requests.RequestException, ValueError):
            return ""
        if not task_id:
            return ""
        deadline = time.monotonic() + self.timeout
        while time.monotonic() < deadline:
            time.sleep(5)
            try:
                reply = requests.post("https://api.capsolver.com/getTaskResult", json={
                    "clientKey": self.cap_key, "taskId": task_id,
                }, timeout=30).json()
            except (requests.RequestException, ValueError):
                continue
            if reply.get("status") == "ready":
                solution = reply.get("solution") or {}
                return solution.get("gRecaptchaResponse") or solution.get("token") or ""
        return ""


class FlareSolverrTransport:
    _health = {}
    _lock = threading.Lock()

    def __init__(self, base_url, timeout=60):
        base_url = base_url.rstrip("/")
        self.endpoint = base_url if base_url.endswith("/v1") else base_url + "/v1"
        self.timeout = timeout

    def available(self):
        with self._lock:
            if self.endpoint in self._health:
                return self._health[self.endpoint]
        root = self.endpoint[:-3] if self.endpoint.endswith("/v1") else self.endpoint
        try:
            reply = requests.get(root + "/health", timeout=1.5)
            ok = reply.status_code < 500
        except requests.RequestException:
            ok = False
        with self._lock:
            self._health[self.endpoint] = ok
        return ok

    def fetch(self, url):
        try:
            reply = requests.post(self.endpoint, json={
                "cmd": "request.get", "url": url, "maxTimeout": self.timeout * 1000,
            }, timeout=self.timeout + 15)
            data = reply.json()
            solution = data.get("solution") or {}
        except (requests.RequestException, ValueError):
            return FetchResult(0, url, issue="flaresolverr unavailable", via="flaresolverr")
        body = (solution.get("response") or "").encode("utf-8", "replace")
        raw_headers = solution.get("headers") or {}
        if isinstance(raw_headers, dict):
            headers = {str(key).lower(): str(value) for key, value in raw_headers.items()}
        else:
            headers = {}
            for item in raw_headers if isinstance(raw_headers, list) else []:
                if isinstance(item, dict) and item.get("name"):
                    headers[str(item["name"]).lower()] = str(item.get("value", ""))
        status = int(solution.get("status") or 0)
        issue = "" if status else (data.get("message") or "flaresolverr failed")
        return FetchResult(status, solution.get("url") or url, body, issue=issue, via="flaresolverr",
                           headers=headers, cookies=solution.get("cookies") or [],
                           user_agent=solution.get("userAgent", ""))


class UnblockerTransport:
    """Zyte API extract or any proxy-style managed unblocker."""

    def __init__(self, config=None):
        config = config or _config().get("unblocker", {})
        self.provider = (os.getenv("UNBLOCKER_PROVIDER") or config.get("provider") or "zyte").lower()
        self.zyte_key = os.getenv("ZYTE_API_KEY", "")
        self.proxy = os.getenv("WM_UNBLOCKER_PROXY", "")

    def available(self):
        return bool(self.zyte_key or self.proxy)

    def fetch(self, url):
        if self.zyte_key:
            try:
                reply = requests.post("https://api.zyte.com/v1/extract", auth=(self.zyte_key, ""), json={
                    "url": url, "httpResponseBody": True,
                }, timeout=90)
                data = reply.json()
            except (requests.RequestException, ValueError):
                return FetchResult(0, url, issue="unblocker unavailable", via="unblocker")
            body = base64.b64decode(data.get("httpResponseBody", "")) if data.get("httpResponseBody") else b""
            return FetchResult(int(data.get("httpResponseStatusCode") or 0), data.get("url") or url, body,
                               via="unblocker", headers={"content-type": data.get("httpResponseHeaders", "")})
        if self.proxy and curl_requests:
            try:
                reply = curl_requests.get(url, impersonate="chrome", proxies={"http": self.proxy, "https": self.proxy},
                                          timeout=60, headers=CHROME_HEADERS)
                return FetchResult(reply.status_code, str(reply.url), reply.content, via="unblocker",
                                   headers=dict(reply.headers), cookies=reply.cookies.get_dict())
            except Exception as error:  # noqa: BLE001 - provider errors vary
                return FetchResult(0, url, issue=type(error).__name__, via="unblocker")
        return FetchResult(0, url, issue="unblocker unavailable", via="unblocker")


class PatchrightTransport:
    """Undetected Playwright with persistent real-Chrome profiles."""

    def __init__(self, cache_dir, firm_id, proxy=None, config=None, captcha=None):
        self.cache_dir = Path(cache_dir)
        self.firm_id = firm_id
        self.proxy = proxy
        self.config = config or _config().get("browser", {})
        self.captcha = captcha
        self._playwright = None
        self._context = None
        self._page = None
        self._lock = threading.Lock()

    def available(self):
        return importlib.util.find_spec("patchright") is not None

    @property
    def headless(self):
        value = os.getenv("WM_HEADLESS")
        if value is not None:
            return value.strip().lower() not in {"0", "false", "no", "off"}
        if "headless" in self.config:
            return bool(self.config["headless"])
        return not (os.getenv("DISPLAY") or os.uname().sysname == "Darwin")

    def _start(self):
        if self._context:
            return
        from patchright.sync_api import sync_playwright

        self._playwright = sync_playwright().start()
        profile = self.cache_dir / "profiles" / self.firm_id
        profile.mkdir(parents=True, exist_ok=True)
        default_viewport = {"width": 1366 + (zlib_crc(self.firm_id) % 200), "height": 768}
        kwargs = dict(
            user_data_dir=str(profile),
            channel=os.getenv("WM_CHROME_CHANNEL", self.config.get("channel", "chrome")),
            headless=self.headless,
            viewport=self.config.get("viewport", default_viewport),
            locale=self.config.get("locale", "en-US"),
            timezone_id=self.config.get("timezone", "America/New_York"),
        )
        if self.proxy:
            kwargs["proxy"] = {"server": self.proxy["url"]}
        try:
            self._context = self._playwright.chromium.launch_persistent_context(**kwargs)
        except Exception:
            kwargs.pop("channel", None)
            self._context = self._playwright.chromium.launch_persistent_context(**kwargs)
        self._page = self._context.pages[0] if self._context.pages else self._context.new_page()

    def fetch(self, url, timeout=45):
        with self._lock:
            try:
                self._start()
                response = self._page.goto(url, wait_until="domcontentloaded", timeout=timeout * 1000)
                try:
                    self._page.wait_for_load_state("networkidle", timeout=min(8000, timeout * 1000))
                except Exception:
                    pass
                self._page.wait_for_timeout(1200)
                body = self._page.content().encode("utf-8", "replace")
                cookies = self._context.cookies()
                headers = dict(response.headers) if response else {}
                status = response.status if response else 0
                body, cookies = self._solve_challenge(status, headers, body, url, cookies)
                return FetchResult(status, self._page.url or url, body, via="patchright",
                                   headers=headers, cookies=cookies)
            except Exception as error:  # noqa: BLE001 - browser errors vary
                return FetchResult(0, url, issue=type(error).__name__, via="patchright")

    def _solve_challenge(self, status, headers, body, url, cookies):
        """Solve a Turnstile/reCAPTCHA page and inject the token (report 3/4.4)."""
        if not self.captcha or not self.captcha.available():
            return body, cookies
        detector = classify(status, headers, body)
        if detector not in {"cloudflare_turnstile", "cloudflare", "perimeterx"}:
            return body, cookies
        text = body.decode("utf-8", "replace")
        key = re.search(r'data-sitekey=["\']([^"\']+)', text) or \
            re.search(r'"sitekey"\s*:\s*"([^"]+)', text)
        if not key:
            return body, cookies
        sitekey = key.group(1)
        token = self.captcha.solve_turnstile(sitekey, url) if detector != "perimeterx" \
            else self.captcha.solve_recaptcha(sitekey, url)
        if not token:
            return body, cookies
        try:
            self._page.evaluate(
                """(token) => {
                    for (const name of ['cf-turnstile-response', 'g-recaptcha-response']) {
                        const el = document.querySelector(`[name="${name}"], #${name}`);
                        if (el) {
                            el.value = token;
                            el.dispatchEvent(new Event('input', { bubbles: true }));
                        }
                    }
                    const button = document.querySelector('button[type="submit"], input[type="submit"]');
                    if (button) button.click();
                }""",
                token,
            )
            self._page.wait_for_timeout(4000)
            body = self._page.content().encode("utf-8", "replace")
            cookies = self._context.cookies()
        except Exception:
            pass
        return body, cookies

    def warm(self, url):
        """Homepage warmup plus a best-effort cookie-banner click."""
        with self._lock:
            try:
                self._start()
                self._page.goto(url, wait_until="domcontentloaded", timeout=45_000)
                self._page.wait_for_timeout(1200)
                for selector in (
                    "text=/accept all|accept cookies|i agree|agree/i",
                    "button:has-text('Accept')",
                    "#onetrust-accept-btn-handler",
                    "button[aria-label*='accept' i]",
                ):
                    try:
                        self._page.locator(selector).first.click(timeout=1200)
                        break
                    except Exception:
                        continue
                self._page.wait_for_timeout(random.randint(800, 1800))
                return True
            except Exception:
                return False

    def close(self):
        try:
            if self._context:
                self._context.close()
            if self._playwright:
                self._playwright.stop()
        except Exception:
            pass
        self._context = self._playwright = self._page = None


class CamoufoxTransport:
    """Firefox + C++ fingerprint patches, best for DataDome/Akamai/Kasada."""

    def __init__(self, cache_dir, firm_id, proxy=None, config=None):
        self.cache_dir = Path(cache_dir)
        self.firm_id = firm_id
        self.proxy = proxy
        self.config = config or _config().get("browser", {})
        self._manager = None
        self._browser = None
        self._lock = threading.Lock()

    def available(self):
        return importlib.util.find_spec("camoufox") is not None

    def _start(self):
        if self._browser:
            return
        from camoufox.sync_api import Camoufox

        kwargs = {"headless": self.config.get("camoufox_headless", True),
                  "i_know_what_im_doing": True}
        if self.proxy:
            kwargs["proxy"] = {"server": self.proxy["url"]}
        self._manager = Camoufox(**kwargs)
        self._browser = self._manager.__enter__()

    def fetch(self, url, timeout=45):
        with self._lock:
            try:
                self._start()
                page = self._browser.new_page()
                response = page.goto(url, wait_until="domcontentloaded", timeout=timeout * 1000)
                page.wait_for_timeout(1500)
                body = page.content().encode("utf-8", "replace")
                cookies = page.context.cookies()
                status = getattr(response, "status", 200) or 200
                headers = dict(getattr(response, "headers", {}) or {})
                return FetchResult(status, page.url or url, body, via="camoufox",
                                   headers=headers, cookies=cookies)
            except Exception as error:  # noqa: BLE001 - browser errors vary
                return FetchResult(0, url, issue=type(error).__name__, via="camoufox")

    def close(self):
        try:
            if self._manager:
                self._manager.__exit__(None, None, None)
        except Exception:
            pass
        self._browser = self._manager = None


def zlib_crc(value):
    import zlib
    return zlib.crc32(value.encode()) & 0xFFFFFFFF


class Evasion:
    """Per-firm facade over proxies, cookies, transports and routing."""

    def __init__(self, firm, cache_dir=None):
        self.firm = firm
        self.firm_id = firm.get("id") or _host(firm.get("url", "")) or "firm"
        self.config = _config()
        self.cache_dir = Path(cache_dir or CACHE)
        self.pool = ProxyPool(self.config.get("proxy", {}))
        self.proxy = self.pool.for_firm(self.firm_id)
        self.cookies = CookieStore(self.cache_dir, self.firm_id)
        self.captcha = CaptchaSolver(self.config.get("captcha", {}))
        fs = self.config.get("flaresolverr", {})
        self.flaresolverr_url = os.getenv("FLARESOLVERR_URL", "") or (fs.get("url", "") if fs.get("enabled") else "")
        self.unblocker = UnblockerTransport(self.config.get("unblocker", {}))
        browser_config = self.config.get("browser", {})
        self.patchright = PatchrightTransport(self.cache_dir, self.firm_id, self.proxy, browser_config, self.captcha)
        self.camoufox = CamoufoxTransport(self.cache_dir, self.firm_id, self.proxy, browser_config)
        self.detector = firm.get("detector") or ""
        self.warmed = False

    # -- availability -----------------------------------------------------
    @property
    def enabled(self):
        return bool(self.pool) or _env_bool("WM_EVASION", False) or bool(self.firm.get("evasion"))

    @property
    def flaresolverr(self):
        return FlareSolverrTransport(self.flaresolverr_url) if self.flaresolverr_url else None

    def available(self, name):
        if name == "identified":
            return True
        if name == "curl_cffi":
            return curl_requests is not None
        if name == "patchright":
            return self.patchright.available() and (self.enabled or bool(self.detector)
                                                    or _env_bool("WM_BROWSER_TRANSPORTS"))
        if name == "camoufox":
            return self.camoufox.available() and (self.enabled or bool(self.detector)
                                                  or _env_bool("WM_BROWSER_TRANSPORTS"))
        if name == "flaresolverr":
            transport = self.flaresolverr
            return bool(transport and transport.available())
        if name == "unblocker":
            return self.unblocker.available()
        if name == "captcha":
            return self.captcha.available()
        return False

    def plan(self, detector=None):
        detector = detector or self.detector or "none"
        transports = [name for name in route_for(detector) if self.available(name)]
        fallbacks = [name for name in ("flaresolverr", "patchright", "camoufox")
                     if name not in transports and self.available(name)]
        return {
            "firm": self.firm_id,
            "detector": detector,
            "transports": transports or ["identified"],
            "fallbacks": fallbacks,
            "proxy": (self.proxy or {}).get("label", ""),
            "proxy_tier": (self.proxy or {}).get("tier", ""),
            "proxy_session": (self.proxy or {}).get("session", ""),
            "captcha": self.captcha.available(),
            "created_at": _now_iso(),
        }

    def set_detector(self, detector):
        self.detector = detector or "none"
        if detector in {"datadome", "kasada"} and self.pool:
            self.proxy = self.pool.for_firm(self.firm_id, "mobile", detector)
            self.patchright.proxy = self.camoufox.proxy = self.proxy

    def rotate(self):
        if self.pool:
            self.proxy = self.pool.rotate(self.firm_id, (self.proxy or {}).get("tier", "residential"), self.detector)
            self.patchright.proxy = self.camoufox.proxy = self.proxy
        self.cookies.invalidate()

    def close(self):
        self.patchright.close()
        self.camoufox.close()


def budget_for(firm, default=240):
    """Per-firm time budget, with the report's long windows for hard firms."""
    config = _config().get("budgets", {})
    return int(firm.get("budget", config.get(firm.get("id"), config.get("default", default))))


def warmup(client):
    """Homepage, robots and sitemap first, with a human pause.

    This is deliberately separate from `FirmClient.get` so unit tests that call
    `get` directly keep their exact request counts.  `crawl_firm` calls it once
    before discovery, which is where the report says it matters.
    """
    root = client.firm.get("url")
    if not root or client.warmed or not _env_bool("WM_WARMUP", True):
        return
    client.warmed = True
    client.breaker_suspended = True
    for path in ("", "/robots.txt", "/sitemap.xml"):
        url = urljoin(root + "/", path.lstrip("/"))
        client.raw(url, delay=0.5)
        time.sleep(random.uniform(0.4, 1.2))
    client.breaker_suspended = False
    client.origin_failures.clear()
    client.origin_open_until.clear()
    client.throttled.clear()
    if client.evasion.detector in {"datadome", "akamai", "kasada", "cloudflare_turnstile"} \
            and client.evasion.patchright.available():
        client.evasion.patchright.warm(root)
    time.sleep(random.uniform(1.5, 4.0))
