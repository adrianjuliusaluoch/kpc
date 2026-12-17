"""Kenya Property Centre scrape: reads the pages of the searches and sort orders you pick and saves the new listings
to the lake.

    python ingestion/scrape.py                  # everything: buy, rent and let, all five sorts
    python ingestion/scrape.py rent 2           # rent, sort 2 (most recent)
    python ingestion/scrape.py 2 --pages 5      # all three searches, sort 2, first 5 pages: the daily run
    python ingestion/scrape.py buy 1 4          # buy, sorts 1 and 4

Searches: buy (for sale), rent (for rent), let (short let). Flats and houses, Nairobi.
Sorts: 1 default, 2 most recent, 3 highest price, 4 lowest price, 5 verification status.

The site only serves the first 50 pages (about 1,000 listings) of any search. For each search and sort the script
walks the pages it can get. Listings already in the lake are skipped (a page of known listings costs one quick
request); new ones are opened and saved. Nothing is re-checked or updated afterwards: a listing is saved once,
as it was when first seen. Re-running is safe.
"""
import argparse
import math
import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

import lake
import schema
import web
from parser import parse_list_page

# ---------------------------------------------------------------- settings
# the searches (flats & houses in Nairobi). The script adds &sort=N&page=N to each address.
searches = {
    "buy": "https://kenyapropertycentre.com/for-sale/nairobi?t=1%2C2",
    "rent": "https://kenyapropertycentre.com/for-rent/nairobi/?t=1%2C2&selectedLoc=1&q=for-rent+nairobi",
    "let": "https://kenyapropertycentre.com/for-rent/short-let/nairobi?t=1%2C2",
}
sorts = {1: "default", 2: "most recent", 3: "highest price", 4: "lowest price", 5: "verification status"}
max_pages = 100                # safety limit per partition; the site itself stops at page 50
workers = 5                    # listing pages downloaded at the same time


# ---------------------------------------------------------------- reading results pages
def total_in(html):
    # the page title says how many listings the search has: "Flats & Houses for Rent in Nairobi (3,591 available)"
    found = re.search(r"\(([\d,]+)\s+available\)", html or "")
    return int(found.group(1).replace(",", "")) if found else None


def read_page(url, n):
    # ("ok", cards, total), ("end", [], None) when the sort has run out,
    # or ("stop", [], None) when the site gave no clear answer
    code, html, _ = web.get(f"{url}{'&' if '?' in url else '?'}page={n}")
    if code == 404:
        return "end", [], None
    if code != 200:
        return "stop", [], None
    cards = parse_list_page(html)
    return ("ok", cards, total_in(html)) if cards else ("end", [], None)


def page_is_repeat(cards, seen):
    # a page past the end can show listings we already read in this run
    return bool(cards) and all(c["listing_id"] in seen for c in cards)


def build_row(card, detail):
    # the listing page is the source; the only thing the results card knows that the page doesn't is the photo count
    row = {name: detail.get(name) for name in schema.columns}
    row["photo_count"] = card.get("photo_count")
    row["scraped_at"] = datetime.now()
    return row


def take(pool, search, cards, known, tried, saved):
    """Open the listings on this page that we don't have and keep them. Returns how many were kept."""
    fresh = [c for c in cards if c["listing_id"] not in known and c["listing_id"] not in tried]
    added = 0
    for card, detail, code, result in pool.map(web.fetch_listing, fresh):
        tried.add(card["listing_id"])
        if detail is not None:                      # a listing whose page failed gets no row: it is retried next run
            saved["listings"].append(build_row(card, detail))
            saved["search"].append({"listing_id": card["listing_id"], "search": search, "found_at": datetime.now()})
            known.add(card["listing_id"])
            added += 1
    return added


