# Kienzlefon 3.2.2 · Telefonwahl nach Nebenstellennummer

Ergänzung zum [Vertrag 3.1](CONTROL-V2-3.1.md). Transport, TLS-Pin, PBX-Identität, Diensttoken, Anlagenstatus, Statistik und Rufgruppen bleiben erhalten. Alle Pfade unten beginnen mit `/control/v2`. Die App spricht nur mit der Middleware. Die App-Zuordnung für GDT bleibt davon unabhängig.

## Änderungen in 3.2.1

Die App-Telefonie verwendet ausschließlich `extension`. Der Dienst lehnt Telefonaufträge mit `client_id` oder `source_extension` ab. Dasselbe gilt für Telefonzuordnungen in `POST /pair` und `POST /connection`. Frühere separate Telefonschlüssel und der lokale Kopplungssocket gewähren keinen Zugriff mehr.

### Reihenfolge für Bestandsanlagen

- **Freie Telefonwahl bereits aktiv**. Dienstzugang und Schlüssel bleiben erhalten. Die Kopplung muss nicht wiederholt werden.
- **Control v2 mit alten Telefonzuordnungen**. Mit den bisherigen Versionen Fon 3.2 und T2med 1.8 möglichst vor dem Update auf die freie Telefonwahl wechseln. Liefert Fon noch Telefonrechte in `clients`, zuerst Fon aktualisieren. Die bereinigte Middleware akzeptiert dort ausschließlich Rufgruppenrechte. Den bestehenden Dienst anschließend wie unten beschrieben prüfen und die Umstellung bestätigen. Bis dahin bleibt die App-Telefonie gesperrt. Der Wert `legacy` in `phone_access.mode` kennzeichnet nur den ausstehenden Wechsel.
- **Nur Socket oder AMI vorhanden**. Einen neuen Control-v2-Zugang über den Einmalcode einrichten. Eine GDT-Zuordnung ersetzt die Kopplung nicht.

## Neue Kopplung

Im Fon-Installer oder unter **T2med · Control v2** die App-Telefonie für aktuelle und künftige Nebenstellen erlauben. Die globalen Rechte begrenzen den Zugang. Ein bestehender Dienst erhält beim Update keine neuen Rechte. Einmalcode und Token wie in 3.1 behandeln.

Für die App-Telefonie bei `POST /pair` den Verzeichnismodus wählen.

```json
{"code":"…","token_sha256":"…","phone_access":{"mode":"directory"}}
```

`clients` ist optional und dient ausschließlich separaten Rufgruppenrechten. Die Middleware verwendet dafür weiterhin `GET /routing/workplaces` und `/routing/requests`. Die Kennung bezieht sich nur auf den autorisierten Bediener. Das Feld `extension` der Berechtigung bleibt leer. Im Schaltauftrag bezeichnet `extension` das zu ändernde Gruppenmitglied. Beispiel für eine zusätzliche Routing-Identität im Auftrag.

```json
{"clients":[{"client_id":"empfang","extension":"","permissions":["routing"]}]}
```

`GET /connection` und die Kopplungsantwort enthalten die bekannten Felder inklusive `installation_id`, `revision`, `pbx_epoch`, `available`, `permissions`, `clients` und `pending`. Der neue Bereich sieht im aktiven Betrieb beispielsweise so aus.

```json
{"phone_access":{"mode":"directory","permissions":["dial","read","transfer"]}}
```

Nur die effektiven Rechte unter `phone_access.permissions` für die Telefonsteuerung verwenden. Ohne `directory`, `read` oder ohne administrative Freigabe bleiben diese Rechte leer. Der globale Wahlschalter einer parallelen Altanbindung bleibt wirksam. Die Warteschlangenrechte richten sich weiterhin nach `routing`, dem autorisierten Bediener und der Fon-Richtlinie. Ein Wechsel des eigenen Telefons ändert sie nicht. `POST /connection` mit `revision` und `clients` kann im Verzeichnismodus nur die separaten Routing-Identitäten abgleichen. Erweiterungen erfordern weiterhin administrative Freigabe.

## Geprüfter Wechsel eines vorhandenen Dienstzugangs

1. Bisherige Verbindung beibehalten. Im Fon-Webadmin die App-Telefonie der Installation erlauben und speichern. Bei einem bisherigen Control-v2-Dienst meldet `GET /connection` dann `phone_access.mode = "legacy"` und die möglichen Rechte. Fehlt der Bereich, ist der Wechsel noch nicht freigegeben oder die Basis zu alt.
2. Mit dem zusätzlichen Header `X-Kienzlefon-Phone-Mode: directory` zuerst `GET /directory` und dann für ein dort gefundenes Telefon `GET /state?extension=201` samt Sitzungs- und Instanzheadern abrufen. Beide Antworten müssen `probe_only: true`, `available: true`, dieselbe PBX, Laufzeit und Revision zeigen. Die Probe liefert keine Gespräche oder Schaltmöglichkeiten.
3. Übernahme im Middleware-Installer ausdrücklich bestätigen. Bei freier Anlage innerhalb von fünf Minuten ohne Probeheader `POST /connection` senden.
   
   ```json
   {"revision":"…","phone_access":{"mode":"directory"}}
   ```
   
   Danach `GET /connection` erneut prüfen, auch bei Antwortverlust. Fon ignoriert bisherige Telefonbindungen bereits beim Einlesen. Schon freigegebene Rufgruppenkennungen bleiben nur mit ihrem Routingrecht erhalten. Kein automatischer Rückfall. Bisherige AMI-Zugänge nach bestätigter Übernahme separat stilllegen. Zur Stilllegungsprüfung genügt im Verzeichnismodus ein erfolgreicher regulärer Telefonstatus zusätzlich zu den bisherigen Verbindungs-, Verzeichnis-, Belegungs-, Live- und Statistikprüfungen.

