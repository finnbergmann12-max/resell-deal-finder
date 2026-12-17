import json
from datetime import date, timedelta

from finder import cart, learning, matching, scoring
from finder.sources import mydealz
from finder.sources.ebay_api import Listing

TODAY = date(2026, 12, 16)


def test_lego_set_number():
    assert matching.lego_set_number("LEGO Icons 10316 Bruchtal (6167 Teile) für 389€") == "10316"
    assert matching.lego_set_number("LEGO Adventskalender 2025 60475") == "60475"
    assert matching.lego_set_number("Playmobil 71234") is None


def test_classify():
    cats = {"lego": {"keywords": ["lego"], "exclude": ["gutschein"]},
            "pokemon": {"keywords": ["pokemon"], "require_any": ["display", "etb"]}}
    assert matching.classify("LEGO Technic 42143 Ferrari", cats) == "lego"
    assert matching.classify("LEGO Gutschein 10€", cats) is None
    assert matching.classify("Pokémon Karmesin Display 36 Booster", cats) == "pokemon"
    assert matching.classify("Pokémon Plüsch Pikachu", cats) is None


def L(title, price, sold=None, age=None, i=[0]):
    i[0] += 1
    return Listing(str(i[0]), title, price, f"https://ebay.de/itm/{i[0]}", sold, age)


def test_filter_and_valuate():
    prod = matching.product("LEGO Icons 10316 Bruchtal", "lego")
    ls = [L("LEGO 10316 Bruchtal NEU OVP", 440 + k * 4, sold=k % 3, age=30) for k in range(15)]
    ls += [L("LEGO 10316 nur Anleitung", 10), L("LEGO 10316 + 10305 Bundle", 900), L("LEGO 10316 Bruchtal", 5),
           L("LEGO 42143 Ferrari", 300)]
    kept, _ = scoring.filter_listings(ls, prod)
    assert len(kept) == 15
    v = scoring.valuate(kept, 40, prod)
    assert 440 <= v["median"] <= 500
    assert v["sold_total"] == 15 and v["basis"] == "verkaufsgewichtet"
    assert 0 < v["days_to_sell"] < 60 and v["confidence"] > 0.5


def test_valuate_without_sales_uses_lower_quartile():
    prod = matching.product("LEGO 10316", "lego")
    kept, _ = scoring.filter_listings([L("LEGO 10316", 400 + k * 10) for k in range(8)], prod)
    v = scoring.valuate(kept, 8, prod)
    assert v["median"] < 420 and v["confidence"] < 0.5


def test_profit_and_risk():
    p = scoring.profit(300, 450, {"fee_pct": 11, "fee_fixed_eur": 0.35, "price_factor": 1, "packaging_eur": 1.5}, True)
    assert round(p["profit"], 2) == round(450 - 49.5 - 0.35 - 1.5 - 300, 2)
    p2 = scoring.profit(300, 450, {"fee_pct": 11, "fee_fixed_eur": 0.35}, False)
    assert p2["profit"] < p["profit"]
    good = scoring.risk({"confidence": 0.9, "cv": 0.05, "days_to_sell": 7, "median": 450, "trend": 0}, 300, 98, 0.2, 0, 450)
    bad = scoring.risk({"confidence": 0.2, "cv": 0.4, "days_to_sell": 150, "median": 100, "trend": -0.2}, 30, 5, 0.45, 0.3, 100)
    assert good["score"] < 35 and good["label"] == "niedrig"
    assert bad["score"] > 60 and bad["reasons"]


def test_learning_converges():
    m = learning.load(__import__("pathlib").Path("/nonexistent"))
    assert learning.price_factor(m, "pokemon") == 1.0
    for _ in range(30):
        learning.add_price_obs(m, "pokemon", 100, 85, 1.0)
    assert 0.85 < learning.price_factor(m, "pokemon") < 0.89
    for _ in range(12):
        learning.train_success(m, learning.features(40, 20, 0.9, 7), True)
        learning.train_success(m, learning.features(5, 80, 0.2, 120), False)
    good = learning.success_probability(m, learning.features(40, 20, 0.9, 7))
    bad = learning.success_probability(m, learning.features(5, 80, 0.2, 120))
    assert good > 0.6 > bad


