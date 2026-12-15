# UI-Vertrag (#166)

Öffentliche Website: konfigurierbare Themes A/B/C, A initial, Vereinsidentität, validierte Farben/Schriften/Medien, öffentliche Menüs und veröffentlichte Revisionen. Keine beliebige CSS-/JS-Eingabe. Angemeldetes Portal: ein eigenständiges, kompaktes, serifenloses Design; öffentliche Theme-Wechsel dürfen keine Portalfarben, Typografie, Navigation oder Dichte ändern. Bestehende Theme-Daten erhalten; nicht mehr wirksame Portal-Overrides nicht destruktiv löschen.

Portal-Shell: Dashboard als Standard nach Login mit sicheren next-/MFA-Weiterleitungen, gruppierte einklappbare Navigation (Mitgliederbereich, Webseitenverwaltung, Vereinsverwaltung, Administration, Mein Konto), öffentliche Website separat, Abmelden dauerhaft unten als CSRF-POST. Leere Gruppen/fehlende Module ausblenden; aktive Route und Tastatur/Fokus/360px/Zoom. Erscheinungsbild und Rollen/Rechte ausschließlich Administration; Seiten/News/Termine in Webseitenverwaltung; Konto nur persönliche Einstellungen, Passwort/MFA und später Benachrichtigungen.

Gemeinsame Komponenten für Tabellen, Filter/Suche/Pagination, Sortierung, Formfelder, Fehler, Status, Aktionsleisten, Bestätigungen, Leerzustände, Druckansichten. Keine Kachelpflicht, keine willkürlichen Modul-Shells. Dashboard priorisiert tatsächliche Fälligkeiten, Überfälligkeit, Handlungsbedarf und berechtigte News; Module liefern geprüfte Adapter, keine Platzhalter mit erfundenen Zahlen. WCAG 2.2 AA Ziel, Browser-/Tastaturtests pro Modul und Gesamtprüfung. Navigation ist keine Autorisierung.

Vereinsidentität unter Administration (Name, Untertitel, Logo, Favicon, Titelbild) direkt speichern und öffentlich übernehmen; getrennte Seite Erscheinungsbild für Designvorlage, Schriften, Farben, Layout und öffentliche Navigation mit bisheriger Vorschau-/Entwurfsfreigabe. Direktübernahme benötigt beide bestehenden Theme-Rechte, keine stillschweigende Veröffentlichung von Designentwürfen.

CMS-Statusanzeigen verwenden gemeinsame farbliche Labels mit eindeutigem Text und dekorativem Symbol. Veröffentlichungszustand und Zielgruppe werden getrennt angezeigt; bei gleichzeitig wirksamer Veröffentlichung, geplantem Stand und neuerem Entwurf jeweils die zugehörige Zielgruppe. Keine Bedeutungsübermittlung allein durch Farbe.

Der gemeinsame Rich-Text-Editor verwendet gruppierte lokale SVG-Iconbuttons mit deutschen zugänglichen Namen und Tooltips, sichtbarem aktivem Format, Tastaturfokus und mindestens 44px großen Bedienflächen. Die Formatierungsleiste grenzt unmittelbar an die Schreibfläche. Bestehende Link-, Tabellen- und Medienwerkzeuge sowie das Inhalts- und Berechtigungsmodell bleiben erhalten.

Tabellenwerkzeuge befinden sich in einem kompakten, tastaturbedienbaren Dropdown der Formatierungsleiste unmittelbar über der Schreibfläche. Tabellenaktionen sind nur im passenden Kontext verfügbar; Links und Bilder bleiben separate Werkzeuge.

Veröffentlichungsaktionen stehen einheitlich bei Nachrichten, Seiteninhalten und Erscheinungsbild direkt unter dem Seitenkopf, oberhalb der Bearbeitungsformulare. Bei veröffentlichungsfähigem Entwurf und vorhandener Berechtigung erscheint genau ein Veröffentlichungsformular; Sperren, Bestätigung und geplante Veröffentlichung bleiben unverändert. Ohne ausstehenden Entwurf bleibt das Formular ausgeblendet (Erscheinungsbild behält die deaktivierte Statusanzeige).
