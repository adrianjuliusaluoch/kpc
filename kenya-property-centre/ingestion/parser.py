import re
from bs4 import BeautifulSoup

kpc_base = "https://kenyapropertycentre.com"
scrub_phone_numbers = True       # the descriptions often end with "Call: 07xx xxx xxx"; keep numbers out of the lake

tiers = {"Featured", "Premium"}  # the paid-looking badge on a listing; most listings have none
phone_pattern = re.compile(r"(?<!\d)(?:\+?254|0)[\s-]?[17]\d{2}[\s-]?\d{3}[\s-]?\d{3}(?!\d)")
price_pattern = re.compile(r"^(?:KSh|Ksh|KES|US\$|USD|\$|€|£)\s?\d")


def text_of(node):
    # visible text of a tag with extra spaces squeezed out
    return " ".join(node.get_text().split()) if node else None


def price_of(root):
    # the headline price with its period, as shown: "$4,500 per month", "KSh 165,000/mo"
    # the first matching span wins, so the small "KSh 614,720" conversion under a dollar price is skipped
    span = root.find(lambda t: t.name == "span" and not t.find("span")
                     and price_pattern.match(text_of(t) or ""))
    if not span:
        return None
    price = text_of(span)
    period = text_of(span.find_next_sibling("span"))
    if not period or price_pattern.match(period):
        return price
    return price + period if period.startswith("/") else f"{price} {period}"


def scrub(text):
    return phone_pattern.sub("[phone]", text) if (text and scrub_phone_numbers) else text


def id_from_url(url):
    # .../72144-5-bedrooms-villa -> 72144
    found = re.search(r"/(\d+)-[^/?#]*/?$", url or "")
    return int(found.group(1)) if found else None


def id_from_reference(reference):
    # "717-03" -> 71703 (the reference is the listing id with a hyphen before the last two digits)
    digits = re.sub(r"\D", "", reference or "")
    return int(digits) if digits else None


def icon_text(root, icon, up):
    # text of the tag that holds an icon, found by the icon's name: <svg><use href="#i-bed"/></svg>
    use = root.select_one(f'use[href="#{icon}"]')
    if not use:
        return None
    svg = use.find_parent("svg")
    holder = svg.find_parent(up) if svg else None
    return text_of(holder)


def first(*values):
    # the first value that exists: look at the top of the page, then the "Property details" table
    for v in values:
        if v not in (None, ""):
            return v
    return None


def without(label, text):
    # "Posted 27 Nov 2026" -> "27 Nov 2026"; the column name already says what it is
    return re.sub(rf"^{label}:?\s*", "", text).strip() if text else None


# ---------------------------------------------------------------- list page
def parse_card(card):
    link = card.select_one("a[aria-label][href]")
    href = link.get("href") if link else None
    photos = card.select_one("[data-photo-count]")

    return {
        "listing_id": id_from_url(href),
        "url": kpc_base + href if href and href.startswith("/") else href,
        "title": text_of(card.select_one("h3")),
        "tier": next((t for t in (text_of(s) for s in card.select("span.rounded-pill")) if t in tiers), None),
        "listing_kind": text_of(card.select_one("p.text-primary")),
        "location": icon_text(card, "i-map-pin", "span"),
        "price": price_of(card),
        "bedrooms": icon_text(card, "i-bed", "span"),
        "bathrooms": icon_text(card, "i-bath", "span"),
        "toilets": icon_text(card, "i-toilet", "span"),
        "description": scrub(text_of(card.select_one("p.line-clamp-2"))),     # shortened; the listing page has it in full
        "agency_name": icon_text(card, "i-building-2", "div"),
        "photo_count": int(photos["data-photo-count"]) if photos and photos.get("data-photo-count") else None,
    }


def parse_list_page(html):
    # every listing on a results page is wrapped in <div data-listing-card="desktop">
    soup = BeautifulSoup(html, "lxml")
    rows, seen = [], set()
    for card in soup.select('[data-listing-card="desktop"]'):
        row = parse_card(card)
        if row["listing_id"] and row["listing_id"] not in seen:
            seen.add(row["listing_id"])
            rows.append(row)
    return rows


# ---------------------------------------------------------------- listing page
def sections_by_title(soup):
    return {text_of(sec.find("h2")): sec for sec in soup.find_all("section") if sec.find("h2")}


def parse_header(soup):
    out = dict.fromkeys(["title", "tier", "listing_kind", "location", "price",
                         "reference_id", "advertiser_ref", "posted_date", "views"])
    h1 = soup.find("h1")
    header = h1.find_parent("section") if h1 else None
    if not header:
        return out
    out["title"] = text_of(h1)
    out["tier"] = next((t for t in (text_of(s) for s in header.select("span.rounded-pill")) if t in tiers), None)
    out["listing_kind"] = text_of(header.select_one("p.text-primary"))
    out["location"] = icon_text(header, "i-map-pin", "div")
    out["price"] = price_of(header)

    # the small row under the price: Ref ID, Advertiser ref, Posted, views
    ref_node = header.find(string=re.compile(r"Ref ID"))
    row = ref_node.find_parent("span").find_parent("span").find_parent("div") if ref_node else None
    for item in [text_of(s) for s in row.find_all("span", recursive=False)] if row else []:
        if not item:
            continue
        if item.startswith("Ref ID"):
            out["reference_id"] = without("Ref ID", item).lstrip("#").strip()
        elif item.startswith("Advertiser ref"):
            out["advertiser_ref"] = without("Advertiser ref", item)
        elif item.startswith("Posted"):
            found = re.match(r"Posted\s+(\d{1,2}\s+\w{3}\s+\d{4})", item)    # the page prints the date twice
            out["posted_date"] = found.group(1) if found else without("Posted", item)
        elif "views" in item:
            out["views"] = item
    return out


