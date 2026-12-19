# ADR-0020: Persönliches Kalenderabo als begrenzte Leseberechtigung

Status: Ownerentscheidung für #49; lokale Implementierung, unabhängige
Sicherheitsprüfung und Produktionsfreigabe offen.

## Entscheidung

Das persönliche ICS-Abo darf nach ausdrücklicher Ownerentscheidung auch
Vorstandstermine enthalten. Der hochentropische widerrufbare Bearer-Link ist
ausschließlich für diesen lesenden Feed eine Ausnahme von sitzungsgebundener
MFA. Er ist weder eine Sitzung noch ein Grant für andere Endpunkte. Ausstellung,
Erneuerung und Widerruf erfordern eine gültige MFA-Sitzung und CSRF. Der Token
hat kein automatisches Ablaufdatum und wird nur als Digest gespeichert.

Jeder Abruf prüft aktuelle Kontoeignung, aktive Mitgliedsbindung, ein gültiges
MFA-Gerät und die aktuellen expliziten Objekt-Grants. Zielgruppen werden vor
der begrenzten Abfrage gefiltert; Teilnehmerlisten fehlen. Widerruf und Rotation
entwerten alte Tokens. Ergebnisse und Linkausgabe sind nicht cachebar; der
Feed und die einmalige Linkausgabe senden `Referrer-Policy: no-referrer`.
Der Django-Logfilter redigiert den Feedpfad; das konfigurierte Gunicorn-Format
enthält keinen Pfad, und die vorhandene Caddy-Konfiguration aktiviert kein
Access-Logging. Weiter vorgeschaltete Proxys und reale Kalenderclients müssen
vor Freigabe separat geprüft werden.

Die aktuelle MFA-Epoch und die konkrete Geräteidentität werden bei Ausstellung
gespeichert und bei jedem Abruf verglichen. Geräteersatz, Recovery und jede
andere Epoch-Erhöhung entwerten frühere Links dauerhaft; Altbestände ohne diese
Bindung bleiben ungültig und erfordern eine Neuausstellung. Der bestehende
Account-/Mitglieds-Adapter verlangt eine eindeutige verifizierte E-Mail-Adresse;
das bleibt unverändert und ist keine zusätzliche Feed-Berechtigung.

## Folgen und Grenzen

Wer den Link besitzt, kann bis zu Widerruf, Rotation oder fehlender aktueller
Berechtigung den entsprechenden Kalender abrufen. Das UI muss vor Weitergabe
und Nutzung durch unzuverlässige Kalenderdienste warnen. Bei mehr als 500
Terminen verweigert der Feed die Ausgabe statt still zu kürzen. MFA-Gerät und
Berechtigungen werden bei jedem Abruf frisch überprüft; kein Token erzeugt
eine MFA-Sitzung. Ein abgelehnter Abruf wegen temporär fehlender Kontoeignung
ist kein automatischer Widerruf des Links.

Aufbewahrung von Auditmetadaten, Migration/Backup, Lastwirkung, Browser- und
Clientverhalten, Logging aller produktiven Komponenten und unabhängiger
Security-Review bleiben Release-Gates. Keine Produktionsaktivierung aus dieser
Entscheidung ableiten.
