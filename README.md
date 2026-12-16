# Deal-Finder für Resell

Findet alle 30 Minuten Preisstürze bei **LEGO**, **Pokémon TCG (versiegelt)** und **Apple**, bewertet sie mit echten eBay-Verkaufspreisen und schickt dir eine Push-Nachricht, wenn sich ein Deal lohnt.

**App:** https://finnbergmann12-max.github.io/resell-deal-finder/ (am iPhone in Safari öffnen → Teilen → „Zum Home-Bildschirm“)

## So funktioniert es

1. **Deals finden:** Neue Angebote aus den offiziellen RSS-Feeds der mydealz-Gruppen (Community meldet Preisfehler und Abverkäufe oft binnen Minuten).
2. **Produkt erkennen:** LEGO über die Setnummer, Pokémon über Produkttyp (Display, Top-Trainer-Box, …) und Sprache, Apple über Modell-Stichworte.
3. **Marktwert:** Über die offizielle eBay-Schnittstelle: alle passenden Neuware-Angebote in Deutschland und, für die günstigsten, wie oft sie wirklich verkauft wurden und wie lange sie online sind. Der Marktwert ist der Preis, gewichtet nach Verkaufsrate, also der Preis, den Käufer tatsächlich zahlen. Falsche Treffer (Anleitung, leere Box, Bundles) und Ausreißer fliegen raus.
4. **Gewinn je Kanal:** eBay, Kleinanzeigen, Amazon mit Gebühren, Verpackung und Steuer (Kleinunternehmer oder Regelbesteuerung).
5. **Risiko 0–100:** Datenlage, Preisstreuung, Verkaufsdauer (aus Verkaufsrate und Konkurrenzangeboten), Gewinnpuffer, Storno-Gefahr bei Preisfehlern und Markttrend. Jede Zahl wird in der App begründet.
6. **Push** über die App *ntfy*, mit Button direkt in den Warenkorb (bei Amazon) bzw. zur Produktseite (andere Shops erlauben keinen vorbefüllten Warenkorb per Link).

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
