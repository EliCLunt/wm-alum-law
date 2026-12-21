"""Adapters for firm sites that render bios in the browser from a JSON API.

Each adapter lists the firm's people and turns one person's API record into a
small HTML page, so the usual extractor verifies it like any other bio.
"""
import json
from html import escape
from urllib.parse import urlsplit

GREAT_JAKES = "https://gj-api.com"


def _terms(items, key="term"):
    return [item[key] for item in items or [] if isinstance(item, dict) and isinstance(item.get(key), str)]


def _great_jakes_headers(firm):
    return {"X-Index": firm["api"]["index"], "X-Init": "false", "X-Page-Size": "100"}


def great_jakes_people(client, page_size=30):
    """Return (profile URLs, failures) for every person the firm's API lists."""
    firm = client.firm
    urls, failures, start = [], [], 0
    while True:
        path = firm["api"].get("listing", firm["people_path"])
        listing = f"{GREAT_JAKES}{path}?search[post_type]=person&from={start}"
        response = client.raw(listing, _great_jakes_headers(firm))
        if response.status != 200:
            failures.append(response.issue or f"API HTTP {response.status}")
            break
        try:
            content = json.loads(response.body)["content"]
            hits = content["hits"]["person"]["hits"]
            total = content["query"]["total"]
        except (ValueError, KeyError, TypeError):
            failures.append("API listing unreadable")
            break
        urls.extend(firm["url"] + hit["_source"]["slug"] for hit in hits if hit.get("_source", {}).get("slug"))
        start += len(hits)
        if not hits or start >= total:
            break
    return urls, failures


def great_jakes_bio(client, url):
    """Fetch one person record and render it as a minimal bio page."""
    from .discover import Response

    response = client.raw(GREAT_JAKES + urlsplit(url).path, _great_jakes_headers(client.firm))
    if response.status != 200:
        return Response(response.status, url, issue=response.issue, via=response.via)
    try:
        records = json.loads(response.body)["content"]
        person = records[0]["_source"]
    except (ValueError, KeyError, IndexError, TypeError):
        return Response(0, url, issue="API record unreadable", via=response.via)
    if person.get("post_type") != "person" or not person.get("post_title"):
        return Response(404, url, via=response.via)
    name = escape(person["post_title"])
    titles = "".join(f'<p class="position">{escape(term)}</p>' for term in _terms(person.get("position"))[:1])
    offices = "".join(
        f'<li><a href="{escape(item.get("slug", ""))}">{escape(item.get("address_locality") or item.get("post_title", ""))}</a></li>'
        for item in person.get("office_location") or [] if isinstance(item, dict)
    )
    education = []
    for entry in person.get("education_fieldset") or []:
        if not isinstance(entry, dict):
            continue
        pieces = [", ".join(_terms(entry.get("degree"))), ", ".join(_terms(entry.get("school")))]
        pieces += [value for key, value in entry.items()
                   if key not in {"degree", "school"} and isinstance(value, str) and value.strip()]
        education.append("<li>" + escape(", ".join(piece for piece in pieces if piece)) + "</li>")
    practices = "".join(
        f'<li><a href="/practices{escape(item.get("slug", ""))}">{escape(item.get("post_title", ""))}</a></li>'
        for item in person.get("practice_area") or [] if isinstance(item, dict)
    )
    body = "".join(value for key in ("full_content", "full_content_cont")
                   if isinstance(value := person.get(key), str))
    html = (
        f"<html><head><title>{name}</title></head><body><main>"
        f'<header><h1>{name}</h1>{titles}<ul id="bioOffice">{offices}</ul></header>'
        f"<section><h2>Education</h2><ul>{''.join(education)}</ul></section>"
        f"<section><h2>Practices</h2><ul>{practices}</ul></section>"
        f"<section>{body}</section></main></body></html>"
    )
    return Response(200, url, html.encode(), via=response.via)
