"""Fill in agency columns that were left empty: listings by developers or property owners, scraped before the parser
knew their profile links (/developers/..., /property-owners/...).

    python ingestion/repair_agency.py          # up to 2000 listings
    python ingestion/repair_agency.py 300      # any number

It re-opens each listing that has no agency_url and sets agency_name, agency_url, agency_location and
agency_member_since from the "Marketed by" box. Nothing else in the row is touched, and it is safe to repeat.
Listings whose page has no agency link even now are listed at the end, so you can look at them with inspect_listing.py.
"""
import argparse
import time
from concurrent.futures import ThreadPoolExecutor

import db
import web
from parser import parse_detail
from scrape import workers

fields = ["agency_name", "agency_url", "agency_location", "agency_member_since"]


def read(item):
    # runs in a worker thread
    listing_id, url = item
    code, html, _ = web.get(url, tries=2)
    if code == 404:
        return listing_id, url, "removed", None
    if code != 200:
        return listing_id, url, "unclear", None
    detail = parse_detail(html, url)
    return listing_id, url, ("found" if detail["agency_url"] else "no link"), detail


def main(limit):
    started = time.time()
    con = db.connect()
    todo = con.execute(f"""SELECT listing_id, url FROM {db.table}
                           WHERE agency_url IS NULL AND url IS NOT NULL ORDER BY listing_id DESC LIMIT ?""",
                       [limit]).fetchall()
    print(f"{len(todo)} listings without an agency_url")
    with ThreadPoolExecutor(max_workers=workers) as pool:
        results = list(pool.map(read, todo))
    fixed = [(r[3], r[0]) for r in results if r[2] == "found"]
    con.executemany(f"UPDATE {db.table} SET agency_name = ?, agency_url = ?, agency_location = ?, "
                    "agency_member_since = ? WHERE listing_id = ?",
                    [[d["agency_name"], d["agency_url"], d["agency_location"], d["agency_member_since"], i]
                     for d, i in fixed])
    count = lambda kind: sum(1 for r in results if r[2] == kind)
    print(f"done in {time.time() - started:.0f}s: {len(fixed)} fixed, {count('no link')} still without a link, "
          f"{count('removed')} removed, {count('unclear')} no clear answer (run again later)")
    for listing_id, url, kind, _ in [r for r in results if r[2] == "no link"][:10]:
        print(f"  no agency link on {listing_id}: {url}")
    con.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Fill in empty agency columns")
    parser.add_argument("limit", nargs="?", type=int, default=2000, help="listings to repair this run")
    main(parser.parse_args().limit)