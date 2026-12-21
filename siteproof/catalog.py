"""What the data means. The single source of truth for the validator, the prompts and the docs."""

from dataclasses import dataclass
from datetime import date

FIRST_DAY = date(2026, 1, 1)
LAST_DAY = date(2026, 6, 30)
TODAY = date(2026, 7, 1)  # fixed clock, so answers are reproducible


@dataclass(frozen=True)
class Field:
    type: str  # text | number | bool | date
    meaning: str


PAGE_FIELDS = {
    "path": Field("text", "page address without domain, for example /pricing. One row per path"),
    "section": Field("text", "one of home, product, category, blog, info"),
    "status_code": Field("number", "HTTP status when crawled, such as 200 or 404"),
    "indexable": Field("bool", "true if search engines may list the page"),
    "title": Field("text", "title tag; NULL when missing"),
    "title_length": Field("number", "characters in the title; 0 when missing"),
    "description": Field("text", "meta description; NULL when missing"),
    "description_length": Field("number", "characters in the meta description; 0 when missing"),
    "duplicate_title": Field("bool", "true if another page has exactly the same title"),
    "duplicate_description": Field("bool", "true if another page has exactly the same meta description"),
    "word_count": Field("number", "words of content"),
    "inlinks": Field("number", "links pointing to the page from elsewhere on the site"),
    "load_ms": Field("number", "page load time in milliseconds"),
}

TRAFFIC_DIMENSIONS = {
    "date": Field("date", "calendar day"),
    "path": Field("text", "page address; may be a page that was never crawled"),
    "channel": Field("text", "one of organic, direct, social, email, paid"),
    "device": Field("text", "mobile or desktop"),
}

TRAFFIC_COLUMNS = {
    "views": Field("number", "page views; safe to add up"),
    "entrances": Field("number", "visits that began on this page; adding over all pages gives total sessions"),
    "engaged_seconds": Field("number", "seconds people spent engaged; safe to add up"),
}

# name -> (SQL aggregate over the traffic table, meaning)
TRAFFIC_METRICS = {
    "views": ("SUM(views)", "total page views"),
    "sessions": ("SUM(entrances)", "total sessions, counted on the page where each session began"),
    "engaged_seconds": ("SUM(engaged_seconds)", "total engaged seconds"),
    "seconds_per_view": ("SUM(engaged_seconds) * 1.0 / NULLIF(SUM(views), 0)", "engaged seconds per view"),
}
ADDITIVE_METRICS = {"views", "sessions", "engaged_seconds"}

SITE_DAILY_FIELDS = {
    "date": Field("date", "calendar day"),
    "users": Field("number", "distinct users that day. NOT safe to add up: one person can return on many days"),
    "new_users": Field("number", "first-time users that day; safe to add up"),
}

VALUES = {
    "section": {"home", "product", "category", "blog", "info"},
    "channel": {"organic", "direct", "social", "email", "paid"},
    "device": {"mobile", "desktop"},
}

RULES = f"""
Clock and dates
- Today is {TODAY}. Data covers {FIRST_DAY} to {LAST_DAY}, both included. Today itself has no data yet.
- "Last N days" means the N days ending {LAST_DAY}. "The previous period" is the same number of days just before.
- "Last month" is June 2026. "This year" is {FIRST_DAY} to {LAST_DAY}.
- If a traffic question gives no period, use the last 30 days.

Meaning
- "Visits" and "sessions" both mean sessions. "Traffic", "popular", "visited" and "busiest" mean page views.
- Percentages are on a 0-100 scale. Percentage change is 100 * (new - old) / old, and NULL if old is 0.
- "Average daily X" divides the total by the number of days in the period.
- A page in traffic but not in pages was never crawled. Nothing is known about its title, description,
  speed or status, so it must not be counted as missing any of them.
- "Pages" with no other wording means every row of the pages table, including 404 pages.
- "Broken page" means status_code 404. "Slow page" with no threshold given means load_ms over 3000.
- "Too long" titles are over 60 characters and "too long" descriptions are over 160, if no number is given.
- A page with no traffic in the period has 0 views.
- Months are text like 2026-06. Weekdays are full English names.
- The top or bottom N percent of rows means that count rounded up.
- When ranking, ties are broken by the lowest path (or other label) alphabetically, or the earliest date.
- Traffic totals and rankings include uncrawled pages, unless the question is about crawled pages or a page fact.

Not in the data (answer "unsupported")
- Distinct users over more than one day, or users per page, channel or device.
- Revenue, orders, conversions, bounce rate, search keywords, search rankings, countries, cities, age,
  backlinks from other sites, competitors, forecasts, and causes of a change.
- Dates outside the range above.

Genuinely unclear requests (answer "clarify")
- Use this only when a key word has no definition above and different readings give different answers,
  such as "best pages" or "recently" with no period or measure.
""".strip()


def _table(name: str, grain: str, fields: dict[str, Field]) -> str:
    rows = "\n".join(f"  {n} ({f.type}): {f.meaning}" for n, f in fields.items())
    return f"{name} - one row per {grain}\n{rows}"


def describe_tables() -> str:
    return "\n\n".join(
        [
            _table("pages", "crawled page (path)", PAGE_FIELDS),
            _table("traffic", "date + path + channel + device", TRAFFIC_DIMENSIONS | TRAFFIC_COLUMNS),
            _table("site_daily", "date", SITE_DAILY_FIELDS),
        ]
    )
