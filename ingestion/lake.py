"""Sync the local DuckDB (data/kpc.duckdb) with the lakehouse: DuckLake, catalog in Neon, files in the Hugging Face bucket.

    python ingestion/lake.py pull [--force]   lake -> local file (CI does this first; locally it refuses to overwrite)
    python ingestion/lake.py push             local file -> lake, plus a raw parquet copy of the new rows
    python ingestion/lake.py status           row counts in the lake

Why pull/push: DuckLake has no primary keys and no ON CONFLICT, which scrape.py / check.py rely on,
so they keep running on the local file and this script moves the data in and out.
"""
import argparse
from datetime import datetime, timezone
from pathlib import Path

import duckdb

import config
import db

tables = [db.table, "search", "checks", "status", "log"]


def q(text):
    return text.replace("'", "''")


def connect(con=None):
    """Open DuckDB (or use the one given) with the bucket credentials and attach the lakehouse as `lake`."""
    con = con or duckdb.connect()
    for extension in ("ducklake", "postgres", "httpfs"):
        con.execute(f"install {extension}")
        con.execute(f"load {extension}")
    con.execute(f"""
        create or replace secret hf (
            type s3, key_id '{q(config.HF_S3_KEY_ID)}', secret '{q(config.HF_S3_SECRET)}',
            endpoint 's3.hf.co/{q(config.HF_NAMESPACE)}', region 'us-east-1', url_style 'path'
        )
    """)
    # own folder in the bucket and own catalog schema; limit 0 = always write parquet files
    con.execute(f"""
        attach 'ducklake:postgres:{q(config.PG_CATALOG)}' as lake (
            data_path 's3://{q(config.HF_BUCKET)}/{config.LAKE_PREFIX}',
            metadata_schema '{config.CATALOG_SCHEMA}',
            data_inlining_row_limit 0
        )
    """)
    return con


def lake_tables(con):
    rows = con.execute(
        "select table_name from information_schema.tables where table_catalog = 'lake' and table_schema = 'main'"
    ).fetchall()
    return {r[0] for r in rows}


def count(con, name):
    return con.execute(f"select count(*) from {name}").fetchone()[0]


def pull(force):
    if db.db_path.exists():
        if not force:
            raise SystemExit(
                f"{db.db_path} already exists. After CI runs it is out of date: use `pull --force` to replace it "
                "(anything you scraped locally and did not push will be lost)."
            )
        db.db_path.unlink()
        Path(str(db.db_path) + ".wal").unlink(missing_ok=True)
    con = db.connect()                       # creates the tables, primary keys and the listings view
    connect(con)
    existing = lake_tables(con)
    if not existing:
        print("The lake is empty, starting with a fresh local database.")
        return
    for t in tables:
        if t in existing:
            con.execute(f"insert into main.{t} by name select * from lake.{t}")
            print(f"pulled {t}: {count(con, 'main.' + t):,} rows")
    con.close()


def raw_path(name, run_time):
    return (f"s3://{config.HF_BUCKET}/{config.RAW_PREFIX}{name}/year={run_time:%Y}/month={run_time:%m}/"
            f"day={run_time:%d}/{name}_{run_time:%Y%m%d%H%M%S}.parquet")


def push():
    if not db.db_path.exists():
        raise SystemExit(f"{db.db_path} not found, nothing to push.")
    run_time = datetime.now(timezone.utc)
    con = connect()
    con.execute(f"attach '{q(str(db.db_path))}' as local (read_only)")
    for t in tables:                         # empty copies with the same columns
        con.execute(f"create table if not exists lake.{t} as select * from local.main.{t} where false")

    lake_run = con.execute("select coalesce(max(run_id), 0) from lake.log").fetchone()[0]
    local_run = con.execute("select coalesce(max(run_id), 0) from local.main.log").fetchone()[0]
    if lake_run > local_run:
        raise SystemExit(
            f"The lake has runs up to #{lake_run} but your local file only up to #{local_run}. "
            "CI pushed since you last pulled. Run `pull --force`, then redo your local work."
        )

    t = db.table
    con.execute(
        f"create temp table new_listings as select l.* from local.main.{t} l "
        f"where l.listing_id not in (select listing_id from lake.{t})"
    )
    con.execute(
        "create temp table new_checks as select c.* from local.main.checks c where not exists "
        "(select 1 from lake.checks x where x.listing_id = c.listing_id and x.checked_at = c.checked_at)"
    )

    # raw layer first: the new rows exactly as scraped, one parquet file per run
    for name, temp in ((t, "new_listings"), ("checks", "new_checks")):
        n = count(con, temp)
        if n:
            con.execute(f"copy (select * from {temp}) to '{q(raw_path(name, run_time))}' (format parquet)")
        print(f"raw {name}: {n:,} new rows")

    # lakehouse layer, all or nothing
    con.execute("begin")
    try:
        con.execute(f"insert into lake.{t} by name select * from new_listings")
        con.execute("insert into lake.checks by name select * from new_checks")
        for name in ("search", "status", "log"):      # small rebuilt tables: lake becomes a copy of local
            con.execute(f"delete from lake.{name}")
            n = con.execute(f"insert into lake.{name} by name select * from local.main.{name}").fetchone()[0]
            print(f"lake {name}: {n:,} rows (replaced)")
        con.execute("commit")
    except Exception:
        con.execute("rollback")
        raise
    con.execute("detach lake")
    con.close()
    print("push done.")


def status():
    con = connect()
    existing = lake_tables(con)
    if not existing:
        print("The lake is empty.")
    for t in tables:
        if t in existing:
            print(f"{t}: {count(con, 'lake.' + t):,} rows")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=["pull", "push", "status"])
    ap.add_argument("--force", action="store_true", help="pull: replace an existing local database")
    args = ap.parse_args()
    {"pull": lambda: pull(args.force), "push": push, "status": status}[args.command]()