## Verzeichnis und persönliche Auswahl

`GET /directory` liefert `schema_version: 2`, `pbx_id`, `pbx_epoch`, `available`, `revision` und `extensions`. Beispiel für einen Eintrag mit gekürzter technischer Kennung.

```json
{"extension":"300","label":"Hausbesuch","state":"idle","instance_id":"…"}
```

Die Liste umfasst die logischen SIP- und externen Telefone. Die Nummer ist immer ein String. Dienstnummern und KI-Slots sind keine eigenen Telefone. Die Zuordnung zum Mobilziel bleibt in Fon. Verzeichnis regelmäßig und bei Änderungen sowie nach Wiederverbindung neu lesen. App-Auswahl persönlich speichern. Geänderte oder entfernte Instanzen verwerfen, bevor eine Nummer erneut ausgewählt wird. Bei fehlender Verbindung keinen freien Zustand vortäuschen.

Die Middleware bildet für jede autorisierte persönliche Telefonwahl eine eigene zufällige UUID v4. Bei einem neuen Benutzer oder einem bewussten Wechsel eine neue Sitzung bilden. Dieselbe Auswahl bei einem reinen Verbindungsabbruch mit derselben Sitzung fortsetzen. Diese Kennungen werden intern verwaltet und dürfen nicht aus einem frei wählbaren Benutzernamen oder der GDT-Zuordnung stammen.

| HTTP-Header für alle Telefonaufrufe | Wert |
| --- | --- |
| `X-Kienzlefon-Session` | Sitzungs-UUID v4, Kleinbuchstaben mit Bindestrichen |
| `X-Kienzlefon-Instance` | Aktuelle `instance_id` der eigenen Nebenstelle, 64 kleine Hexzeichen |
| `X-Kienzlefon-Revision` | Bei POST zusätzlich die aktuelle Verzeichnisrevision, 64 kleine Hexzeichen |

Diese Header ergänzen den Dienst-Bearer. Für `/directory` und `/connection` genügt die Dienstauthentifizierung. Der Probeheader wird nur beim Wechsel benötigt.

## Aufrufe im aktiven Modus

- GET mit `?extension=300` für `/state`, `/extensions`, `/requests/<id>`, `/calls/<id>` und `/transfers/<id>`. Ereignisse über `GET /events?extension=300&pbx_epoch=<uuid>&after=<event_seq>`. Bei ungültigem Cursor oder neuer Laufzeit mit einem frischen Status beginnen. Den zurückgegebenen Cursor auch bei leerer Ereignisliste übernehmen.
- Statuszeilen verwenden `extension` und `instance_id` sowie die bisherigen Felder `label`, `state`, `own_phone`, `dial`, `transfer_target` und `click_to_dial_source`. Die Telefonantwort enthält zusätzlich oben `extension` und `instance_id`. Das Feld `extension` eines einzelnen Ereignisses oder Gesprächsabschnitts bezeichnet weiterhin den jeweiligen Teilnehmer.
- POST mit JSON und den drei Headern. Beispiele in der Reihenfolge Wahl, interne Wahl, Rücksprache und Abschluss oder Abbruch. Alle UUIDs sind Platzhalter für echte eindeutige IDs.

```json
{"pbx_id":"praxis","request_id":"…","extension":"300","target_type":"external","target":"02331999999"}
```

```json
{"pbx_id":"praxis","request_id":"…","extension":"201","target_type":"internal","target":"300"}
```

```json
{"pbx_id":"praxis","request_id":"…","extension":"201","call_id":"…","mode":"attended","target_type":"internal","target":"300"}
```

```json
{"pbx_id":"praxis","request_id":"…","extension":"201"}
```

Die ersten beiden Aufträge gehen an `/calls`, die Vermittlung an `/transfers` mit `blind` oder `attended`. Für `/transfers/<transfer_id>/complete` und `/transfers/<transfer_id>/cancel` dieselbe autorisierte Sitzung wie für den Beginn der Rücksprache nutzen. Ein angenommener Auftrag liefert HTTP 202 mit `request.extension`. Der bestätigte Gesprächszustand und `allowed_actions` sind maßgeblich. Eine Übergabe ist noch keine Verbindung. Die Detailansicht einer Vermittlung nennt ihre Quelle in `transfer.extension`.

Bei unklarem Ausgang `/requests/<id>` mit derselben Sitzung prüfen. Identische Wiederholung mit derselben Auftrags-ID löst keinen zweiten Ruf aus. Bei 409 `revision_conflict` Verzeichnis und Auswahl neu prüfen. Einen alten Auftrag niemals automatisch auf eine neue Instanz übertragen. Bei 401/403, neuer Laufzeit, gelöschtem Telefon oder Sitzungswechsel alte Gesprächsdaten und ausstehende Aktionen aus der Anzeige entfernen. Explizit extern eingegebene Mobilnummern bleiben wählbar, auch wenn sie in Fon ein privates Ziel sind.

Die lokalen HTTP-Tests stehen in `tests/test_control32.py`. Die Abnahme mit neuer Middleware und App muss zusätzlich die persönliche Wahl ohne GDT, zwei parallele Benutzer, getrennte Rufgruppenrechte, Reconnect und die Vermittlung in beide Richtungen prüfen.
