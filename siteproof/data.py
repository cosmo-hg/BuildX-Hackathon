"""Builds the fictional shop: messy raw exports first, then the clean tables everything else uses.

The raw tables copy the shape of a GA4 export and a Screaming Frog crawl, faults included: tracking
parameters, trailing slashes, mixed case, redirects, repeat crawl rows, and pages the crawl never reached.
"""

import csv
import math
import random
import re
import tempfile
from datetime import timedelta
from pathlib import Path

import duckdb

from siteproof.catalog import FIRST_DAY, LAST_DAY

DOMAIN = "https://fernway.example"
CHANNELS = {"organic": 0.44, "direct": 0.22, "social": 0.14, "email": 0.09, "paid": 0.11}
PRODUCTS = (
    "trail-tent alpine-tent day-pack trek-pack camp-stove gas-stove head-lamp solar-lamp down-bag summer-bag "
    "steel-bottle filter-bottle rain-shell wind-shell wool-socks hike-boots camp-chair camp-table"
).split()
CATEGORIES = "tents packs stoves lighting sleeping-bags clothing footwear furniture".split()
POSTS = (
    "how-to-pitch-a-tent packing-list winter-camping stove-safety choosing-boots leave-no-trace family-camping "
    "wild-camping-rules cleaning-a-tent best-day-hikes camp-recipes reading-weather first-aid-basics night-hiking"
).split()
INFO = "pricing about contact shipping returns size-guide careers privacy".split()
UNCRAWLED = ["/sale", "/gift-cards", "/blog/spring-news", "/store-locator"]
REDIRECTS = {"/old-pricing": "/pricing", "/plans": "/old-pricing", "/shop/tents": "/category/tents"}


def page_paths() -> list[tuple[str, str]]:
    return (
        [("/", "home")]
        + [(f"/product/{p}", "product") for p in PRODUCTS]
        + [(f"/category/{c}", "category") for c in CATEGORIES]
        + [(f"/blog/{p}", "blog") for p in POSTS]
        + [(f"/{i}", "info") for i in INFO]
    )


def clean_path(url: str) -> str:
    path = re.sub(r"^https?://[^/?#]+", "", url.strip())
    path = re.split(r"[?#]", path)[0].lower().rstrip("/")
    return path or "/"


def resolve(path: str, redirects: dict[str, str]) -> str:
    seen = set()
    while path in redirects and path not in seen:
        seen.add(path)
        path = redirects[path]
    return path


def _crawl_rows(rng: random.Random) -> list[list]:
    paths = page_paths()
    shared_title = "Outdoor gear from Fernway"
    shared_description = "Shop outdoor gear at Fernway. Free delivery on orders over 50."
    rows = []
    for path, section in paths:
        name = path.rsplit("/", 1)[-1].replace("-", " ").title() or "Fernway"
        title = (
            f"{name} | Fernway"
            if rng.random() < 0.5
            else f"{name}: honest advice and gear tested outdoors by Fernway staff"
        )
        description = f"{name} from Fernway. " + "Tested on real trips by people who camp. " * rng.choice([1, 2, 3, 4])
        roll = rng.random()
        if roll < 0.10:
            title = shared_title
        elif roll < 0.16:
            title = ""
        roll = rng.random()
        if roll < 0.24:
            description = ""
        elif roll < 0.36:
            description = shared_description
        status = 404 if path != "/" and path != "/pricing" and rng.random() < 0.07 else 200
        noindex = path != "/" and rng.random() < 0.13
        words = int(rng.lognormvariate(6.4 if section == "blog" else 5.4, 0.5))
        load = int(rng.lognormvariate(7.5, 0.45))
        rows.append(
            [
                DOMAIN + path,
                "2026-06-30 09:00:00",
                status,
                title,
                description.strip(),
                "Non-Indexable" if noindex or status == 404 else "Indexable",
                words,
                rng.randint(0, 60),
                load,
                "",
            ]
        )
    # An older crawl of the same pages under a different spelling. The newest row must win.
    for row in rng.sample(rows[1:], 8):
        rows.append([row[0] + "/", "2026-05-02 09:00:00", 200, "Stale title", "Stale", "Indexable", 1, 0, 99999, ""])
    for old, new in REDIRECTS.items():
        rows.append([DOMAIN + old, "2026-06-30 09:00:00", 301, "", "", "Non-Indexable", 0, 1, 50, DOMAIN + new])
    rng.shuffle(rows)
    return rows


def _traffic_rows(rng: random.Random) -> tuple[list[list], list[list]]:
    paths = [p for p, _ in page_paths()] + UNCRAWLED
    order = paths[1:]
    rng.shuffle(order)
    size = {"/": 420.0} | {p: 260.0 / (rank + 2) ** 0.85 for rank, p in enumerate(order)}
    trend = {p: rng.uniform(-0.6, 0.9) for p in paths}
    quiet = set(rng.sample([p for p in order if p != "/pricing"], 3))  # no visitors in the final 45 days
    mix = {p: {c: w * rng.uniform(0.4, 1.8) for c, w in CHANNELS.items()} for p in paths}
    aliases = {}
    for old, new in REDIRECTS.items():
        aliases.setdefault(resolve(new, REDIRECTS), []).append(old)

    traffic, daily = [], []
    days = (LAST_DAY - FIRST_DAY).days + 1
    for n in range(days):
        day = FIRST_DAY + timedelta(days=n)
        weekend = 0.72 if day.weekday() >= 5 else 1.0
        sessions = 0
        for path in paths:
            if path in quiet and n >= days - 45:
                continue
            base = size[path] * weekend * math.exp(trend[path] * (n / days - 0.5))
            total = sum(mix[path].values())
            for channel, weight in mix[path].items():
                for device, part in (("mobile", 0.6), ("desktop", 0.4)):
                    expected = base * weight / total * part
                    views = max(0, round(rng.gauss(expected, math.sqrt(expected) + 0.05 * expected)))
                    if not views:
                        continue
                    entrances = (
                        sum(rng.random() < 0.45 for _ in range(views))
                        if views < 40
                        else round(views * rng.uniform(0.4, 0.5))
                    )
                    sessions += entrances
                    seconds = round(views * rng.uniform(12, 75))
                    roll, url = rng.random(), DOMAIN + path
                    if roll < 0.06:
                        url += "?utm_source=news&utm_medium=email"
                    elif roll < 0.12 and path != "/":
                        url += "/"
                    elif roll < 0.15:
                        url = url.replace(path, path.upper()) if path != "/" else url
                    elif roll < 0.22 and path in aliases:
                        url = DOMAIN + rng.choice(aliases[path])
                    traffic.append([day, url, channel, device, views, entrances, seconds])
        users = round(sessions * rng.uniform(0.74, 0.86))
        daily.append([day, users, round(users * rng.uniform(0.35, 0.6))])
    return traffic, daily


