# Control v2 und automatische Kopplung mit T2med

> Historischer Stand. Für die aktuelle Telefonwahl mit T2med 1.8 gilt [Control v2 nach Nebenstellennummer](CONTROL-V2-3.2.md). Die unten beschriebenen alten Telefonzuordnungen sind entfallen.

**Ab Fon 3.1 und T2med 1.7** gilt der [gemeinsame Control-v2-Vertrag](CONTROL-V2-3.1.md). Die folgenden Angaben beschreiben den bisherigen Betrieb während der Migration.

Verbindlicher Vertrag für Kienzlefon 3.0.2 und den nächsten Middleware-Stand. Kopplungsprotokoll 1, Control v2 und Modulschnittstelle 1 haben getrennte Versionsnummern.

## Betrieb und Reihenfolge

1. **Kienzlefon 3.0.2** stellt den Control-Dienst und die lokale Kopplung bereit. Für die Kombination mit Kienzlefax gelten weiterhin Telefoniebasis, Praxisqueue und Kapazitätskontrolle ab 3.3.19. Eine bestehende `pbx_id` bleibt erhalten. Abweichende IDs in Steuerung, Statistik oder Middleware verhindern den Wechsel.
2. **T2med 1.6.2** ist der vereinbarte Zielstand für den lokalen Kopplungsdienst. 1.6.0 und 1.6.1 bleiben als Bestand für die gestufte Migration zulässig. Sie beherrschen das neue Kopplungsprotokoll noch nicht. Die Middleware richtet zuerst ihre v1-Zugänge und den Statistikzugang ein. Sie startet ihren Dienst und den Kopplungshelfer. Nach Installation, Update, Nachrüstung und Änderungen der Arbeitsplatzkonfiguration ruft ihr lokaler Installer oder ein privilegierter Synchronisationsdienst den Fon-Helfer auf.
3. **Telepraxis-App 3.9.3** ist der Zielstand für die unabhängige Anzeige von Übersicht und eigenem Telefon. App und Middleware sind eigene Entwicklungsaufträge. Die Versionsangaben sind Mindestziele für diese Funktionen und setzen die unten beschriebene Implementierung voraus.
4. **Universalinstaller 1.13** verwendet weiter Modulschnittstelle 1. Keine neuen Parameter. Bei gemeinsamer Neueinrichtung mit `--mit-t2med` zuerst Fon und danach T2med ab 1.6.2 einplanen. Den Mindeststand für die neue Kombination in der Planauswahl berücksichtigen. Bei Updates der Middleware auch ohne erneuten Fon-Schritt synchronisieren. Die abschließende Prüfung der Kopplung gehört in den Middleware-Schritt. `--pruefen` bleibt lesend. Der Schalter `funktionen.t2med` im Modulstatus bedeutet eingerichtet. Die Bereitschaft ergibt sich aus der Laufzeitprüfung.

Der interne Aufruf für die Middleware lautet `/opt/kienzlefon/venv/bin/kienzlefon-control-setup --config /etc/kienzlefon/kienzlefon.toml pair`. Keinen Konfigurations- oder Socket-Lock halten, der dabei die Gegenrichtung blockiert. Danach `pair --status` aufrufen. Die Ausgabe ist ein JSON-Objekt mit `state`, `mode`, `code`, `count` und `message`. Exit 0 bei bestätigter Verbindung, 3 bei ausstehender Prüfung. Der Änderungsaufruf kann zusätzlich 4 bei belegter Anlage und 6 bei offener Wiederherstellung liefern. Bei einem regulären Update den Dienst zunächst hochfahren und für den erneuten Statusabruf den nächsten Control-Abgleich abwarten. Der Fon-Installer verwendet `pair --auto` und kann vor der Erstkopplung mit einem deutlichen Hinweis auf den fehlenden Dienst oder Zuordnungskonflikte abschließen. Wiederholungen mit gleichen aktiven Rechten erhalten die Schlüssel.

Für die Praxis genügt **T2med-Verbindung prüfen/reparieren** im Fon-Webadmin. Der Zeitstempel bezeichnet die letzte Prüfung. Bei einem Konflikt je betroffenem Arbeitsplatz die Nebenstelle oder „Keine Gesprächsfreigabe“ bestätigen. Wenn Gespräche oder Faxkanäle aktiv sind, läuft der bisherige Betrieb weiter. Nach deren Ende erneut prüfen. Keine manuelle Schlüsselübergabe.

