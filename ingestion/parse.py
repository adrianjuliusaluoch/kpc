"""Test the parser on pages you saved by hand into the samples/ folder (results pages and listing pages).

    python ingestion/parse.py
"""
import glob
import os
from collections import Counter
from pathlib import Path

from parser import parse_list_page, parse_detail, id_from_reference

samples_dir = Path(__file__).resolve().parent.parent / "samples"

must_have = ["listing_id", "title", "price", "location", "posted_date", "bedrooms", "agency_name"]
list_must_have = ["listing_id", "url", "title", "price", "location"]

files = sorted(glob.glob(f"{samples_dir}/*.html"))
print(f"{len(files)} files in {samples_dir}")
list_empty, detail_empty, problems = Counter(), Counter(), []
n_lists = n_details = 0

for path in files:
    name = os.path.basename(path)
    html = open(path, encoding="utf-8", errors="ignore").read()

    if 'data-listing-card' in html:                       # a results page
        rows = parse_list_page(html)
        n_lists += 1
        print(f"\n{name}: LIST PAGE with {len(rows)} cards, first ids {[r['listing_id'] for r in rows[:4]]}")
        if rows:
            print("  first card:", {k: v for k, v in rows[0].items() if k != "description"})
        print("  prices:", [r["price"] for r in rows])
        for r in rows:
            for key, value in r.items():
                if value in (None, ""):
                    list_empty[key] += 1
            for key in list_must_have:
                if r.get(key) in (None, ""):
                    problems.append(f"{name}: card {r.get('listing_id')} has no {key}")
    elif '<h1' in html:                                   # a listing page
        d = parse_detail(html)
        n_details += 1
        print(f"\n{name}: LISTING {d['listing_id']} | {d['title']}")
        print(f"  {d['tier']} | {d['listing_kind']} | {d['location']} | {d['price']}")
        print(f"  ref {d['reference_id']} | advertiser ref {d['advertiser_ref']} | posted {d['posted_date']} | {d['views']}")
        print(f"  beds {d['bedrooms']} | baths {d['bathrooms']} | toilets {d['toilets']} | parking {d['parking']} | "
              f"{d['furnishing']} | {d['service']} | {d['property_type']} | plot {d['plot_size']} | built-up {d['built_up_area']}")
        print(f"  agency: {d['agency_name']} | {d['agency_location']} | since {d['agency_member_since']}")
        print(f"  description: {(d['description'] or '')[:90]}...")
        print(f"  interior: {d['features_interior']}")
        for key, value in d.items():
            if value in (None, ""):
                detail_empty[key] += 1
        for key in must_have:
            if d.get(key) in (None, ""):
                problems.append(f"{name}: no {key}")
        if d["reference_id"] and id_from_reference(d["reference_id"]) != d["listing_id"]:
            problems.append(f"{name}: id {d['listing_id']} does not match reference {d['reference_id']}")
    else:
        problems.append(f"{name}: looks like neither a results page nor a listing page")

print(f"\n{n_lists} list pages, {n_details} listing pages")
print("columns that were empty (count of pages):", dict(detail_empty) or "none")
print("empty on list cards (count of cards):", dict(list_empty) or "none")
print("NEEDS A LOOK:" if problems else "all the must-have fields were found", *problems, sep="\n  ")