def parse_quick_facts(soup):
    # the tiles under the photos: Bedrooms, Bathrooms, Toilets, Furnishing, Service, Plot size, Property type, Parking
    facts = {}
    for sec in soup.find_all("section"):
        if sec.find("h2"):
            continue
        grid = sec.find("div", class_="grid", recursive=False)
        if not grid:
            continue
        for cell in grid.find_all("div", recursive=False):
            inner = cell.find("div")
            spans = [text_of(s) for s in inner.find_all("span")] if inner else []
            if len(spans) >= 2:
                facts[spans[1]] = spans[0]          # [value, label]
    return facts


def parse_rows(section):
    # the "Property details" table: label on the left, value on the right
    rows = {}
    for row in section.select("div.border-b") if section else []:
        spans = row.find_all("span", recursive=False)
        if len(spans) >= 2:
            rows[text_of(spans[0])] = text_of(spans[1])
    return rows


def parse_about(section):
    body = section.select_one('[x-ref="body"]') if section else None
    if not body:
        return None
    lines = [line.strip() for line in body.get_text("\n").splitlines() if line.strip()]
    return scrub(" ".join(lines)) or None


def parse_features(section):
    # {"Interior & Finishing": ["Fitted kitchen", ...], ...}
    groups = {}
    for title in section.find_all("p") if section else []:
        grid = title.find_next_sibling("div")
        items = [text_of(s) for s in grid.find_all("span", recursive=False)] if grid else []
        groups[text_of(title)] = [i for i in items if i]
    return groups


def parse_agent_box(sections):
    box = sections.get("Marketed by")
    if not box:
        return dict.fromkeys(["agency_name", "agency_url", "agency_location", "agency_member_since"])
    # the href of the first link in the box that stays on the site: agents, developers and property owners each have
    # their own path (/agents/..., /developers/..., /property-owners/...), and the link may wrap a logo or the name.
    # The name is the text of the first link that has some, skipping "View all properties from this ..."
    links = [a for a in box.find_all("a", href=True) if a["href"].startswith("/")]
    href = links[0]["href"] if links else None
    name = next((text_of(a) for a in links if text_of(a) and not text_of(a).lower().startswith("view all")), None)
    member = box.find(string=re.compile("Member since"))
    return {
        "agency_name": name,
        "agency_url": kpc_base + href if href else None,
        "agency_location": icon_text(box, "i-map-pin", "div"),
        "agency_member_since": without("Member since", text_of(member)),
    }


feature_columns = {            # the page's group titles -> column names
    "Interior & Finishing": "features_interior",
    "Power & Utilities": "features_power",
    "Security & Safety": "features_security",
    "Outdoor & Communal": "features_outdoor",
}


def parse_detail(html, url=None):
    soup = BeautifulSoup(html, "lxml")
    for template in soup.find_all("template"):      # the call / share / report pop-ups live in here
        template.decompose()

    sections = sections_by_title(soup)
    head = parse_header(soup)
    facts = parse_quick_facts(soup)
    details = parse_rows(sections.get("Property details"))
    agent = parse_agent_box(sections)
    features = parse_features(sections.get("Features and amenities"))

    out = dict(head)
    out["url"] = url
    out["reference_id"] = first(head["reference_id"], (details.get("Reference ID") or "").lstrip("#").strip())
    out["listing_id"] = first(id_from_url(url), id_from_reference(out["reference_id"]))
    out["advertiser_ref"] = first(head["advertiser_ref"], details.get("Advertiser reference"))
    out["listing_kind"] = first(head["listing_kind"], details.get("Listing status"))

    # the tiles under the photos first; the "Property details" table fills whatever the tiles don't show
    out["bedrooms"] = first(facts.get("Bedrooms"), details.get("Bedrooms"))
    out["bathrooms"] = first(facts.get("Bathrooms"), details.get("Bathrooms"))
    out["toilets"] = first(facts.get("Toilets"), details.get("Toilets"))
    out["parking"] = first(facts.get("Parking"), details.get("Parking spaces"))
    out["furnishing"] = first(facts.get("Furnishing"), details.get("Furnishing"))
    out["service"] = first(facts.get("Service"), details.get("Service"))     # "Serviced"; so far only seen in the tiles
    out["property_type"] = first(facts.get("Property type"), details.get("Property type"))
    out["plot_size"] = first(facts.get("Plot size"), details.get("Plot size"))
    out["built_up_area"] = details.get("Built-up area")

    out["description"] = parse_about(sections.get("About this property"))
    for title, column in feature_columns.items():
        out[column] = ", ".join(features.get(title, [])) or None

    out.update(agent)
    out["agency_name"] = first(agent["agency_name"], details.get("Listed by"))
    return out