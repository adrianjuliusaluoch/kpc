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

# folder in the bucket; use "kpc-test" while testing
lake_name = "kenya-property-centre"

# derived from lake_name, so every file agrees on the names
# (schema names can't have hyphens, so the schema is kenya_property_centre)
CATALOG_SCHEMA = lake_name.replace("-", "_")
LAKE_PREFIX = f"lake/{lake_name}/"
RAW_PREFIX = f"raw/{lake_name}/"

if not re.fullmatch(r"[a-z][a-z0-9_]*", CATALOG_SCHEMA):
    raise SystemExit(f"lake_name {lake_name!r} gives an unusable schema name {CATALOG_SCHEMA!r}")
