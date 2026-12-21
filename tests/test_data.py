import duckdb

from siteproof.data import build, clean_path, resolve


def one(con, sql):
    return con.execute(sql).fetchone()[0]


def test_cleaning_keeps_every_view(con):
    for column in ("views", "entrances", "engaged_seconds"):
        assert one(con, f"SELECT SUM({column}) FROM raw_traffic") == one(con, f"SELECT SUM({column}) FROM traffic")


def test_joining_pages_never_changes_traffic_totals(con):
    joined = one(con, "SELECT SUM(t.views) FROM traffic t LEFT JOIN pages p USING (path)")
    assert joined == one(con, "SELECT SUM(views) FROM traffic")


def test_newest_crawl_wins_and_redirects_are_not_pages(con):
    assert one(con, "SELECT COUNT(*) FROM pages") == 49
    assert one(con, "SELECT COUNT(*) FROM pages WHERE title = 'Stale title'") == 0
    assert one(con, "SELECT COUNT(*) FROM pages WHERE path IN ('/old-pricing', '/plans')") == 0
    assert one(con, "SELECT COUNT(*) FROM traffic WHERE path IN ('/old-pricing', '/plans')") == 0


def test_faults_are_present(con):
    assert one(con, "SELECT COUNT(DISTINCT path) FROM traffic WHERE path NOT IN (SELECT path FROM pages)") == 4
    for fault in (
        "description IS NULL",
        "title IS NULL",
        "duplicate_description",
        "status_code = 404",
        "NOT indexable",
    ):
        assert one(con, f"SELECT COUNT(*) FROM pages WHERE {fault}") > 0, fault


def test_addresses_are_normalised():
    assert clean_path("https://fernway.example/Pricing/?utm_source=x#top") == "/pricing"
    assert clean_path("https://fernway.example?x=1") == "/"
    assert resolve("/a", {"/a": "/b", "/b": "/c"}) == "/c"
    assert resolve("/a", {"/a": "/b", "/b": "/a"}) == "/a"  # a loop must not hang


def test_same_seed_same_data(tmp_path, shop):
    again = build(tmp_path / "again.duckdb", seed=7)
    other = build(tmp_path / "other.duckdb", seed=8)
    totals = []
    for file in (shop, again, other):
        with duckdb.connect(str(file), read_only=True) as c:
            totals.append(c.execute("SELECT SUM(views), SUM(engaged_seconds) FROM traffic").fetchone())
    assert totals[0] == totals[1] != totals[2]