## Zuständigkeiten und Dateien

| Besitzer | Aufgabe |
| --- | --- |
| Fon | Telefonieverzeichnis einschließlich privater Ziele, `/etc/kienzlefon/call-identities.json` mit SHA-256 und expliziten `allowed_clients`, `t2med-pairing.json` für Bestätigung und wirksame Rechte, jeweils privat mit Modus 0600 |
| T2med | `/etc/kienzlefon-t2med/directory.token` für `t2med-directory` und `/etc/kienzlefon-t2med/calls.token` für `t2med-phone`, je eigene reguläre Datei im Besitz des Dienstkontos, 0600 |
| Fon und T2med jeweils selbst | Bisherige getrennte v1-Identitäten für Live-Zähler und Rufgruppen, AMI-Konto für Statistik. Keine Wiederverwendung dieser Zugänge für v2 |

Die Middleware erzeugt für jeden fehlenden neuen Zugang 32 kryptographisch zufällige Bytes als 64 kleine Hexzeichen. Ein abschließender Zeilenumbruch in der Datei gehört weder zum Bearer-Token noch zum SHA-256 über die 64 ASCII-Zeichen. Bestehende gültige Schlüssel weiterverwenden. Fehlt bei der Middleware ein bereits registrierter Schlüssel, darf sie keinen Ersatz aktivieren. Bei einer fehlenden Fon-Registrierung denselben nachweisbaren Schlüssel erneut registrieren. Widersprüche, doppelte Schlüssel oder ein unzulässiger Dateimodus sperren die Kopplung. Keine automatische Rotation. Tokens, Prüfdaten, Zugangsdigests und Mobilziele gehören weder in Protokolle noch in App, Modulstatus oder Installationsarchiv. Jeder Partner schreibt ausschließlich eigene Dateien.

Die geschützte `/etc/kienzlefon/middleware-connection.toml` bleibt im bisherigen Format. Der folgende Abschnitt gilt für SIP und externe Ziele gleichermaßen.

```toml
[call_control]
schema_version = 2
path = "/control/v2"
pbx_id = "praxis"
```

Bei einem bisherigen AMI-Betrieb liest 1.6.1 bereits das Vorhandensein des Abschnitts als Umschaltung. Deshalb liegt während der Vorbereitung die erweiterte Übergabe separat als `middleware-connection.pending.toml` mit 0600 bereit. Der neue Helfer darf sie für die Vorbereitung lesen. Die bisherige aktive Übergabe bleibt bis zur Bestätigung wirksam. Bei neuen Installationen und bereits geschützten Anlagen steht der Abschnitt direkt in der aktiven Datei. Der Abschnitt allein bestätigt keine erfolgreiche Kopplung. Nach erfolgreicher Übernahme entfällt die Vorbereitungsdatei.

## Control v2

HTTP auf der bestehenden privaten Control-Adresse, lokal standardmäßig `127.0.0.1:8767`. `Authorization: Bearer <Token>` nur vom Dienst. Aufruf `GET /control/v2/directory` mit `t2med-directory`, ohne Parameter und ohne Arbeitsplatz. Diese Identität hat eine leere Clientliste und darf ausschließlich das Verzeichnis lesen. Beispiel mit gekürzter Revision.

```json
{
  "schema_version": 2,
  "pbx_id": "praxis",
  "pbx_epoch": "2abc8500-5ef2-4c14-a025-3ace00621df4",
  "revision": "…",
  "available": true,
  "extensions": [{"id":"201","label":"Empfang","state":"ringing"},{"id":"300","label":"Hausbesuch","state":"idle"}]
}
```