def build(target: str | Path, seed: int = 7, keep_raw: bool = True) -> Path:
    """Create a database file for one version of the shop. The same seed always gives the same data."""
    target = Path(target)
    target.unlink(missing_ok=True)
    rng = random.Random(seed)
    crawl = _crawl_rows(rng)
    traffic, daily = _traffic_rows(rng)
    con = duckdb.connect(str(target))
    try:
        with tempfile.TemporaryDirectory() as folder:
            for table, columns, rows in (
                (
                    "raw_crawl",
                    "address VARCHAR, crawled_at TIMESTAMP, status_code INTEGER, title VARCHAR, description VARCHAR, "
                    "indexability VARCHAR, word_count INTEGER, inlinks INTEGER, load_ms INTEGER, redirect_to VARCHAR",
                    crawl,
                ),
                (
                    "raw_traffic",
                    "date DATE, page_location VARCHAR, channel VARCHAR, device VARCHAR, views INTEGER, "
                    "entrances INTEGER, engaged_seconds INTEGER",
                    traffic,
                ),
                ("site_daily", "date DATE PRIMARY KEY, users INTEGER, new_users INTEGER", daily),
            ):
                file = Path(folder) / f"{table}.csv"
                with file.open("w", newline="") as handle:
                    csv.writer(handle).writerows(rows)
                con.execute(f"CREATE TABLE {table} ({columns})")
                con.execute(f"COPY {table} FROM '{file}' (HEADER false)")
        _clean(con)
        if not keep_raw:
            con.execute("DROP TABLE raw_crawl")
            con.execute("DROP TABLE raw_traffic")
    finally:
        con.close()
    return target


def _clean(con: duckdb.DuckDBPyConnection) -> None:
    """Turn raw exports into one row per page and one row per date + page + channel + device."""
    crawl = con.execute("SELECT DISTINCT address, redirect_to FROM raw_crawl").fetchall()
    redirects = {clean_path(a): clean_path(to) for a, to in crawl if to}
    urls = {a for a, _ in crawl} | {
        u for (u,) in con.execute("SELECT DISTINCT page_location FROM raw_traffic").fetchall()
    }
    con.execute("CREATE TEMP TABLE url_map (url VARCHAR PRIMARY KEY, path VARCHAR NOT NULL)")
    con.executemany("INSERT INTO url_map VALUES (?, ?)", [(u, resolve(clean_path(u), redirects)) for u in sorted(urls)])
    con.execute("""
        CREATE TABLE pages AS
        WITH newest AS (
            SELECT m.path, c.*, ROW_NUMBER() OVER (PARTITION BY m.path ORDER BY c.crawled_at DESC, c.address) AS n
            FROM raw_crawl c JOIN url_map m ON m.url = c.address
            WHERE c.redirect_to IS NULL OR c.redirect_to = ''
        ), tidy AS (
            SELECT path, status_code, indexability = 'Indexable' AS indexable,
                   NULLIF(title, '') AS title, NULLIF(description, '') AS description, word_count, inlinks, load_ms
            FROM newest WHERE n = 1
        )
        SELECT path,
               CASE WHEN path = '/' THEN 'home' WHEN path LIKE '/product/%' THEN 'product'
                    WHEN path LIKE '/category/%' THEN 'category' WHEN path LIKE '/blog/%' THEN 'blog'
                    ELSE 'info' END AS section,
               status_code, indexable, title, COALESCE(LENGTH(title), 0)::INTEGER AS title_length,
               description, COALESCE(LENGTH(description), 0)::INTEGER AS description_length,
               title IS NOT NULL AND COUNT(*) OVER (PARTITION BY title) > 1 AS duplicate_title,
               description IS NOT NULL AND COUNT(*) OVER (PARTITION BY description) > 1 AS duplicate_description,
               word_count, inlinks, load_ms
        FROM tidy ORDER BY path""")
    con.execute("""
        CREATE TABLE traffic AS
        SELECT t.date, m.path, t.channel, t.device, SUM(t.views)::BIGINT AS views,
               SUM(t.entrances)::BIGINT AS entrances, SUM(t.engaged_seconds)::BIGINT AS engaged_seconds
        FROM raw_traffic t JOIN url_map m ON m.url = t.page_location
        GROUP BY ALL ORDER BY ALL""")
    con.execute("ALTER TABLE pages ADD PRIMARY KEY (path)")
    con.execute("ALTER TABLE traffic ADD PRIMARY KEY (date, path, channel, device)")
