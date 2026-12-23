import concurrent.futures
import datetime as dt
import email.utils
import html
import json
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


WEB_DIR = Path(__file__).resolve().parent
CATALOG_PATH = WEB_DIR / "data" / "conflicts.json"
CACHE_SECONDS = 900
MAX_FEED_BYTES = 1_000_000

FEED_SOURCES = (
    {
        "id": "bbc",
        "name": "BBC News",
        "url": "https://feeds.bbci.co.uk/news/world/rss.xml",
        "hosts": ("bbc.co.uk", "bbc.com", "bbci.co.uk"),
    },
    {
        "id": "ocha",
        "name": "UN OCHA",
        "url": "https://www.unocha.org/rss.xml",
        "hosts": ("unocha.org",),
    },
    {
        "id": "icg",
        "name": "International Crisis Group",
        "url": "https://www.crisisgroup.org/rss.xml",
        "hosts": ("crisisgroup.org",),
    },
    {
        "id": "reuters",
        "name": "Reuters",
        "url": os.environ.get("WARSTATUS_REUTERS_RSS_URL"),
        "hosts": ("reuters.com", "reutersagency.com"),
    },
    {
        "id": "ap",
        "name": "Associated Press",
        "url": os.environ.get("WARSTATUS_AP_RSS_URL"),
        "hosts": ("apnews.com", "ap.org"),
    },
)

_feed_cache = {}
_cache_lock = threading.Lock()


def _host_is_allowed(url, allowed_hosts):
    try:
        parsed = urllib.parse.urlparse(url)
        host = (parsed.hostname or "").lower()
        return (
            parsed.scheme == "https"
            and parsed.port in (None, 443)
            and any(host == domain or host.endswith("." + domain) for domain in allowed_hosts)
        )
    except ValueError:
        return False


def _clean_text(value):
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]*>", " ", value or ""))).strip()


def _parse_item_date(value):
    if not value:
        return None
    try:
        parsed = email.utils.parsedate_to_datetime(value)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=dt.timezone.utc)
        return parsed.astimezone(dt.timezone.utc).isoformat()
    except (TypeError, ValueError, OverflowError):
        return None


def _read_feed(source):
    feed_url = source["url"]
    if not feed_url:
        return {
            "sourceId": source["id"],
            "name": source["name"],
            "status": "not_configured",
            "checkedAt": None,
            "message": "A licensed feed URL has not been configured.",
            "items": [],
        }
    if not _host_is_allowed(feed_url, source["hosts"]):
        return {
            "sourceId": source["id"],
            "name": source["name"],
            "status": "invalid_configuration",
            "checkedAt": None,
            "message": "The configured feed URL is outside the approved publisher domain.",
            "items": [],
        }

    request = urllib.request.Request(
        feed_url,
        headers={"User-Agent": "WarStatus/0.1 (+conflict-news dashboard)"},
    )
    with urllib.request.urlopen(request, timeout=12) as response:
        if not _host_is_allowed(response.geturl(), source["hosts"]):
            raise ValueError("Feed redirected outside the approved publisher domain.")
        body = response.read(MAX_FEED_BYTES + 1)
    if len(body) > MAX_FEED_BYTES:
        raise ValueError("Feed response exceeded the size limit.")

    root = ET.fromstring(body)
    items = []
    for item in root.findall(".//item"):
        title = _clean_text(item.findtext("title"))
        link = _clean_text(item.findtext("link"))
        description = _clean_text(item.findtext("description"))
        if not title or not _host_is_allowed(link, source["hosts"]):
            continue
        items.append(
            {
                "title": title,
                "url": link,
                "publishedAt": _parse_item_date(item.findtext("pubDate")),
                "searchText": (title + " " + description).casefold(),
                "source": source["name"],
            }
        )

    return {
        "sourceId": source["id"],
        "name": source["name"],
        "status": "live",
        "checkedAt": dt.datetime.now(dt.timezone.utc).isoformat(),
        "message": None,
        "items": items,
    }


def _get_feed(source, force_refresh=False):
    now = time.monotonic()
    with _cache_lock:
        cached = _feed_cache.get(source["id"])
        if cached and not force_refresh and now - cached["cachedAt"] < CACHE_SECONDS:
            return cached["result"]

    try:
        result = _read_feed(source)
    except (urllib.error.URLError, TimeoutError, OSError, ET.ParseError, ValueError) as exc:
        result = {
            "sourceId": source["id"],
            "name": source["name"],
            "status": "unavailable",
            "checkedAt": dt.datetime.now(dt.timezone.utc).isoformat(),
            "message": str(exc) if isinstance(exc, ValueError) else "The source could not be reached.",
            "items": [],
        }

    with _cache_lock:
        _feed_cache[source["id"]] = {"cachedAt": now, "result": result}
    return result


def build_payload(force_refresh=False):
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(FEED_SOURCES)) as pool:
        feed_results = list(pool.map(lambda source: _get_feed(source, force_refresh), FEED_SOURCES))

    with CATALOG_PATH.open(encoding="utf-8") as catalog_file:
        catalog = json.load(catalog_file)

    conflicts = []
    for entry in catalog["conflicts"]:
        keywords = [word.casefold() for word in entry["keywords"]]
        matched = []
        for feed in feed_results:
            for item in feed["items"]:
                if any(word in item["searchText"] for word in keywords):
                    headline = {key: value for key, value in item.items() if key != "searchText"}
                    matched.append(headline)
        matched.sort(key=lambda item: item["publishedAt"] or "", reverse=True)
        deduped = []
        seen_urls = set()
        for item in matched:
            if item["url"] not in seen_urls:
                seen_urls.add(item["url"])
                deduped.append(item)
        conflicts.append(
            {
                **entry,
                "headlines": deduped[:3],
            }
        )

    return {
        "generatedAt": dt.datetime.now(dt.timezone.utc).isoformat(),
        "catalogNote": catalog["catalogNote"],
        "conflicts": conflicts,
        "feeds": [
            {key: value for key, value in feed.items() if key != "items"}
            for feed in feed_results
        ],
    }


class WarStatusHandler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(WEB_DIR), **kwargs)

    def do_GET(self):
        path = urllib.parse.urlparse(self.path).path
        if path == "/health":
            response = b'{"status":"ok"}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(response)))
            self.end_headers()
            self.wfile.write(response)
            return
        if path != "/api/conflicts":
            return super().do_GET()
        try:
            payload = build_payload()
            response = json.dumps(payload, ensure_ascii=True).encode("utf-8")
        except (OSError, json.JSONDecodeError, KeyError, TypeError) as exc:
            self.log_error("WarStatus API failed: %s", exc)
            self.send_error(500, "Conflict data could not be loaded.")
            return
        self.send_response(200)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(response)))
        self.end_headers()
        self.wfile.write(response)


def main():
    host = os.environ.get("WARSTATUS_HOST", "0.0.0.0")
    port = int(os.environ.get("PORT", os.environ.get("WARSTATUS_PORT", "8000")))
    server = ThreadingHTTPServer((host, port), WarStatusHandler)
    print("WarStatus available at http://{}:{}".format(host, port))
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping WarStatus.")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
