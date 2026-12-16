from aktien import matching, rules, sources
from aktien.run import build_graph, load_config

RSS = """<?xml version="1.0"?><rss><channel>
<item><title>Nvidia hebt Prognose an nach Rekordquartal - Handelsblatt</title>
<link>https://example.com/a</link><pubDate>Tue, 15 Dec 2026 10:00:00 GMT</pubDate>
<description>&lt;a&gt;Nvidia hebt Prognose an&lt;/a&gt; Umsatz steigt</description>
<source url="https://handelsblatt.com">Handelsblatt</source></item>
<item><title>Intelligence report on markets</title><link>https://example.com/b</link></item>
</channel></rss>"""


def test_parse_rss_strips_publisher():
    arts = sources.parse_rss(RSS, "Google News")
    assert arts[0]["titel"] == "Nvidia hebt Prognose an nach Rekordquartal"
    assert arts[0]["quelle"] == "Handelsblatt"
    assert arts[0]["zeit"] == "2026-12-15T10:00:00Z"


def test_word_boundaries():
    assert matching.mentions("Intel cuts jobs", ["Intel"])
    assert not matching.mentions("Apple Intelligence launch", ["Intel"])
    assert not matching.mentions("Federal budget", ["Fed"])


def test_match_stocks_and_rules():
    watchlist, _, nodes, links = load_config()
    arts = sources.parse_rss(RSS, "x")
    assert matching.match_stocks(arts[0], watchlist) == ["NVDA"]
    assert matching.match_stocks(arts[1], watchlist) == []
    est = rules.estimate(arts[0])
    assert est["stimmung"] > 0 and est["wichtigkeit"] >= 4


def test_graph_has_shared_nodes():
    watchlist, _, nodes, links = load_config()
    g = build_graph(watchlist, nodes, links)
    tsmc_edges = [e for e in g["kanten"] if e["zu"] == "tsmc"]
    assert {e["von"] for e in tsmc_edges} >= {"AAPL", "NVDA"}
    ids = {n["id"] for n in g["knoten"]}
    assert all(e["zu"] in ids for e in g["kanten"])


def test_assess_uses_ai_result(monkeypatch):
    from aktien import analyze
    watchlist, _, nodes, links = load_config()
    monkeypatch.setenv("ANTHROPIC_API_KEY", "x")
    monkeypatch.setattr(analyze, "_call", lambda *a, **k: {"meldungen": [
        {"id": "a1", "relevant": True, "stimmung": 5, "wichtigkeit": 9, "zeitraum": "kurzfristig",
         "kategorie": "Lieferkette", "zusammenfassung": "s", "wirkung": "w",
         "betroffen": ["tsmc", "erfunden"], "sicherheit": 1.4, "titel_de": "TSMC auf Deutsch", "erwartung_min": -1, "erwartung_max": -3}]})
    art = {"id": "a1", "titel": "TSMC", "text": "", "quelle": "q", "zeit": "2026-12-16T10:00:00Z"}
    v = analyze.assess(watchlist[1], [art], links["NVDA"], nodes, "claude-opus-5-5")["a1"]
    assert (v["stimmung"], v["wichtigkeit"], v["sicherheit"]) == (2, 5, 1.0)
    assert v["betroffen"] == ["tsmc"] and v["methode"] == "ki" and v["erwartung"] == [-3, -1]


def test_stock_to_stock_links():
    watchlist, _, nodes, links = load_config()
    g = build_graph(watchlist, nodes, links)
    assert any(e["von"] == "NBIS" and e["zu"] == "NVDA" for e in g["kanten"])
    ids = {n["id"] for n in g["knoten"]}
    assert all(e["zu"] in ids for e in g["kanten"])


def test_reaction_measurement():
    from aktien import run
    import time
    t0 = int(time.time()) - 2 * 86400
    intra = [[t0 - 900, 100.0], [t0 + 3600, 102.0], [t0 + 86400, 95.0]]
    item = {"zeit": run.iso(run.datetime.fromtimestamp(t0, run.timezone.utc))}
    run.add_reaction(item, {"preis": 110.0, "intraday": intra})
    assert item["reaktion"] == {"start": 100.0, "1h": 2.0, "1d": -5.0, "seit": 10.0}
