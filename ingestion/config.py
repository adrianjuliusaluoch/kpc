# Settings and secrets, all read from environment variables (or a .env file locally)
import os
import re

from dotenv import load_dotenv

load_dotenv()

HF_NAMESPACE = os.environ["HF_NAMESPACE"]
HF_BUCKET = os.environ["HF_BUCKET"]
HF_S3_KEY_ID = os.environ["HF_S3_KEY_ID"]
HF_S3_SECRET = os.environ["HF_S3_SECRET"]
PG_CATALOG = os.environ["PG_CATALOG"]

# folder in the bucket and schema in the catalog; use "kpc_test" while testing
lake_name = "kpc"

# derived from lake_name, so every file agrees on the names
CATALOG_SCHEMA = lake_name
LAKE_PREFIX = f"lake/{lake_name}/"
RAW_PREFIX = f"raw/{lake_name}/"

if not re.fullmatch(r"[a-z][a-z0-9_]*", CATALOG_SCHEMA):
    raise SystemExit(f"lake_name {lake_name!r} is not usable as a schema name (lowercase letters, digits, _)")
