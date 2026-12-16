import json
from datetime import date, timedelta

from finder import cart, learning, matching, scoring
from finder.sources import ebay, mydealz
from finder.sources.ebay import Sale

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


def mk(n, price, title="LEGO 10316 Bruchtal NEU OVP", start=1):
    return [Sale(title, price + (i % 5) * 3, TODAY - timedelta(days=start + i)) for i in range(n)]


def test_valuate_filters_and_stats():
    prod = matching.product("LEGO Icons 10316 Bruchtal", "lego")
    sales = mk(20, 450) + [Sale("LEGO 10316 nur Anleitung", 10, TODAY), Sale("LEGO 10316 + 10305 Bundle", 900, TODAY),
                           Sale("LEGO 10316 Bruchtal", 5, TODAY)]
    v = scoring.valuate(sales, prod, TODAY, 60, active=10)
    assert v["n"] == 21  # Anleitung und Bundle raus, 5-€-Ausreißer wird per MAD entfernt
    assert 450 <= v["median"] <= 462
    assert v["confidence"] > 0.6
    assert v["days_to_sell"] < 30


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


def test_ebay_parser():
    html = """<h1 class="srp-controls__count-heading"><span>1.234</span> Ergebnisse</h1><ul class="srp-results">
    <li class="s-card"><div class="s-card__title"><span>LEGO 10316 Bruchtal NEU</span></div>
    <span class="s-card__caption">Verkauft  3. Dez 2026</span><span class="s-card__price">EUR 449,99</span>
    <a href="https://www.ebay.de/itm/123?x=1">x</a></li>
    <li class="s-item"><div class="s-item__title">Neues Angebot LEGO 10316</div><span class="s-item__price">429,00 €</span>
    <span>Verkauft am 28. Nov. 2026</span></li></ul>"""
    sales, count = ebay.parse_results(html)
    assert count == 1234
    assert [s.price for s in sales] == [449.99, 429.0]
    assert sales[0].sold == date(2026, 12, 3) and sales[1].sold == date(2026, 11, 28)
    assert sales[0].url == "https://www.ebay.de/itm/123"


def test_mydealz_parser():
    t = {"threadId": "2851757", "title": "LEGO 10316 Bruchtal", "price": 299.99, "nextBestPrice": 469.99,
         "merchant": {"merchantName": "Amazon"}, "titleSlug": "lego-10316", "temperature": 512.3, "publishedAt": 1765900000}
    html = f"<div data-vue3='{json.dumps({'name': 'ThreadMainListItemNormalizer', 'props': {'thread': t}})}'></div>"
    deals = mydealz.parse_group_html(html)
    assert len(deals) == 1 and deals[0].price == 299.99 and deals[0].merchant == "Amazon"
