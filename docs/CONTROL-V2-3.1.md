# Control v2 für Kienzlefon 3.1 und T2med 1.7

> Historischer Stand. Für die aktuelle Telefonwahl mit T2med 1.8 gilt [Control v2 nach Nebenstellennummer](CONTROL-V2-3.2.md). Die früheren Telefonzuordnungen und Schaltkennungen sind entfallen. Für die Rufgruppen gilt der [aktuelle Vertrag](ANLAGENSTEUERUNG.md).

Verbindlicher Vertrag zwischen den beiden Modulen. Der Präfix aller Routen ist `/control/v2`. Fon 3.1 wird zuerst installiert. Die App-API der Middleware bleibt unverändert. Kein neuer AMI- oder root-Socket-Zugang für die Middleware.

## Transport und Einrichtung

- Die Fon-Seite bindet eine konkrete private IP und lässt genau die ausgewählte Quell-IP zu. Port 8767 ist der Vorschlag. Bei einer Kollision mit dem bestehenden HTTP-Listener für die Migration einen anderen Port oder eine andere private Adresse auswählen. HTTPS ab TLS 1.2 mit SHA-256-Pin über das vollständige DER-Serverzertifikat, 64 kleine Hexzeichen ohne Trennzeichen. Der Installer prüft den Pin vor dem ersten Senden von Code oder Token. Keine Weiterleitungen. HTTP ausschließlich bei echtem Loopback auf beiden Seiten.
- T2med wählt getrennt davon die Bind-Adresse der eigenen App-API, das Ziel von Fon und ggf. die lokale Quell-IP der Verbindung zu Fon. Updates erhalten diese Auswahl. Die Quell-IP muss mit der an Fon sichtbaren Adresse übereinstimmen.
- Fon erzeugt einen Einmalcode (32 kleine Hexzeichen, 10 Minuten). T2med erzeugt und speichert ein zufälliges Diensttoken mit 64 kleinen Hexzeichen und Modus 0600. Vor dem ersten Versuch dauerhaft sichern. Fon erhält dessen SHA-256 über die 64 ASCII-Zeichen ohne LF. Keine Geheimnisse in URLs, argv, Protokollen oder Modulstatus.
- `POST /pair` ohne Bearer, JSON `{"code":"…","token_sha256":"…","clients":[{"client_id":"desk","extension":"201","permissions":["read","dial","transfer","routing"]}]}`. Bei Erfolg HTTP 200 mit dem Verbindungsobjekt. Der Code ist verbraucht. Nach Antwortverlust mit demselben Token `GET /connection` prüfen. Bei Reparatur den vorhandenen Zugang wiederverwenden. Bei Verlust von Token oder Berechtigungen ist Freigabe auf der Anlage erforderlich.
- Alle weiteren Aufrufe mit `Authorization: Bearer <Token>`. JSON-Fehler `{"error":{"code":"…","message":"…"}}`, insbesondere 401 ungültiger Zugang, 403 fehlendes Recht, 409 `revision_conflict`, 503 `state_unavailable`.

## Verbindung

`GET /connection` und `POST /connection` liefern HTTP 200 und das folgende Objekt. Das Beispiel kürzt die Revision.

```json
{"schema_version":2,"pbx_id":"praxis","pbx_epoch":"2abc8500-5ef2-4c14-a025-3ace00621df4","installation_id":"641ae3d5-f941-48b0-b43e-c62bb6b964d2","revision":"…","available":true,"permissions":["directory","read","dial","transfer","routing","live","statistics"],"clients":[{"client_id":"desk","extension":"201","permissions":["read","dial","transfer","routing"]}],"pending":[]}
```

`installation_id` ist eine UUID v4. `revision` ist eine opake SHA-256-Kennung wie in `directory` und `state`. `available` bestätigt die aktuelle Anlagenverbindung. `pbx_epoch` darf bei Ausfall null sein. `permissions` ist die Liste global erlaubter Rechte. `clients` enthält die wirksamen Freigaben, `pending` die noch zu prüfenden Client-IDs als Liste von Strings.

`POST /connection` sendet genau `{"revision":"…","clients":[…]}` mit dem vollständigen gewünschten Stand. `client_id` gemäß bestehendem ClientId-Format, `extension` als Zeichenkette oder leer. `permissions` pro Client ist eine Teilmenge von `read`, `dial`, `transfer`, `routing`. Für die Gesprächssteuerung ist `read` erforderlich. `routing` ist unabhängig von einem eigenen Telefon. Ein leerer Clientbestand ermöglicht die Übersicht. Kein Wildcard-Client. Entzug sofort, Erweiterungen und widersprüchliche Bindungen nur nach expliziter Fon-Freigabe. Die Middleware behält ihre eigene Sollkonfiguration. Unveränderte Einträge nicht laufend neu senden. Keine Bindung aus Browserangaben übernehmen.

