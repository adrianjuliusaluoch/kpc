# One-off: wipe the OLD lake (schema kenya_property_centre, folders kenya-property-centre).
# Does not use config.py, so it keeps working after the rename to kpc.
# Delete this file and its workflow when done.
import os
import sys

import boto3
import duckdb
from botocore.config import Config

OLD_SCHEMA = "kenya_property_centre"
OLD_LAKE_PREFIX = "lake/kenya-property-centre/"
OLD_RAW_PREFIX = "raw/kenya-property-centre/"

namespace = os.environ["HF_NAMESPACE"]
bucket = os.environ["HF_BUCKET"]
catalog = os.environ["PG_CATALOG"]

s3 = boto3.client(
    "s3",
    endpoint_url=f"https://s3.hf.co/{namespace}",
    aws_access_key_id=os.environ["HF_S3_KEY_ID"],
    aws_secret_access_key=os.environ["HF_S3_SECRET"],
    region_name="us-east-1",
    config=Config(s3={"addressing_style": "path"}),
)


def drop_schema():
    con = duckdb.connect()
    con.execute("install postgres")
    con.execute("load postgres")
    con.execute("attach '" + catalog.replace("'", "''") + "' as pg (type postgres)")
    con.execute(f"call postgres_execute('pg', 'drop schema if exists {OLD_SCHEMA} cascade')")
    con.close()
    print(f"dropped schema {OLD_SCHEMA} (if it existed)")


def delete_prefix(prefix):
    keys = []
    for page in s3.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=prefix):
        keys += [o["Key"] for o in page.get("Contents", [])]
    for i, key in enumerate(keys, 1):
        s3.delete_object(Bucket=bucket, Key=key)
        if i % 100 == 0:
            print(f"  deleted {i}")
    print(f"deleted {len(keys)} files under {prefix}")


if __name__ == "__main__":
    drop_schema()
    delete_prefix(OLD_LAKE_PREFIX)
    if "--raw" in sys.argv:
        delete_prefix(OLD_RAW_PREFIX)
