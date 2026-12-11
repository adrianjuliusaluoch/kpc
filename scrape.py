"""Daily run for Kenya Property Centre:
  1. fetch the first results pages and open every listing on them -> kenya_property_centre
  2. ping every listing already in the table that is not removed yet -> listing_checks (append only)
  3. update status and days_on_market in kenya_property_centre from those checks

    python scrape.py
"""
import os
import random
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

import duckdb
import requests

from parser import parse_detail, parse_list_page

# ---------------------------------------------------------------- settings
list_url = "https://kenyapropertycentre.com/for-rent/nairobi?t=1,2"   # flats & houses for rent in Nairobi
pages = int(os.environ.get("PAGES", 25))     # a full sweep: PAGES=1000 (it stops by itself after the last page)
keep_raw_html = os.environ.get("KEEP_RAW", "1") == "1"    # the Actions run turns this off: thousands of HTML files
workers = 5                    # pages downloaded at the same time
delay_seconds = (0.5, 1.5)     # a short random pause before each request, to go easy on the site
db_path = "kpc.duckdb"
table = "kenya_property_centre"
checks_table = "listing_checks"
raw_dir = Path("raw")          # every page is also kept as .html, so you can re-parse later without re-downloading
not_found_text = "find that page"     # the site's message: "We can't find that page."

headers = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
                  "Chrome/131.0 Safari/537.36",
    "Accept-Language": "en-GB,en;q=0.9",
}

# every scraped value is text exactly as the site shows it; only the id and photo count are numbers
columns = {
    "listing_id": "BIGINT", "url": "VARCHAR", "title": "VARCHAR", "tier": "VARCHAR", "listing_kind": "VARCHAR",
    "property_type": "VARCHAR", "location": "VARCHAR", "price": "VARCHAR",
    "bedrooms": "VARCHAR", "bathrooms": "VARCHAR", "toilets": "VARCHAR", "parking": "VARCHAR",
    "furnishing": "VARCHAR", "service": "VARCHAR", "plot_size": "VARCHAR", "built_up_area": "VARCHAR", "description": "VARCHAR",
    "features_interior": "VARCHAR", "features_power": "VARCHAR", "features_security": "VARCHAR",
    "features_outdoor": "VARCHAR", "reference_id": "VARCHAR", "advertiser_ref": "VARCHAR",
    "posted_date": "VARCHAR", "views": "VARCHAR", "photo_count": "INTEGER",
    "agency_name": "VARCHAR", "agency_url": "VARCHAR", "agency_location": "VARCHAR",
    "agency_member_since": "VARCHAR", "scraped_at": "TIMESTAMP",
    "status": "VARCHAR", "days_on_market": "INTEGER",       # worked out from listing_checks at the end of each run
}
scraped = [name for name in columns if name not in ("status", "days_on_market")]

# ---------------------------------------------------------------- fetching
local = threading.local()


def session():
    # one connection pool per thread
    if not hasattr(local, "session"):
        local.session = requests.Session()
        local.session.headers.update(headers)
    return local.session


def get(url, tries=3):
    # returns (200, html, final_url) for a live page, (404, None, url) for a removed one,
    # and (None, None, None) when the site didn't give a clear answer (timeouts, 5xx): try again next run
    for attempt in range(tries):
        time.sleep(random.uniform(*delay_seconds))
        try:
            response = session().get(url, timeout=30)
            missing = not_found_text in response.text.lower()
            if response.status_code == 200 and not missing:
                return 200, response.text, response.url
            if response.status_code in (404, 410) or missing:
                return 404, None, response.url
            print(f"  got {response.status_code} from {url}")
        except requests.RequestException as error:
            print(f"  {error.__class__.__name__} on {url}")
        if attempt < tries - 1:
            time.sleep(5 * (attempt + 1))
    return None, None, None


def keep_raw(folder, name, html):
    if not keep_raw_html:
        return
    path = raw_dir / folder
    path.mkdir(parents=True, exist_ok=True)
    (path / name).write_text(html, encoding="utf-8")


def result_of(listing_id, code, final_url):
    # "active", "removed", or None when there was no clear answer
    if code == 404:
        return "removed"
    if code == 200:
        # a removed listing that redirects to a search page is not live
        return "active" if str(listing_id) in (final_url or "") else "removed"
    return None


def fetch_listing(card):
    # runs in a worker thread: download and parse one listing page (no database work here)
    code, html, final_url = get(card["url"])
    result = result_of(card["listing_id"], code, final_url)
    detail = None
    if result == "active":
        keep_raw("detail", f"{card['listing_id']}.html", html)
        detail = parse_detail(html, card["url"])
    return card, detail, code, result


def ping(listing):
    # runs in a worker thread: is this listing still up?
    listing_id, url = listing
    code, _, final_url = get(url, tries=2)
    return listing_id, code, result_of(listing_id, code, final_url)


