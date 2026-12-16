# Reset the lakehouse: drop the catalog schema in Neon, delete the lake files.
# --raw also deletes the raw parquet files. Not reloadable from a sheet: the site is not an archive.
import sys

import duckdb

import config
import storage

SCHEMA = config.CATALOG_SCHEMA
LAKE_PREFIX = config.LAKE_PREFIX
RAW_PREFIX = config.RAW_PREFIX

for p, start in ((LAKE_PREFIX, "lake/"), (RAW_PREFIX, "raw/")):
    if not (p.startswith(start) and p.endswith("/") and len(p) > len(start)):
        raise SystemExit(f"refusing: prefix must look like {start}<name>/, got {p!r}")


def drop_catalog_schema():
    con = duckdb.connect()
    con.execute("install postgres")
    con.execute("load postgres")
    con.execute("attach '" + config.PG_CATALOG.replace("'", "''") + "' as pg (type postgres)")
    con.execute(f"call postgres_execute('pg', 'drop schema if exists {SCHEMA} cascade')")
    con.close()
    print(f"dropped schema {SCHEMA} (if it existed)")


def delete_prefix(s3, prefix):
    keys = []
    pages = s3.get_paginator("list_objects_v2").paginate(Bucket=config.HF_BUCKET, Prefix=prefix)
    for page in pages:
        keys += [o["Key"] for o in page.get("Contents", [])]
    for i, key in enumerate(keys, 1):
        s3.delete_object(Bucket=config.HF_BUCKET, Key=key)
        if i % 100 == 0:
            print(f"  deleted {i}")
    print(f"deleted {len(keys)} files under {prefix}")


if __name__ == "__main__":
    drop_catalog_schema()
    s3 = storage.client()
    delete_prefix(s3, LAKE_PREFIX)
    if "--raw" in sys.argv:
        delete_prefix(s3, RAW_PREFIX)
