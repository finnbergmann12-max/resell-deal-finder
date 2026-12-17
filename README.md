# Deal-Finder für Resell

Findet alle 30 Minuten Preisstürze bei **LEGO**, **Pokémon TCG (versiegelt)** und **Apple**, bewertet sie mit echten eBay-Verkaufspreisen und schickt dir eine Push-Nachricht, wenn sich ein Deal lohnt.

**App:** https://finnbergmann12-max.github.io/resell-deal-finder/ (am iPhone in Safari öffnen → Teilen → „Zum Home-Bildschirm“)

## So funktioniert es

1. **Deals finden:** Neue Angebote aus den offiziellen RSS-Feeds der mydealz-Gruppen (Community meldet Preisfehler und Abverkäufe oft binnen Minuten).
2. **Produkt erkennen:** LEGO über die Setnummer, Pokémon über Produkttyp (Display, Top-Trainer-Box, …) und Sprache, Apple über Modell-Stichworte.
3. **Marktwert:** Über die offizielle eBay-Schnittstelle: alle passenden Neuware-Angebote in Deutschland und, für die günstigsten, wie oft sie wirklich verkauft wurden und wie lange sie online sind. Der Marktwert ist der Preis, gewichtet nach Verkaufsrate, also der Preis, den Käufer tatsächlich zahlen. Falsche Treffer (Anleitung, leere Box, Bundles) und Ausreißer fliegen raus.
   *Solange der eBay-Zugang fehlt:* Claude (Haiku) sucht pro Produkt kurz im Netz nach verkauften Angeboten und Preisvergleichen und schätzt Marktwert, Spanne und Verkaufsgeschwindigkeit mit Quellen. Diese Werte sind in der App als **KI** markiert, bekommen einen Risikoaufschlag und kosten ca. 1 bis 3 Cent pro Produkt (Tageslimit in `config.yaml` unter `ki`).
4. **Gewinn je Kanal:** eBay, Kleinanzeigen, Amazon mit Gebühren, Verpackung und Steuer (Kleinunternehmer oder Regelbesteuerung).
5. **Risiko 0–100:** Datenlage, Preisstreuung, Verkaufsdauer (aus Verkaufsrate und Konkurrenzangeboten), Gewinnpuffer, Storno-Gefahr bei Preisfehlern und Markttrend. Jede Zahl wird in der App begründet.
6. **Push** über die App *ntfy*, mit Button direkt in den Warenkorb (bei Amazon) bzw. zur Produktseite (andere Shops erlauben keinen vorbefüllten Warenkorb per Link).

## Preisfehler-Wächter

Ein zweiter Workflow (`preisfehler.yml`) prüft alle 5 Minuten die mydealz-Feeds. Steht „Preisfehler“ im Titel oder liegt der Preis mindestens 40 % unter dem Vergleichspreis bzw. dem bekannten Marktwert, kommt sofort ein Push mit höchster Priorität. Ohne KI, daher kostenlos. Einstellungen in `config.yaml` unter `preisfehler`.

## Wie es lernt

- **Selbstkontrolle:** Jede Push-Prognose wird nach 21 Tagen mit dem dann echten Marktpreis verglichen, systematische Fehler werden je Kategorie korrigiert.
- **Deine Ergebnisse:** In der App „Gekauft“, „Verkauft“, „Storniert“ melden. Erzielte Preise, Verkaufsdauer und Händler-Stornoquoten fließen stärker ein als Marktdaten.
- **Erfolgsmodell:** Ab 10 Verkäufen lernt eine logistische Regression, welche Deals bei dir wirklich Gewinn bringen.

Rückmeldungen laufen über ein vorausgefülltes GitHub-Issue (einmal auf „Create“ tippen). Nur Issues von dir werden verarbeitet.

## Einstellungen

Alles in [`config.yaml`](config.yaml): Mindestgewinn, Mindestrendite, maximales Risiko, Gebühren, Steuerstatus, Kategorien und Suchbegriffe.

## Einrichtung (einmalig)

1. **eBay-Zugang (kostenlos):** Auf https://developer.ebay.com registrieren, unter *Application Keys* ein **Production**-Schlüsselpaar erzeugen und App ID und Cert ID als Secrets `EBAY_CLIENT_ID` und `EBAY_CLIENT_SECRET` speichern.
1. **Push:** App *ntfy* installieren, ein Thema mit zufälligem Namen abonnieren und denselben Namen unter *Settings → Secrets and variables → Actions* als Secret `NTFY_TOPIC` speichern.
2. **App-Seite:** *Settings → Pages → Branch: main, Ordner: /docs*.
3. **Scan:** läuft automatisch; manuell unter *Actions → Deal-Scan → Run workflow*.

## Grenzen, ehrlich gesagt

- Viele andere sehen dieselben mydealz-Deals. Schnell sein lohnt sich, deshalb die Push-Nachricht.
- Kaufen, Zahlungsdaten und Checkout bleiben immer bei dir.
- Shops stornieren Preisfehler manchmal; das Risiko wird angezeigt und aus deinen Stornos gelernt.
- LEGO und Pokémon dürfen Neu-Händler auf Amazon oft nicht verkaufen, daher wird Amazon dort nicht gerechnet.

---

# Aktien-Radar

Zweite App im selben Repo: **https://finnbergmann12-max.github.io/resell-deal-finder/aktien/**

- **24/7-Scan:** alle 15 Minuten Google News (Deutsch und Englisch) und Yahoo Finance zu jeder Aktie der Watchlist, dazu News über eng verbundene Firmen (z. B. TSMC, Foxconn, SK Hynix, BYD).
- **Einschätzung:** Claude liest jede neue Meldung im Zusammenhang mit dem Firmenprofil und schätzt Richtung (stark negativ bis stark positiv), Wichtigkeit (1–5), Zeitraum und erklärt in 1–3 Sätzen, wie sie den Kurs beeinflussen kann. Ohne Schlüssel läuft eine einfache Schlagwort-Schätzung.
- **Zusammenhänge:** interaktive Grafik mit Produkten, Zulieferern, Kunden, Konkurrenten, Märkten, Themen und Personen. Gemeinsame Knoten verbinden die Aktien (TSMC beliefert Apple und Nvidia). Farbige Ringe zeigen, wo gerade News sind.
- **Push** über dasselbe ntfy-Thema, nur bei Wichtigkeit ab 4.
- **Watchlist:** in der App „+ Aktie“ (öffnet ein vorausgefülltes Issue) oder direkt in [`aktien.yaml`](aktien.yaml). Zusammenhänge stehen in [`aktien/relations.yaml`](aktien/relations.yaml), für neue Aktien erzeugt die KI sie automatisch.

**Einrichtung:** API-Schlüssel auf https://platform.claude.com erstellen und als Secret `ANTHROPIC_API_KEY` speichern. Modell und Push-Schwelle in `aktien.yaml`.

**Grenzen:** Die App sagt keine Kurse vorher und gibt keine Kauf- oder Verkaufsempfehlungen. Schlagzeilen-Feeds liefern nur Titel und Anriss, nicht den ganzen Artikel.