def merge(card, detail):
    # the listing page wins; the card from the results page fills anything it lacks (like the photo count)
    row = {name: card.get(name) for name in scraped}
    for name in scraped:
        if detail and detail.get(name) not in (None, ""):
            row[name] = detail[name]
    row["scraped_at"] = datetime.now()
    return row


# ---------------------------------------------------------------- database
def setup(con):
    cols = ", ".join(f"{name} {kind}" for name, kind in columns.items())
    con.execute(f"CREATE TABLE IF NOT EXISTS {table} ({cols}, PRIMARY KEY (listing_id))")
    for name, kind in columns.items():          # adds status and days_on_market to a table from an earlier version
        con.execute(f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS {name} {kind}")
    con.execute(f"""CREATE TABLE IF NOT EXISTS {checks_table} (
        listing_id BIGINT, checked_at TIMESTAMP, http_status INTEGER, result VARCHAR)""")


def log_checks(con, rows):
    # rows: (listing_id, checked_at, http_status, result); only clear answers are kept
    rows = [r for r in rows if r[3] is not None]
    if rows:
        con.executemany(f"INSERT INTO {checks_table} VALUES (?, ?, ?, ?)", rows)
    return len(rows)


def update_status(con):
    # active: days from the posted date to today; removed: days from the posted date to the first check that found it gone
    posted = "coalesce(try_strptime(posted_date, '%d %b %Y'), try_strptime(posted_date, '%-d %b %Y'))::DATE"
    con.execute(f"UPDATE {table} SET status = 'active', days_on_market = date_diff('day', {posted}, current_date)")
    con.execute(f"""
        UPDATE {table} SET status = 'removed', days_on_market = date_diff('day', {posted}, gone.gone_on)
        FROM (SELECT listing_id, min(checked_at)::DATE AS gone_on
              FROM {checks_table} WHERE result = 'removed' GROUP BY listing_id) AS gone
        WHERE {table}.listing_id = gone.listing_id""")


# ---------------------------------------------------------------- run
def main():
    started = time.time()
    con = duckdb.connect(db_path)
    setup(con)
    insert = (f"INSERT OR REPLACE INTO {table} ({', '.join(scraped)}) "
              f"VALUES ({', '.join('?' * len(scraped))})")
    checked = set()          # listings that got a clear answer this run
    on_pages = set()         # every listing id seen on a results page this run

    with ThreadPoolExecutor(max_workers=workers) as pool:
        # 1. the first results pages
        for n in range(1, pages + 1):
            url = f"{list_url}&page={n}"
            print(f"page {n}: {url}")
            code, html, _ = get(url)
            if code != 200:
                print("  no page came back, stopping here")
                break
            keep_raw("list", f"page_{n:03d}.html", html)

            cards = parse_list_page(html)
            if not cards:
                print("  no listings on this page, stopping here")
                break
            if all(c["listing_id"] in on_pages for c in cards):      # a page past the end can repeat earlier ones
                print("  nothing new on this page, stopping here")
                break
            on_pages.update(c["listing_id"] for c in cards)
            new = [c for c in cards if c["listing_id"] not in checked]   # premium listings repeat on every page

            rows, checks = [], []
            for card, detail, code, result in pool.map(fetch_listing, new):
                rows.append(merge(card, detail))
                checks.append((card["listing_id"], datetime.now(), code, result))
                if result:
                    checked.add(card["listing_id"])
            con.executemany(insert, [[row[name] for name in scraped] for row in rows])
            log_checks(con, checks)
            print(f"  {len(rows)} listings saved")

        # 2. every other listing we already have that isn't known to be removed
        todo = [(i, u) for i, u in con.execute(
            f"SELECT listing_id, url FROM {table} WHERE coalesce(status, 'active') <> 'removed' AND url IS NOT NULL"
        ).fetchall() if i not in checked]
        print(f"\nchecking {len(todo)} listings from earlier runs")
        results = list(pool.map(ping, todo))
        logged = log_checks(con, [(i, datetime.now(), code, result) for i, code, result in results])
        gone = sum(1 for _, _, r in results if r == "removed")
        print(f"  {sum(1 for _, _, r in results if r == 'active')} still up, {gone} removed, "
              f"{len(results) - logged} no clear answer (checked again next run)")

    # 3. status and days on market
    update_status(con)
    print(f"\ndone in {time.time() - started:.0f}s")
    print(con.execute(f"SELECT status, count(*) AS listings FROM {table} GROUP BY status ORDER BY status").fetchall())
    print(f"{checks_table}: {con.execute(f'SELECT count(*) FROM {checks_table}').fetchone()[0]} rows")
    con.close()


if __name__ == "__main__":
    main()
