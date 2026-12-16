"""Talking to the site: one polite session per thread, and the three things both scripts do with it."""
import random
import threading
import time
from datetime import datetime

import requests

from parser import parse_detail

# ---------------------------------------------------------------- settings
delay_seconds = (0.5, 1.5)     # a short random pause before each request, to go easy on the site
not_found_text = "find that page"     # the site's message: "We can't find that page."
headers = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
                  "Chrome/131.0 Safari/537.36",
    "Accept-Language": "en-GB,en;q=0.9",
}

local = threading.local()
blocked = threading.Event()      # set when the site answers 403 or 429: the run stops


def session():
    # one connection pool per thread
    if not hasattr(local, "session"):
        local.session = requests.Session()
        local.session.headers.update(headers)
    return local.session


def get(url, tries=3):
    # returns (200, html, final_url) for a live page, (404, None, url) for a removed one,
    # and (None, None, None) when the site didn't give a clear answer (timeouts, 5xx, blocked): try again next run
    if blocked.is_set():
        return None, None, None
    for attempt in range(tries):
        time.sleep(random.uniform(*delay_seconds))
        try:
            response = session().get(url, timeout=30)
        except requests.RequestException as error:
            print(f"  {error.__class__.__name__} on {url}")
        else:
            if response.status_code in (403, 429):
                print(f"  got {response.status_code} from {url}: the site is blocking or slowing us down, stopping")
                blocked.set()
                return None, None, None
            missing = not_found_text in response.text.lower()
            if response.status_code == 200 and not missing:
                return 200, response.text, response.url
            if response.status_code in (404, 410) or missing:
                return 404, None, response.url
            print(f"  got {response.status_code} from {url}")
        if attempt < tries - 1:
            time.sleep(5 * (attempt + 1))
    return None, None, None


def result_of(listing_id, code, final_url):
    # "active", "removed", or None when there was no clear answer
    if code == 404:
        return "removed"
    if code == 200:
        # a removed listing that redirects to a search page is not live
        return "active" if str(listing_id) in (final_url or "") else "removed"
    return None


def fetch_listing(card):
    # runs in a worker thread: open one listing page and read it. Returns (card, detail, http_status, result);
    # detail is None unless the listing is live and its page was read
    code, html, final_url = get(card["url"])
    result = result_of(card["listing_id"], code, final_url)
    detail = parse_detail(html, card["url"]) if result == "active" else None
    return card, detail, code, result


def ping(listing):
    # runs in a worker thread: is this listing still up? Nothing is read or kept from the page.
    listing_id, url = listing
    code, _, final_url = get(url, tries=2)
    return listing_id, datetime.now(), code, result_of(listing_id, code, final_url)
