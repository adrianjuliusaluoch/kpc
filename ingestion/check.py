"""Re-check the listings already saved: are they still up? (scrape.py only collects; this is the slow part.)

    python ingestion/check.py                 # every search, up to 1000 listings
    python ingestion/check.py rent            # only listings found in the rent search
    python ingestion/check.py rent let        # two searches
    python ingestion/check.py rent --limit 300
    python ingestion/check.py all --limit 100000     # everything that is due
    python ingestion/check.py rent --hours 48        # only listings not checked for 48 hours (default 20)
    python ingestion/check.py rent --include-removed # also look again at listings already found removed

Each listing is pinged at the url saved in kenya_property_centre; nothing is read from the page and no page is kept.
Every clear answer is appended to `checks` (timeouts and errors are not, so those listings are tried again next time),
then `status` is rebuilt. The partition is a search (buy / rent / let), taken from the `search` table; a listing
checked within the last --hours is left alone, so repeating a command straight away does almost nothing.
The listings checked longest ago go first.
"""
import argparse
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

import db
import web
from scrape import searches, workers

default_limit = 1000           # listings checked per run when you don't say
default_hours = 20             # a listing checked more recently than this is left alone


def main(chosen, limit, hours, include_removed):
    started = time.time()
    con = db.connect()
    partition = "+".join(chosen) if chosen else "all"
    print(f"partition {partition}")
    previous = db.last_finished(con, "check", partition)
    print(f"  last finished check of this partition: "
          + (f"{previous:%Y-%m-%d %H:%M} ({(datetime.now() - previous).days} days ago)" if previous else "never"))

    in_search = "TRUE" if not chosen else \
        f"k.listing_id IN (SELECT listing_id FROM search WHERE search IN ({', '.join('?' * len(chosen))}))"
    due = con.execute(f"""
        WITH last AS (SELECT listing_id, max(checked_at) AS last_at, arg_max(result, checked_at) AS last_result
                      FROM checks GROUP BY listing_id)
        SELECT k.listing_id, k.url FROM {db.table} AS k LEFT JOIN last AS l USING (listing_id)
        WHERE k.url IS NOT NULL AND {in_search}
          AND (l.last_at IS NULL OR l.last_at < ?)
          AND (? OR l.last_result IS DISTINCT FROM 'removed')
        ORDER BY l.last_at NULLS FIRST LIMIT ?""",
        [*chosen, datetime.now() - timedelta(hours=hours), include_removed, limit]).fetchall()
    in_partition = con.execute(f"SELECT count(*) FROM {db.table} AS k WHERE {in_search}", chosen).fetchone()[0]
    print(f"  {in_partition} listings in this partition, {len(due)} to check now")

    run_id = db.start_run(con, "check", partition)
    results, outcome = [], "interrupted"
    try:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            results = list(pool.map(web.ping, due))
        outcome = "finished" if not web.blocked.is_set() else "stopped"
    finally:
        logged = db.log_checks(con, results)
        removed = sum(1 for r in results if r[3] == "removed")
        db.finish_run(con, run_id, outcome, checked=logged, removed=removed)
        db.rebuild_status(con)

    print(f"\ndone in {time.time() - started:.0f}s: {sum(1 for r in results if r[3] == 'active')} still up, "
          f"{removed} removed, {len(results) - logged} no clear answer (checked again next time)")
    print(con.execute("SELECT status, count(*) AS listings FROM status GROUP BY status ORDER BY status").fetchall())
    if outcome == "stopped":
        print("stopped early because the site blocked us; run it again later")
    con.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Re-check saved Kenya Property Centre listings")
    parser.add_argument("searches", nargs="*", help=f"searches to check ({', '.join(searches)}); none or 'all' means all")
    parser.add_argument("--limit", type=int, default=default_limit, help="listings to check this run")
    parser.add_argument("--hours", type=float, default=default_hours,
                        help="leave alone listings checked more recently than this")
    parser.add_argument("--include-removed", action="store_true", help="also check listings already found removed")
    args = parser.parse_args()
    words = [w.lower() for w in args.searches if w.lower() != "all"]
    for w in words:
        if w not in searches:
            raise SystemExit(f"don't know {w!r}: the searches are {', '.join(searches)}")
    main(list(dict.fromkeys(words)), args.limit, args.hours, args.include_removed)
