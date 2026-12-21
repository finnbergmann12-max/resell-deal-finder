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
    assert item["reaktion"] == {"start": 100.0, "15m": 2.0, "1h": 2.0, "1d": -5.0, "seit": 10.0}


def test_reaction_without_market_move():
    from aktien import run
    import time
    t0 = int(time.time()) - 4 * 86400
    stock = {"preis": 100.0, "intraday": [], "taeglich": [[t0 - 3600, 100.0], [t0 + 86400 + 60, 104.0], [t0 + 3 * 86400 + 60, 101.0]]}
    market = {"preis": 50.0, "intraday": [], "taeglich": [[t0 - 3600, 50.0], [t0 + 86400 + 60, 51.0], [t0 + 3 * 86400 + 60, 49.0]]}
    item = {"zeit": run.iso(run.datetime.fromtimestamp(t0, run.timezone.utc))}
    run.add_reaction(item, stock, market)
    r = item["reaktion"]
    assert r["1d"] == 4.0 and r["1d_b"] == 2.0   # Aktie +4 %, Markt +2 % -> Meldung +2 %
    assert r["3d"] == 1.0 and r["3d_b"] == 3.0


def test_learning_memory_and_experience():
    from aktien import lernen
    news = []
    for d in range(12):  # 12 Tage mit positiver Auftragsmeldung, danach jeweils +3 % ohne Markt
        news.append({"ticker": "IONQ", "zeit": f"2026-11-{d + 1:02d}T15:00:00Z", "kategorie": "Auftrag",
                     "stimmung": 1, "wichtigkeit": 3, "methode": "ki", "erwartung": [0.0, 1.0],
                     "reaktion": {"1d_b": 3.0}})
    news.append(dict(news[0], reaktion={"1d_b": 5.0}))  # gleiche Meldung am selben Tag zählt nicht doppelt
    cases = lernen.update_cases({}, news)
    assert len(cases) == 12
    mem = lernen.build_memory(cases)
    e = lernen.lookup(mem, "IONQ", "Auftrag", 1)
    assert e["ebene"] == "aktie" and e["n"] == 12 and e["treffer"] == 1.0
    item = {"ticker": "IONQ", "kategorie": "Großauftrag", "stimmung": 2, "erwartung": [0.0, 1.0]}
    item["kategorie"] = "Auftrag"
    lernen.apply_experience(item, mem)
    assert item["erwartung_ki"] == [0.0, 1.0]
    assert 1.0 < sum(item["erwartung"]) / 2 < 3.0   # Richtung Erfahrung (+3 %) verschoben
    assert item["erfahrung"]["n"] == 12
    curve = lernen.learning_curve(cases)
    assert curve["faelle"] == 12 and curve["kurve"][0]["treffer"] == 1.0
    assert "Auftrag, positiv" in lernen.hint_text(mem, "IONQ")


def test_category_normalization():
    from aktien import lernen
    assert lernen.kategorie("Quartalszahlen") == "Zahlen"
    assert lernen.kategorie("Analysten") == "Analysten"
    assert lernen.kategorie("Kooperation") == "Partnerschaft"
    assert lernen.kategorie("") == "Sonstiges"


def test_budget_stops_ai(monkeypatch):
    from aktien import analyze
    monkeypatch.setenv("ANTHROPIC_API_KEY", "x")
    monkeypatch.setitem(analyze.BUDGET, "limit", 0.05)
    monkeypatch.setitem(analyze.BUDGET, "heute", 0.06)
    assert analyze._call("claude-haiku-5-5", "s", "u", {}) is None


def test_duplicate_titles_share_key():
    from aktien import run
    assert run.title_key("IONQ", "IonQ wins $50M contract!") == run.title_key("IONQ", "IonQ wins $50M contract")
