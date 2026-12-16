"""The database: where it lives, its tables, and the one piece of logic shared by both scripts (building `status`).

    kenya_property_centre   raw listing details, one row per listing, first-seen snapshot, insert-only
    search                  which search (buy / rent / let) each listing was found in
    checks                  append-only log of every ping of a listing (the evidence behind status)
    status                  one row per listing, rebuilt from checks: status, when it changed, days in market
    log                     one row per run
    listings                view: kenya_property_centre joined to status
(`checks` is plural because CHECK is an SQL keyword and a table called `check` needs quotes everywhere.)
"""
import time
from datetime import datetime
from pathlib import Path

import duckdb

root = Path(__file__).resolve().parent.parent          # the kenya-property-centre folder
db_path = root / "data" / "kpc.duckdb"

table = "kenya_property_centre"

# every value is text exactly as the site shows it; only the id, photo count and scrape time are not
columns = {
    # identity
    "listing_id": "BIGINT", "reference_id": "VARCHAR", "url": "VARCHAR", "advertiser_ref": "VARCHAR",
    # what it is
    "title": "VARCHAR", "listing_kind": "VARCHAR", "property_type": "VARCHAR", "tier": "VARCHAR",
    "description": "VARCHAR",
    # where, and the price
    "location": "VARCHAR", "price": "VARCHAR",
    # the property
    "bedrooms": "VARCHAR", "bathrooms": "VARCHAR", "toilets": "VARCHAR", "parking": "VARCHAR",
    "furnishing": "VARCHAR", "service": "VARCHAR", "plot_size": "VARCHAR", "built_up_area": "VARCHAR",
    "features_interior": "VARCHAR", "features_power": "VARCHAR", "features_security": "VARCHAR",
    "features_outdoor": "VARCHAR",
    # the posting
    "posted_date": "VARCHAR", "views": "VARCHAR", "photo_count": "INTEGER",
    # the agency
    "agency_name": "VARCHAR", "agency_url": "VARCHAR", "agency_location": "VARCHAR", "agency_member_since": "VARCHAR",
    # lineage
    "scraped_at": "TIMESTAMP",
}


def connect():
    db_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        con = duckdb.connect(str(db_path))
    except duckdb.IOException as error:
        if "lock" not in str(error).lower():
            raise
        raise SystemExit(
            f"{db_path.name} is open in another program (a notebook?), so this script can't write to it.\n"
            "Close that connection (con.close(), or restart the notebook kernel) and run the script again.")
    setup(con)
    return con


def setup(con):
    cols = ", ".join(f"{name} {kind}" for name, kind in columns.items())
    con.execute(f"CREATE TABLE IF NOT EXISTS {table} ({cols}, PRIMARY KEY (listing_id))")
    con.execute("""CREATE TABLE IF NOT EXISTS search (
        listing_id BIGINT, search VARCHAR, first_seen_at TIMESTAMP, last_seen_at TIMESTAMP,
        PRIMARY KEY (listing_id, search))""")
    con.execute("""CREATE TABLE IF NOT EXISTS checks (
        listing_id BIGINT, checked_at TIMESTAMP, http_status INTEGER, result VARCHAR)""")
    con.execute("""CREATE TABLE IF NOT EXISTS status (
        listing_id BIGINT PRIMARY KEY, status VARCHAR, status_changed_on DATE, last_active_on DATE,
        last_checked_on DATE, days_in_market INTEGER)""")
    con.execute("""CREATE TABLE IF NOT EXISTS log (
        run_id INTEGER PRIMARY KEY, script VARCHAR, partition VARCHAR, started_at TIMESTAMP, finished_at TIMESTAMP,
        pages_read INTEGER, new_listings INTEGER, checked INTEGER, removed INTEGER,
        site_total INTEGER, ended_at_page INTEGER, outcome VARCHAR)""")
    con.execute("""CREATE OR REPLACE VIEW listings AS
        SELECT k.*, s.* EXCLUDE (listing_id)
        FROM kenya_property_centre AS k LEFT JOIN status AS s USING (listing_id)""")
    # a run that was stopped with Ctrl+C or a crash never wrote its ending
    con.execute("UPDATE log SET outcome = 'interrupted' WHERE outcome = 'running'")


