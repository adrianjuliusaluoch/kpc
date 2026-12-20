# One-off: drop the log table from the lake and delete its files. The listings table is not touched.
#   python ingestion/drop_log.py          shows what it would do
#   python ingestion/drop_log.py --run    does it
import sys

import config
import lake
import storage

TABLE = "log"                                     # fixed on purpose: this script only ever drops this table
PREFIX = f"{config.LAKE_PREFIX}main/{TABLE}/"


def files_in_bucket():
    pages = storage.client().get_paginator("list_objects_v2").paginate(Bucket=config.HF_BUCKET, Prefix=PREFIX)
    return sum(len(p.get("Contents", [])) for p in pages)


if __name__ == "__main__":
    run = "--run" in sys.argv
    con = lake.connect()
    listings_before = lake.count(con, "lake.listings")
    print(f"listings: {listings_before:,} rows")
    print(f"files under {PREFIX}: {files_in_bucket()}")
    if not run:
        print("dry run: add --run to drop the table and delete its files")
        sys.exit(0)

    # 1. remove the table from the catalog
    con.execute(f"drop table if exists lake.{TABLE}")
    # 2. its files are still used by older snapshots, so expire those, then delete what nothing uses any more
    print(con.execute("call ducklake_expire_snapshots('lake', older_than => now())").fetchall())
    deleted = con.execute("call ducklake_cleanup_old_files('lake', cleanup_all => true)").fetchall()
    print(f"deleted {len(deleted)} files")

    print(f"files under {PREFIX}: {files_in_bucket()}")
    listings_after = lake.count(con, "lake.listings")
    print(f"listings: {listings_after:,} rows")
    if listings_after != listings_before:
        raise SystemExit("the listings count changed: check the lake")