- Zustände `idle`, `ringing`, `busy`, `offline`, `unknown`. `dialing` wird für die Übersicht zu `busy`. SIP-Gerätemeldungen ergänzen die Rufereignisse. Bei einem externen Ziel bezeichnet `idle` den freien Anschluss aus Sicht der Anlage. Keine Aussage über sonstige Mobilfunkgespräche oder Netzabdeckung.
- Ohne bestätigten Anlagenzustand `available=false` und `unknown`. Bei fehlender Verbindung, Authentisierungsfehler oder falscher Anlage auch im Middleware-Cache alte Frei-Anzeigen verwerfen und Steuerung sperren.
- `t2med-phone` verwendet die [Gesprächsschnittstelle](TELEFONIE-3.0.md) mit expliziter `client_id`. `GET /control/v2/state?client_id=desk` liefert genau ein `own_phone=true`, sofern der Arbeitsplatz freigegeben ist. `revision` ist eine opake SHA-256-Kennung für Anlagen- und Verzeichnisstand, Zuordnungen und Rechte. Sie bleibt bei normalen Gesprächsänderungen stabil. `pbx_epoch` bezeichnet die Anlagenlaufzeit, `event_seq` den Gesprächsstand. Bei Wechsel von Epoche oder Revision Zustand und Verzeichnis neu laden, offene Aufträge über ihre IDs abgleichen. Keinen Auftrag erneut mit einer neuen ID auslösen.
- Gespräche einschließlich Anwahl, Vermittlung, Rückfrage, Parallelangeboten und Rufgruppenanrufen laufen über v2. Live-Zähler und Teilnahme an Normal und ROT bleiben bei [Control v1](ANLAGENSTEUERUNG.md) mit dessen eigener Revision und Rechten.

## Privates Kopplungsprotokoll 1

T2med stellt einen eng begrenzten, privilegierten lokalen Helfer bereit. Die normale Middleware behält ihr Dienstkonto. Der Helfer lauscht unter Linux auf `/run/kienzlefon-t2med-pairing/pairing.sock` (AF_UNIX, SOCK_STREAM, root:root, 0600, separates root-eigenes Verzeichnis 0700). Beide Seiten prüfen die effektive Gegenstellen-UID 0 über `SO_PEERCRED`. Der Helfer muss die Prüfungen vom laufenden Middleware-Dienst mit dessen tatsächlichen Schlüsseln durchführen lassen. Keine allgemeinen Kommandos oder frei wählbare Pfade akzeptieren. Getrennte Hosts erfordern eine gesondert abgesicherte Vermittlung. Ein entfernter AMI-Listener ersetzt diesen lokalen Dienst nicht.

Pro Verbindung genau eine Anfrage und eine Antwort als UTF-8-JSON-Objekt mit abschließendem LF, maximal 524288 Bytes einschließlich LF, keine doppelten Schlüssel. Frist 4 Sekunden für `status`, sonst 45 Sekunden. Objekte und leere Zuordnungstabellen als JSON-Objekte `{}` serialisieren, Listen als `[]`. Numerische Nebenstellen und Arbeitsplatzkennungen als Zeichenketten behandeln.

Jede Anfrage enthält `protocol_version: 1`, `operation` und `pbx_id`. Jede erfolgreiche Antwort gibt Version und Anlagenkennung unverändert zurück. Außer bei `status` sendet Fon zusätzlich `pairing_id` (UUID v4) und `revision` (64 kleine Hexzeichen). Beide Werte in jeder Antwort spiegeln. Eine Transaktion mit identischer ID und gleichem Inhalt muss wiederholbar sein. Bei abweichendem Inhalt `revision_conflict`. Die Zuordnungen der vorherigen aktiven Transaktion für eine Rücknahme aufbewahren. Beispiel für den ersten Austausch.

```json
{"protocol_version":1,"operation":"status","pbx_id":"praxis"}
```

```json
{
  "protocol_version": 1,
  "pbx_id": "praxis",
  "state": "blocked",
  "source_revision": "4b3b255bdc0e8ac36a1673ec9534c65f15a35b39c6e8ed8180db805fa915f440",
  "clients": [
    {"client_id":"desk","extension":"201","permissions":["read","dial","transfer"]},
    {"client_id":"laptop","extension":"","permissions":["read","dial","transfer"]}
  ]
}
```

### 1. status

