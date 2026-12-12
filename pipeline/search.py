"""Official web-search providers used for discovery and missing-year lookups.

No HTML search-engine scraping: each provider is an API with its own key. Set
one of these in the repository secrets or locally:

    BRAVE_SEARCH_API_KEY       Brave Search API
    SERPAPI_API_KEY            SerpAPI (Google results)
    GOOGLE_CSE_API_KEY         Google Programmable Search JSON API
    GOOGLE_CSE_ID              ... and its search-engine ID

If none is configured, callers get an empty list and can fall back to the
crawler, the saved school filters, or the Internet Archive.
"""

import os
import threading
import time

import requests

TIMEOUT = 15
MIN_INTERVAL = 1.1
_LOCK = threading.Lock()
_LAST = 0.0


def _get(url, **kwargs):
    """Throttled request with retry for 429/5xx responses."""
    global _LAST
    for attempt in range(4):
        with _LOCK:
            wait = MIN_INTERVAL - (time.monotonic() - _LAST)
            if wait > 0:
                time.sleep(wait)
            _LAST = time.monotonic()
        try:
            response = requests.get(url, timeout=TIMEOUT, **kwargs)
        except requests.RequestException:
            if attempt == 3:
                raise
            time.sleep(2 ** attempt)
            continue
        if response.status_code == 429 or response.status_code >= 500:
            if attempt == 3:
                response.raise_for_status()
            retry = response.headers.get("Retry-After", "")
            try:
                delay = max(2 ** attempt, float(retry)) if retry else 2 ** attempt
            except ValueError:
                delay = 2 ** attempt
            time.sleep(delay)
            continue
        response.raise_for_status()
        return response
    raise requests.RequestException("search request failed")


def providers():
    found = []
    if os.getenv("BRAVE_SEARCH_API_KEY"):
        found.append("brave")
    if os.getenv("SERPAPI_API_KEY"):
        found.append("serpapi")
    if os.getenv("GOOGLE_CSE_API_KEY") and os.getenv("GOOGLE_CSE_ID"):
        found.append("google_cse")
    return found


def _brave(query, count):
    response = _get(
        "https://api.search.brave.com/res/v1/web/search",
        headers={"X-Subscription-Token": os.environ["BRAVE_SEARCH_API_KEY"], "Accept": "application/json"},
        params={"q": query, "count": min(20, count)},
    )
    response.raise_for_status()
    return [
        {"title": item.get("title", ""), "url": item.get("url", ""), "snippet": item.get("description", "")}
        for item in response.json().get("web", {}).get("results", [])
        if item.get("url")
    ]


def _serpapi(query, count):
    response = _get(
        "https://serpapi.com/search.json",
        params={"engine": "google", "q": query, "num": count, "api_key": os.environ["SERPAPI_API_KEY"]},
    )
    response.raise_for_status()
    return [
        {"title": item.get("title", ""), "url": item.get("link", ""), "snippet": item.get("snippet", "")}
        for item in response.json().get("organic_results", [])
        if item.get("link")
    ]


def _google_cse(query, count):
    response = _get(
        "https://www.googleapis.com/customsearch/v1",
        params={
            "key": os.environ["GOOGLE_CSE_API_KEY"],
            "cx": os.environ["GOOGLE_CSE_ID"],
            "q": query,
            "num": min(10, count),
        },
    )
    response.raise_for_status()
    return [
        {"title": item.get("title", ""), "url": item.get("link", ""), "snippet": item.get("snippet", "")}
        for item in response.json().get("items", [])
        if item.get("link")
    ]


def web_results(query, count=10):
    """Return search results from the first configured official provider."""
    for provider in providers():
        try:
            if provider == "brave":
                results = _brave(query, count)
            elif provider == "serpapi":
                results = _serpapi(query, count)
            elif provider == "google_cse":
                results = _google_cse(query, count)
            else:
                continue
        except (requests.RequestException, ValueError, KeyError):
            continue
        if results:
            return results
    return []