## Nutzdaten

| Methode und Pfad | Vertrag |
| --- | --- |
| `GET /directory` | Übersicht ohne eigenen Arbeitsplatz mit `directory`. Bisheriges Verzeichnisformat |
| `GET /state`, `/extensions`, `/events`, `/calls/<id>`, `/transfers/<id>`, `/requests/<id>` und Gesprächs-POSTs | [Bisherige Gesprächssteuerung](TELEFONIE-3.0.md), explizite Client-ID, wirksame Einzelrechte |
| `GET /plant/capabilities`, `GET /plant/state` | Bisherige v1-Nutzdaten direkt mit `schema_version=1`, über den v2-Zugang mit `live` |
| `GET /routing/workplaces`, `POST /routing/requests`, `GET /routing/requests/<id>` | Bisherige v1-Nutzdaten direkt. Nur freigegebene Arbeitsplätze, Sperren der Anlage bleiben wirksam |
| `GET /statistics` | `{"schema_version":2,"pbx_id":"…","pbx_epoch":"…","call_statistics":{"today":{…}}}` mit `statistics`. Identische Tagesstruktur wie in T2med CallStatistics, Europe/Berlin, alle elf Routen, Teilzeiträume und Lücken. Fon erfasst lokal dauerhaft. Nach Verbindungsverlust Tagesstand neu laden, keine Summen addieren. |
| `GET /occupancy` | `{"schema_version":2,"pbx_id":"…","pbx_epoch":"…","available":true,"active_channels":0,"busy":false}`. Für jede gültige Installation. Alle aktiven Asterisk-Kanäle einschließlich Fax. Nur bei bestätigtem freien Stand aktualisieren. |

## Wechsel

Bisherige Verbindungen bleiben bis zur bewussten Umstellung erhalten. T2med prüft Verbindung, Verzeichnis, freigegebene Arbeitsplätze, Anlagenstatus, Statistik und Belegung mit dem neuen Zugang und bestätigt die erfolgreiche Übernahme in seinem Installer. Erst anschließend die alten Middleware-Zugänge im Fon-Webadmin ausdrücklich stilllegen. Keine automatische Rückkehr zu v1, AMI oder Socket. Historische Daten der Middleware bleiben bei der Middleware. Die neue Tageserfassung weist einen angebrochenen ersten Tag als unvollständig aus.

Im Installer `--konfigurieren` und **T2med Control v2** wählen. Die Fon-Seite bestätigt die neue Bindung vor der Codeausgabe am Terminal. Alternativ im passwortgeschützten Webadmin über HTTPS oder Loopback einen Code abrufen. Das Zertifikat bleibt für dieselbe IP erhalten. Den Fingerabdruck über einen vertrauenswürdigen Weg vergleichen. Bei einem Wechsel von Adresse, Port oder Fingerabdruck die Gegenseite bewusst neu konfigurieren.

Für die Stilllegung in Fon müssen innerhalb von fünf Minuten mit demselben aktiven Dienstzugang, derselben Revision, Netzwerkbindung und Anlagenlaufzeit die erfolgreichen Abrufe von `connection`, `directory`, `occupancy` ohne Belegung, bei Freigabe `plant/state` und `statistics` sowie `state?client_id=…` für alle leseberechtigten Arbeitsplätze vorliegen. Zusätzlich prüft Fon direkt vor der Stilllegung die Kanäle. Im Webadmin **Zugänge aktualisieren** wählen und die Übernahme ausdrücklich bestätigen. Ab dann sind die alten T2med-Identitäten gesperrt. Andere Dienste behalten ihre eigenen Zugänge.

## Betriebsgrenzen

- Bindung an eine aktive Adresse in RFC-1918-Netzen, IPv6-ULA oder Loopback. Port 1024 bis 65535. Für gemeinsames lokales HTTP ist die bestehende Loopback-Bindung nutzbar. Separates lokales TLS benötigt einen freien Port, beispielsweise 8768. Bei getrennten Rechnern müssen die lokale Firewall und das VPN die ausgewählte TCP-Verbindung zulassen. Der Dialog ändert keine Firewallregeln. Für `plant/state` liefert `X-Kienzlefon-Display: 1` zusätzlich `ai_enabled`.
- Maximal 512 Arbeitsplätze je Übermittlung. Für die Kopplung und den Abgleich höchstens 128 KiB JSON. Die Rufgruppenrichtlinie der Anlage bleibt die Obergrenze für `routing`. Eine entfernte Nebenstelle verliert ihre Zuordnung auch dann, wenn die Nummer später neu angelegt wird.
- Im Webadmin bedeutet **Sperren** eine vorübergehende Unterbrechung. **Zugang widerrufen** entfernt die Freigabe. Danach ist ein neuer Einmalcode erforderlich.
