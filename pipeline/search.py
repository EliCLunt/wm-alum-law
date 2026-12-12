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

import requests

TIMEOUT = 15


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
    response = requests.get(
        "https://api.search.brave.com/res/v1/web/search",
        headers={"X-Subscription-Token": os.environ["BRAVE_SEARCH_API_KEY"], "Accept": "application/json"},
        params={"q": query, "count": min(20, count)},
        timeout=TIMEOUT,
    )
    response.raise_for_status()
    return [
        {"title": item.get("title", ""), "url": item.get("url", ""), "snippet": item.get("description", "")}
        for item in response.json().get("web", {}).get("results", [])
        if item.get("url")
    ]


def _serpapi(query, count):
    response = requests.get(
        "https://serpapi.com/search.json",
        params={"engine": "google", "q": query, "num": count, "api_key": os.environ["SERPAPI_API_KEY"]},
        timeout=TIMEOUT,
    )
    response.raise_for_status()
    return [
        {"title": item.get("title", ""), "url": item.get("link", ""), "snippet": item.get("snippet", "")}
        for item in response.json().get("organic_results", [])
        if item.get("link")
    ]


def _google_cse(query, count):
    response = requests.get(
        "https://www.googleapis.com/customsearch/v1",
        params={
            "key": os.environ["GOOGLE_CSE_API_KEY"],
            "cx": os.environ["GOOGLE_CSE_ID"],
            "q": query,
            "num": min(10, count),
        },
        timeout=TIMEOUT,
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
