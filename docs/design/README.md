# Designlabor – Review #147

## Lokal öffnen

```bash
git fetch origin
git worktree add ../imkerverein-design origin/feature/147-design-concepts
cd ../imkerverein-design
xdg-open docs/design/index.html
```

Alternativ die Datei direkt im Browser öffnen. Kein Django, keine Installation, kein Netzwerk nötig. Der separate Worktree lässt einen laufenden Entwicklungsbranch unverändert.

## Vergleich

| Variante | Charakter | Öffentliche Seite | Portal |
|---|---|---|---|
| A Natur & Heimat | Waldgrün, Creme, Honig, Serifentitel | ruhige, regionale Anmutung | klassische Seitenleiste |
| B Honig & Charakter | kräftiges Honiggelb, dunkler Kontrast, markante Sans-Serif | gelber Einstieg, kompakte Elemente | auffällige Aktionskarte, Seitenleiste |
| C Klar & digital | helles Salbeigrün, reduzierte Sans-Serif | luftiger, moderner Einstieg | horizontale Navigation |

Design und Ansicht sind unabhängig umschaltbar. Alle Varianten verwenden identische fiktive Inhalte; die Illustration und Wort-/Bildmarke sind Platzhalter, keine freigegebenen Vereinsassets. Interne News verlinken auf die jeweilige Demo-Sektion; die Detailvorschau löst keine fachlichen Aktionen aus.

## Review vor #30

- Desktop und 360px, Tastatur, sichtbarer Fokus, Kontraste, Vergrößerung und Screenreader prüfen; WCAG 2.2 AA ist Ziel, keine bestätigte Konformität.
- Eine Richtung bzw. Kombination auswählen; echte Vereinsbilder/Logo und Inhalte erst nach Freigabe G1 verwenden.
- Danach Tokens und Komponenten in bestehende Django/Tailwind-Struktur übernehmen, mit optionalem HTMX nach Bedarf. Vereinsidentität gemäß #31 konfigurierbar machen.
- Keine Übernahme der Demo-Daten, Inline-Skripte oder Zugriffsannahmen in Produktion; echte Berechtigungen bleiben serverseitig.
- Kein neues Hosting, keine Abhängigkeiten, keine Migrationen. Dieses Labor liegt ausschließlich in docs/; #30 wartet weiterhin auf #4.

Status: erste visuelle Entwürfe; manuelle Browser-/Accessibility-Abnahme und Designentscheidung offen.

## Designentscheidung (14.12.2026)
A Natur & Heimat ist der gewählte Standard (weiche Abrundung, Seitenleiste im Portal). B/C bleiben als alternative Themes erhalten. #30 implementiert das gemeinsame Designsystem mit typisierten Tokens; #31 die persistente Administration mit Presetwechsel, individuellen Einstellungen, Vorschau, Kontrastvalidierung, Publikation und Historie. Kein Neustart oder Deployment bei Designwechsel. Die HTML-Vorschau bleibt ein isolierter Prototyp, keine produktive Konfigurationsoberfläche.