# ---------------------------------------------------------------- the raw table and its neighbours
def insert_listings(con, rows):
    # insert-only: a listing that is already there is left exactly as it was (so re-running is safe)
    if rows:
        names = list(columns)
        con.executemany(
            f"INSERT INTO {table} ({', '.join(names)}) VALUES ({', '.join('?' * len(names))}) "
            "ON CONFLICT (listing_id) DO NOTHING",
            [[row.get(name) for name in names] for row in rows])


def record_search(con, listing_ids, search):
    # the listings seen on a results page: first time seen in this search, and the latest time
    now = datetime.now()
    if listing_ids:
        con.executemany(
            "INSERT INTO search VALUES (?, ?, ?, ?) "
            "ON CONFLICT (listing_id, search) DO UPDATE SET last_seen_at = excluded.last_seen_at",
            [[i, search, now, now] for i in listing_ids])


def log_checks(con, rows):
    # rows: (listing_id, checked_at, http_status, result); only clear answers are kept
    rows = [r for r in rows if r[3] is not None]
    if rows:
        con.executemany("INSERT INTO checks VALUES (?, ?, ?, ?)", rows)
    return len(rows)


# ---------------------------------------------------------------- runs
def start_run(con, script, partition):
    run_id = con.execute("SELECT coalesce(max(run_id), 0) + 1 FROM log").fetchone()[0]
    con.execute("INSERT INTO log (run_id, script, partition, started_at, outcome) VALUES (?, ?, ?, ?, 'running')",
                [run_id, script, partition, datetime.now()])
    return run_id


def finish_run(con, run_id, outcome, **fields):
    # fields: pages_read, new_listings, checked, removed, site_total, ended_at_page
    sets = ", ".join(f"{name} = ?" for name in fields)
    con.execute(f"UPDATE log SET finished_at = ?, outcome = ?{', ' + sets if sets else ''} WHERE run_id = ?",
                [datetime.now(), outcome, *fields.values(), run_id])


def last_finished(con, script, partition):
    return con.execute("SELECT max(finished_at) FROM log WHERE script = ? AND partition = ? AND outcome = 'finished'",
                       [script, partition]).fetchone()[0]


# ---------------------------------------------------------------- status
def rebuild_status(con):
    """Rebuild `status` from `checks` (and posted_date). Safe to run any number of times: same checks, same result.

    status             the result of the latest check ('active' or 'removed')
    status_changed_on  when it last changed: the date of the first check of the latest run of identical answers.
                       NULL when it has never changed (an active listing that has only ever been seen active)
    last_active_on     the last check that found it live (with status_changed_on this brackets the real removal)
    last_checked_on    the latest check
    days_in_market     posted_date to the date it was found removed, or to the latest check if it is still active
    """
    con.execute("BEGIN")
    con.execute("DELETE FROM status")
    con.execute(f"""
        INSERT INTO status
        WITH ordered AS (
            SELECT listing_id, checked_at, result,
                   lag(result) OVER (PARTITION BY listing_id ORDER BY checked_at) AS previous
            FROM checks WHERE result IS NOT NULL
        ), streaks AS (
            SELECT *, sum(CASE WHEN previous IS DISTINCT FROM result THEN 1 ELSE 0 END)
                      OVER (PARTITION BY listing_id ORDER BY checked_at) AS streak
            FROM ordered
        ), latest AS (
            SELECT listing_id, max(streak) AS streaks, max(checked_at) AS last_checked_at,
                   arg_max(result, checked_at) AS status,
                   max(checked_at) FILTER (WHERE result = 'active') AS last_active_at
            FROM streaks GROUP BY listing_id
        ), since AS (
            SELECT s.listing_id, min(s.checked_at) AS streak_start
            FROM streaks AS s JOIN latest AS l ON l.listing_id = s.listing_id AND s.streak = l.streaks
            GROUP BY s.listing_id
        ), posted AS (
            SELECT listing_id,
                   coalesce(try_strptime(posted_date, '%d %b %Y'), try_strptime(posted_date, '%-d %b %Y'))::DATE AS posted_on
            FROM {table}
        )
        SELECT p.listing_id, l.status,
               CASE WHEN l.streaks > 1 THEN sn.streak_start::DATE END,
               l.last_active_at::DATE,
               l.last_checked_at::DATE,
               date_diff('day', p.posted_on,
                         CASE WHEN l.status = 'removed' THEN sn.streak_start::DATE ELSE l.last_checked_at::DATE END)
        FROM posted AS p
        JOIN latest AS l USING (listing_id)
        JOIN since AS sn USING (listing_id)""")
    con.execute("COMMIT")