# Kenya Property Centre

Scrapes flats and houses in Nairobi (buy, rent, short let) into a local DuckDB file, `data/kpc.duckdb`.

```
kenya-property-centre/
├── data/           kpc.duckdb (made on first run)
├── ingestion/      the scripts (run them from this folder's parent, as below)
│   ├── parser.py   turns a page's HTML into fields
│   ├── web.py      talks to the site
│   ├── db.py       the tables, and how `status` is built
│   ├── scrape.py   collects listings
│   ├── check.py    re-checks saved listings (still up?)
│   └── parse.py    tests the parser on pages saved in samples/
├── samples/        listing and results pages saved by hand, for parse.py
└── dbt/            empty for now: the dbt project goes here later
```

## Run

```
pip install -r requirements.txt

python ingestion/scrape.py                 # buy, rent and let, all five sorts
python ingestion/scrape.py rent 2          # rent, most recent
python ingestion/scrape.py buy 1 4         # buy, sorts 1 and 4
python ingestion/check.py rent             # re-check the rent listings
python ingestion/check.py rent --limit 300
```

Sorts: 1 default, 2 most recent, 3 highest price, 4 lowest price, 5 verification status.
The site only serves the first 50 pages of a search, so each sort reaches a different ~1,000 listings.
Close any notebook connection to `kpc.duckdb` before running a script: DuckDB allows one writer at a time.

## Tables

| table | what it holds |
|---|---|
| `kenya_property_centre` | raw listing details, one row per listing, as first seen. Insert-only. |
| `search` | which search (buy / rent / let) each listing was found in, first and last seen |
| `checks` | append-only log of every ping of a listing |
| `status` | one row per listing, rebuilt from `checks`: status, status_changed_on, last_active_on, last_checked_on, days_in_market |
| `log` | one row per run (scrape: one per search and sort; check: one per partition) |
| `listings` (view) | `kenya_property_centre` joined to `status` |

`days_in_market` is as of the last check (or the removal date), never "today", so it only changes when a check runs.
`status_changed_on` is empty until a listing's status actually changes.

## dbt later

Install `dbt-duckdb`, run `dbt init` inside `dbt/`, and point the profile at `../data/kpc.duckdb`.
The five tables are the dbt sources. `status` and `listings` can later be replaced by dbt models.
