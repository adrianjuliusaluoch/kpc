"""One-off: load the old local DuckDB file into the empty lake.

    python ingestion/seed.py [path-to-duckdb-file]      default data/kpc.duckdb

Copies the listings (the old table kenya_property_centre becomes `listings`). The old `search`, `checks` and `status`
tables are not loaded into the lake: they are saved once as raw parquet files under raw/<lake>/archive/, so the
history is kept but nothing uses it. Run the reset workflow first; this refuses to load into a lake that already
has listings.
"""
import sys
from datetime import datetime, timezone
from pathlib import Path

import lake
import schema

old_table = "kenya_property_centre"       # what the table was called in the old local database


def main(path):
    if not Path(path).exists():
        raise SystemExit(f"{path} not found")
    run_time = datetime.now(timezone.utc)
    t = schema.table
    cols = ", ".join(schema.columns)

    con = lake.connect()
    lake.create_tables(con)
    if lake.count(con, f"lake.{t}"):
        raise SystemExit("The lake already has listings. Run the reset workflow first, then seed.")
    con.execute(f"attach '{lake.q(str(path))}' as old (read_only)")
    print(f"old database: {lake.count(con, f'old.main.{old_table}'):,} listings")

    con.execute(f"copy (select {cols} from old.main.{old_table}) "
                f"to '{lake.q(lake.raw_path(t, run_time))}' (format parquet)")
    con.execute("begin")
    con.execute(f"insert into lake.{t} ({cols}) select {cols} from old.main.{old_table}")
    con.execute("commit")

    for name in ("search", "checks", "status"):            # history kept as files, not as lake tables
        target = lake.archive_path(name, run_time)
        con.execute(f"copy (select * from old.main.{name}) to '{lake.q(target)}' (format parquet)")
        print(f"archived {name}")

    for name in schema.tables:
        print(f"lake {name}: {lake.count(con, 'lake.' + name):,} rows")
    con.close()


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "data/kpc.duckdb")
