"""The lake's tables. The bronze table is raw: every value is text exactly as the site shows it,
except the id, the photo count and the scrape time.

    kenya_property_centre   one row per listing, as first seen on its page. Insert-only.
    search                  which search (buy / rent / let) first found each listing
    log                     one row per search/sort crawled in a run
"""

table = "kenya_property_centre"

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

tables = {
    table: columns,
    "search": {"listing_id": "BIGINT", "search": "VARCHAR", "found_at": "TIMESTAMP"},
    "log": {"started_at": "TIMESTAMP", "search_sort": "VARCHAR", "pages_read": "INTEGER", "new_listings": "INTEGER",
            "site_total": "INTEGER", "ended_at_page": "INTEGER", "outcome": "VARCHAR"},
}


def create_table_sql(name):
    cols = ", ".join(f"{c} {kind}" for c, kind in tables[name].items())
    return f"create table if not exists lake.{name} ({cols})"
