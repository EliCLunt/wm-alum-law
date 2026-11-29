import csv
import json
import os
import re
import tempfile
import unicodedata
from pathlib import Path
from urllib.parse import unquote, urlsplit

ROOT = Path(__file__).resolve().parent.parent
CONFIG = ROOT / "config"
DATA = ROOT / "data"
PUBLIC = ROOT / "site" / "data" / "directory.json"
CACHE = ROOT / ".wm-cache"
SENIORITIES = ["Partner", "Counsel", "Associate", "Support"]


def read_json(path, default=None):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return default


def write_json(path, data, compact=False):
    path.parent.mkdir(parents=True, exist_ok=True)
    options = {"separators": (",", ":")} if compact else {"indent": 2}
    body = json.dumps(data, ensure_ascii=False, **options) + "\n"
    if path.exists() and path.read_text(encoding="utf-8") == body:
        return
    with tempfile.NamedTemporaryFile(dir=path.parent, mode="w", encoding="utf-8", delete=False) as handle:
        handle.write(body)
    os.replace(handle.name, path)


def folded(text):
    plain = "".join(char for char in unicodedata.normalize("NFKD", text.casefold())
                    if not unicodedata.combining(char))
    return " ".join(re.findall(r"[^\W_]+", plain.replace("&", " and ")))


def site_host(url):
    try:
        parts = urlsplit(url)
        if parts.scheme != "https" or parts.username or parts.password or parts.port:
            return ""
        return (parts.hostname or "").lower().removeprefix("www.")
    except (ValueError, TypeError, AttributeError):
        return ""


def url_path(url):
    return unquote(urlsplit(url).path).rstrip("/") or "/"


def load_firms():
    overrides = read_json(CONFIG / "sources.json", {})
    aliases = {
        "lw.com": "latham", "kirkland.com": "kirkland",
        "hunton.com": "hunton", "mcguirewoods.com": "mcguirewoods",
    }
    with (CONFIG / "firms.tsv").open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle, delimiter="\t"))
    firms = {}
    for row in rows:
        root_host = row["host"].removeprefix("www.")
        firm_id = aliases.get(root_host, root_host)
        rank = int(row["rank"]) if row["rank"] else None
        firms[firm_id] = {
            "id": firm_id, "name": row["name"], "url": "https://" + row["host"],
            "rank": rank, "people_path": row["people_path"], **overrides.get(firm_id, {}),
        }
    return firms