Liefert immer die aktuelle `source_revision` der Middleware-Zuordnungen und Rechte als 64 kleine Hexzeichen und die vollständige Liste `clients` mit exakt den drei gezeigten Feldern pro Eintrag. Keine doppelte ID. `extension=""` bedeutet keine vorgegebene Nebenstelle. Alle administrativen und App-seitigen Einschränkungen bereits berücksichtigen. `read` ist für Gesprächssicht und Steuerung erforderlich. Ohne Gesprächssicht leere Berechtigungsliste liefern oder die ID auslassen. Eine ausdrückliche Sperre darf nicht als bloß fehlende Zuordnung erscheinen.

Vor der ersten Kopplung ist `state="blocked"` mit gültigem Inventar eine zulässige Antwort. Nach Abschluss liefert der Dienst zusätzlich `state="committed"`, `pairing_id`, `revision`, `mode`, `available`, `v1_ok`, `statistics_ok`, `pbx_epoch` und `hashes`. `hashes` ist stets ein Objekt mit genau `t2med-directory` und `t2med-phone` als Schlüsseln und den SHA-256-Hexwerten als Werten. Bereitschaft nur nach Prüfung des aktuellen Live-Dienstes, der normalen v2-Aufrufe, der eingerichteten v1-Zugänge und der AMI-Statistikverbindung melden. Ein unverändert gespeicherter letzter Erfolg genügt nicht.

### 2. prepare

Fon sendet zusätzlich `source_revision`, `mode`, `extensions` als sortierte Liste der Nebenstellennummern und `clients` als Objekt, beispielsweise `{"desk":{"extension":"201","permissions":["dial","read","transfer"]}}`. `mode` ist `full` bei mindestens einer Freigabe, sonst `directory_only`. Auch bei `directory_only` beide Schlüssel vorbereiten und `clients={}` verwenden.

Fon übernimmt eindeutige Bindungen und begrenzt sie auf die Schnittmenge der Freigaben. Jede Client-ID gehört zu höchstens einer Nebenstelle. Eine frühere explizite Beschränkung in `call-identities.json` bleibt eine Obergrenze. Ohne Freigabe unter `middleware.nebenstellen` entfallen Wahl und Vermittlung, ohne `click_to_dial` entfällt die Wahl. Das optionale Häkchen beim Anlegen eines Telefons erweitert die Fon-Freigabe ausdrücklich. Mehrdeutige oder veraltete Zielzuordnungen erfordern die Auswahl im Webadmin. Beim Löschen entfallen betroffene Freigaben. Der Dienst übernimmt den bestätigten Stand auch in den Folgemeldungen, ohne eine bisherige Auswahl an anderer Stelle stillschweigend neu zu aktivieren.

T2med prüft den unveränderten Quellstand, bereitet seine Konfiguration transaktional vor und antwortet mit `state="prepared"`, `mode` und `hashes`. Alle alten aktiven Zugänge bleiben bis zur Freigabe erhalten.

### 3. probe

Nach Prüfung der Digests richtet Fon ein auf 55 Sekunden begrenztes Lesefenster ein. Die `probe`-Anfrage enthält nur die gemeinsamen Felder. Der laufende Dienst prüft sofort mit dem jeweils zugehörigen Schlüssel

- `GET /control/v2/directory?pairing_id=<UUID>`
- je freigegebenem Arbeitsplatz `GET /control/v2/state?pairing_id=<UUID>&client_id=<URL-kodierte-ID>`.

Schema, ID, Revision, Verfügbarkeit, identische Epoche, erwartete Nebenstellen und je Arbeitsplatz genau ein passendes eigenes Telefon prüfen. In beiden Antworten stehen `probe_only=true`, `pairing_id` und ein eigener zufälliger Wert `proof`. Der Testzustand enthält keine Gespräche oder ausführbaren Aktionen. Nur für diese Prüfung verwenden. Die aktive Konfiguration kann zu diesem Zeitpunkt noch eine andere Revision haben.

Bei Erfolg antwortet der Helfer mit `state="verified"`, `mode`, `available=true`, `v1_ok=true`, `pbx_epoch`, `directory_proof` aus dem Verzeichnis und `proofs` als Objekt aus Client-ID und dem jeweiligen `proof`. Ohne gebundene Arbeitsplätze ist `proofs={}`. Weder Testwerte noch Schlüssel protokollieren.

### 4. commit

