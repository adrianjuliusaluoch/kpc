"""The lakehouse: DuckLake with its catalog in Neon and its data files in the Hugging Face bucket.

    python ingestion/lake.py      row counts in the lake
"""
from datetime import datetime, timezone

import duckdb

import config
import schema


def q(text):
    return text.replace("'", "''")


def connect():
    # Open DuckDB with the bucket credentials and attach the lakehouse as `lake`
    con = duckdb.connect()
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


def create_tables(con):
    for name in schema.tables:
        con.execute(schema.create_table_sql(name))


def count(con, name):
    return con.execute(f"select count(*) from {name}").fetchone()[0]


def known_ids(con):
    return {r[0] for r in con.execute(f"select listing_id from lake.{schema.table}").fetchall()}


def raw_path(name, run_time):
    return (f"s3://{config.HF_BUCKET}/{config.RAW_PREFIX}{name}/year={run_time:%Y}/month={run_time:%m}/"
            f"day={run_time:%d}/{name}_{run_time:%Y%m%d%H%M%S}.parquet")


def archive_path(name, run_time):
    return f"s3://{config.HF_BUCKET}/{config.RAW_PREFIX}archive/{name}_{run_time:%Y%m%d%H%M%S}.parquet"


def save(con, saved):
    """Add what a run collected: saved = {"listings": [row dicts], "log": [row dicts]}.
    New listings go to the raw layer (one parquet file) and to the lake. Listings already in the lake are skipped."""
    run_time = datetime.now(timezone.utc)
    t = schema.table

    cols = list(schema.columns)
    con.execute(f"create or replace temp table new_{t} as select * from lake.{t} where false")
    if saved["listings"]:
        marks = ", ".join("?" * len(cols))
        con.executemany(f"insert into new_{t} ({', '.join(cols)}) values ({marks})",
                        [[r.get(c) for c in cols] for r in saved["listings"]])
    # a listing another run saved in the meantime is not added twice
    con.execute(f"delete from new_{t} where listing_id in (select listing_id from lake.{t})")

    n = count(con, f"new_{t}")
    if n:                                                       # raw layer first
        con.execute(f"copy (select * from new_{t}) to '{q(raw_path(t, run_time))}' (format parquet)")
    print(f"raw {t}: {n:,} new rows")

    con.execute("begin")
    try:
        con.execute(f"insert into lake.{t} by name select * from new_{t}")
        log_cols = list(schema.tables["log"])
        for row in saved["log"]:
            con.execute(f"insert into lake.log ({', '.join(log_cols)}) values ({', '.join('?' * len(log_cols))})",
                        [row.get(c) for c in log_cols])
        con.execute("commit")
    except Exception:
        con.execute("rollback")
        raise
    return n


if __name__ == "__main__":
    con = connect()
    for name in schema.tables:
        try:
            print(f"{name}: {count(con, 'lake.' + name):,} rows")
        except duckdb.CatalogException:
            print(f"{name}: not created yet")