def test_amazon_cart():
    l = cart.checkout_link("https://www.amazon.de/LEGO-Bruchtal/dp/B0BX4PZ5RW?tag=x")
    assert l["type"] == "cart" and "ASIN.1=B0BX4PZ5RW" in l["url"]
    assert cart.checkout_link("https://www.mediamarkt.de/de/product/_lego-123.html")["type"] == "product"


def test_mydealz_rss():
    xml = """<rss xmlns:pepper="http://www.pepper.com/rss"><channel><item><title>LEGO 10316 Bruchtal für 299,99€</title>
    <link>https://www.mydealz.de/deals/lego-10316-2851757</link><pepper:merchant name="Amazon" price="299,99€"/></item></channel></rss>"""
    d = mydealz.parse_rss(xml)
    assert d[0].id == "2851757" and d[0].price == 299.99 and d[0].merchant == "Amazon"


def test_mydealz_parser():
    t = {"threadId": "2851757", "title": "LEGO 10316 Bruchtal", "price": 299.99, "nextBestPrice": 469.99,
         "merchant": {"merchantName": "Amazon"}, "titleSlug": "lego-10316", "temperature": 512.3, "publishedAt": 1765900000}
    html = f"<div data-vue3='{json.dumps({'name': 'ThreadMainListItemNormalizer', 'props': {'thread': t}})}'></div>"
    deals = mydealz.parse_group_html(html)
    assert len(deals) == 1 and deals[0].price == 299.99 and deals[0].merchant == "Amazon"


def test_ki_to_valuation():
    from finder import ki
    v = ki.to_valuation({"produkt": "LEGO 10316", "marktwert_eur": 450, "spanne_min": 420, "spanne_max": 480,
                         "verkaeufe_pro_monat": 30, "trend": "steigend", "sicherheit": 0.9,
                         "quellen": ["https://www.ebay.de/sch/x", "nope"], "begruendung": "x"}, "u")
    assert v["median"] == 450 and v["confidence"] == 0.8 and v["days_to_sell"] == 3.0
    assert len(v["samples"]) == 1 and v["source"] == "ki"
    assert ki.to_valuation({"marktwert_eur": 100, "sicherheit": 0.1}, "u")["median"] is None


def test_lego_set_with_comma():
    assert matching.lego_set_number("LEGO Bluey: Blueys Familie (11217, 466 Teile) für 37,79€") == "11217"
    assert matching.lego_set_number("LEGO Technic für 39,99 Euro") is None


def test_preisfehler_check():
    from finder import fehler
    D = mydealz.Deal
    cfg = {"min_rabatt_pct": 40}
    hit = fehler.check(D("1", "Preisfehler: LEGO 10316 Bruchtal", 99.0, None, "Otto", "u", "v"), "lego", cfg, {})
    assert hit and "als Preisfehler gemeldet" in hit["reasons"]
    hit = fehler.check(D("2", "LEGO 10316 Bruchtal", 200.0, None, "Otto", "u", "v"), "lego", cfg, {"lego-10316": 450.0})
    assert hit and hit["rabatt"] > 0.5
    assert fehler.check(D("3", "LEGO 10316 Bruchtal", 400.0, 450.0, "Otto", "u", "v"), "lego", cfg, {"lego-10316": 450.0}) is None


def test_old_price_from_text():
    assert mydealz._old_price("LEGO 10316 für 299€ statt 469,99€", 299.0) == 469.99
    assert mydealz._old_price("AirPods Pro 2 (PVG 199 €)", 129.0) == 199.0