Fon sendet zusätzlich die geprüfte `pbx_epoch`. Der Dienst prüft unveränderten Quellstand und Epoche und bestätigt die reversible Übernahme mit `state="committed"`, `mode`, derselben `pbx_epoch`, `hashes`, `available=true`, `v1_ok=true` und `statistics_ok=true`. Er darf hier nicht auf die Veröffentlichung der neuen Fon-Revision warten. Bis diese regulär lesbar ist, keine neuen Steueraufträge dafür annehmen.

Erst nach dieser Bestätigung beschränkt Fon ein bisheriges AMI-Konto auf die Statistikereignisse `KienzlefonCallEntered`, `KienzlefonCallRoute` und `KienzlefonCallEnded`, trennt alte Sitzungen und schaltet die aktiven Zugänge frei. T2med verbindet die Statistik erneut. Bereits eingeschränkte externe Anschlüsse bleiben geschützt. Bei späteren Änderungen der Nebenstellen wechselt der Modus der AMI-Berechtigungen nicht. Die Middleware prüft nach Rückkehr des Fon-Helfers erneut den regulären Zugang und meldet das Ergebnis über `status`. Ein Verbindungsverlust löst keinen Rückfall auf die alte Gesprächssteuerung aus.

### 5. abort und Fehler

Bei `abort` den früheren Stand auch nach einem bereits bestätigten `commit` wiederherstellen und `state="aborted"` zurückgeben. Eine inaktive oder nie begonnene Transaktion idempotent beenden. Niemals eine neuere Transaktion überschreiben. Fon sichert seine Dateien vor dem Wechsel in einem privaten Wiederherstellungsverzeichnis. Bei einer unterbrochenen Transaktion zuerst die Wiederherstellung nach Freigabe der Anlage abschließen. Eine abgelaufene Probe kann keine Zugriffe mehr vermitteln.

Fehlerantworten enthalten die gemeinsamen Felder, `state="blocked"` und `error` als festen Code. Bei nicht erreichbarem Dienst `service_unavailable`, bei abweichender Anlage `pbx_mismatch`, bei veraltetem Stand `revision_conflict`, bei widersprüchlichen Arbeitsplätzen `binding_conflict`, bei Schlüsselproblemen `key_conflict`, bei fehlenden Rechten `permission_denied`. Weitere Codes sind `busy`, `control_missing`, `not_ready`, `invalid_response`, `recovery_required` und `disabled`. Keine Diagnosedaten aus fremden Antworten an die Weboberfläche weiterreichen.

## Middleware und App

Die Middleware bedient `GET /api/v1/telephony/overview` direkt aus dem separaten Verzeichnis. `POST /api/v1/practice/capabilities` auch ohne Arbeitsplatz zulassen. Beispielsweise `{"call_control_version":2,"directory_available":true,"workplace_bound":false,"desk_available":false,"reason_code":"workplace_unassigned"}`. Die App zeigt in diesem Fall die Übersicht und sperrt Telefonaktionen. Die Routen `desk`, `dial`, `transfer`, `complete`, `cancel` und `request` unter `/api/v1/practice/` bleiben an eine serverseitig bestätigte Sitzung gebunden. Keine Client-ID aus Browserdaten übernehmen. Keine Ersatz-ID erfinden. Diensttokens, private Mobilziele, Providerdaten und Asterisk-Kanalnamen bleiben außerhalb der App.

## Abnahme vor dem Einsatz

Lokal prüfen `tests/test_pairing.py` und `tests/test_directory_v3.py` den Fon-Vertrag mit simuliertem Partner und lokalen HTTP-Aufrufen. Der Integrationstest mit echter Middleware und Asterisk steht separat an. Auf einer freigegebenen Anlage zunächst ohne eigenes Telefon prüfen, danach 201 zuordnen und 300 hinzufügen, der Gruppe zuordnen, anrufen, vermitteln und entfernen. Andere Einträge und deren Zustände müssen durchgehend erhalten bleiben. Die Gegenprobe mit ungültigem Zugang muss die Migration verhindern. Beim Wiederholen Schlüssel und Anlagenkennung vergleichen, die Statistik nach Neuverbindung prüfen und eine Störung der Middleware ohne AMI-Rückfall simulieren.