# ---------------------------------------------------------------- run
def crawl(pool, search, sort, known, tried, pages_limit, saved):
    """Walk the pages of one search in one sort. Returns a summary dict."""
    url = f"{searches[search]}&sort={sort}"
    partition = f"{search}/{sort}"
    print(f"\n{partition} ({sorts[sort]})")
    started = datetime.now()
    seen, new, pages_read, last_ok, total, last_page = set(), 0, 0, 0, None, None
    outcome = "interrupted"
    try:
        outcome = "finished"
        for n in range(1, pages_limit + 1):
            status, cards, found = read_page(url, n)
            if status == "stop":
                outcome = "stopped"
                break
            if status == "end" or page_is_repeat(cards, seen):
                print(f"  the site has no page {n}: this sort ends at page {last_ok}")
                break
            pages_read += 1
            last_ok = n
            if n == 1 and found:
                total, last_page = found, math.ceil(found / len(cards))
                print(f"  the site lists {total} listings: about {last_page} pages")
            added = take(pool, search, cards, known, tried, saved)
            seen.update(c["listing_id"] for c in cards)
            new += added
            of = f" of about {last_page}" if last_page else ""
            print(f"  page {n}{of}: {len(cards)} cards, {added} new" if added
                  else f"  page {n}{of}: {len(cards)} cards, all already saved")
            if web.blocked.is_set():
                outcome = "stopped"
                break
    except BaseException:
        outcome = "interrupted"
        raise
    finally:
        saved["log"].append({"started_at": started, "search_sort": partition, "pages_read": pages_read,
                             "new_listings": new, "site_total": total, "ended_at_page": last_ok, "outcome": outcome})
    return {"partition": partition, "pages": pages_read, "new": new, "end_page": last_ok, "outcome": outcome,
            "seen": len(seen)}


def main(chosen_searches, chosen_sorts, pages_limit=max_pages):
    started = time.time()
    con = lake.connect()
    lake.create_tables(con)
    known = lake.known_ids(con)
    tried = set()            # listings opened in this run (so one that fails is not retried over and over)
    saved = {"listings": [], "search": [], "log": []}
    print(f"{len(known)} listings in the lake; reading {', '.join(chosen_searches)}, "
          f"sorts {', '.join(map(str, chosen_sorts))}")

    summaries = []
    try:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            for search in chosen_searches:
                for sort in chosen_sorts:
                    if web.blocked.is_set():
                        break
                    summaries.append(crawl(pool, search, sort, known, tried, pages_limit, saved))
                    if summaries[-1]["outcome"] != "finished":
                        break
    finally:
        added = lake.save(con, saved)      # whatever was collected is saved, even after an error
        con.close()

    print(f"\ndone in {time.time() - started:.0f}s: {added} new listings saved, {len(known)} in the lake")
    for s in summaries:
        print(f"  {s['partition']}: {s['pages']} pages read, {s['seen']} listings, {s['new']} new, "
              + (f"ends at page {s['end_page']}" if s["outcome"] == "finished" else s["outcome"]))
    if web.blocked.is_set() or any(s["outcome"] != "finished" for s in summaries):
        print("stopped early because the site did not answer or blocked us; run it again later")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Kenya Property Centre scrape")
    parser.add_argument("what", nargs="*", help="searches (buy, rent, let) and sorts (1-5), in any order; "
                                                "none given means all of them")
    parser.add_argument("--pages", type=int, default=max_pages, help="stop each sort after this many pages")
    args = parser.parse_args()
    chosen_searches, chosen_sorts = [], []
    for word in args.what:
        if word.lower() in searches:
            chosen_searches.append(word.lower())
        elif word.isdigit() and int(word) in sorts:
            chosen_sorts.append(int(word))
        elif word.lower() != "all":
            raise SystemExit(f"don't know {word!r}: searches are {', '.join(searches)}; sorts are "
                             + ", ".join(f"{k} {v}" for k, v in sorts.items()))
    main(list(dict.fromkeys(chosen_searches)) or list(searches),
         list(dict.fromkeys(chosen_sorts)) or list(sorts), args.pages)
