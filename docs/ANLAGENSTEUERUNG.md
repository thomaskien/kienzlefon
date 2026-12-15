# Anlagensteuerung für Kienzlefon

Mit der neuen Rufgruppenschaltung kann jeder Nutzer der freigegebenen Praxis-App die Teilnahme einer Nebenstelle an Normal und ROT ändern, soweit die Anlage dies erlaubt. Die [persönliche Telefonwahl](CONTROL-V2-3.2.md), die GDT-Zuordnung und die Live-Zähler sind davon unabhängig.

Bei Installation, Update und Neukonfiguration fragt Kienzlefon nach der lokalen Rufgruppenverwaltung. Mit „Ja“ richtet der Installer den Steuerungsdienst auf Loopback, eine eigene lokale Identität und den AMI-Zugang ein. Für eine bestehende aktive Anbindung bleiben Listener, Identitäten und Freigaben erhalten. Der Installer prüft AMI, die Praxisqueue und die Erfassungsfunktionen vor der Umstellung.

Im Admin-Menü zeigt **Rufgruppen** die zuletzt durch Asterisk bestätigte Teilnahme. „Jetzt anmelden“ und „Jetzt abmelden“ ändern die laufende Teilnahme unabhängig von der Freigabe für externe Anwendungen. Bei einem veralteten Stand bittet die Oberfläche um erneutes Laden. „Teilnahme als Standard“ legt den Startzustand nach einem Asterisk-Neustart fest.

## Einstellungen auf der Anlage

- In `[control_api]` bestimmen `bind` und `port` die Adresse des Dienstes. Die lokale Einrichtung verwendet `127.0.0.1:8767` und erlaubt mit `allowed_networks = ["127.0.0.1/32"]` Zugriffe vom selben Rechner. Für eine getrennte Middleware müssen die erreichbare private Bind-Adresse und ihr erlaubtes Quellnetz zur Installation passen.
- Die stabile `pbx_id` muss der Middleware-Anbindung und, sofern separat
  konfiguriert, `[anrufstatistik].pbx_id` entsprechen.
- Für die App unter **T2med · Control v2** die Installation koppeln und **Rufgruppen für alle Nutzer der Praxis-App schalten** erlauben. Die Middleware verwendet denselben Dienstzugang für Status und Schaltung. Die Anlage prüft die Quell-IP und den Dienstschlüssel. Bei getrennten Rechnern wird TLS benötigt.
- Der lokale AMI-Zugang bleibt in Fon. Alte Control-v1-Schlüssel erlauben nur die bisherigen Leseabfragen für Anlagenstatus und Fähigkeiten. `kienzlefon-control-setup register` stellt ausschließlich Leseschlüssel aus.

## Rufgruppen

Bei der ersten Aktivierung speichert Kienzlefon die bisherigen Queue-Mitglieder
als Ausgangswerte. Danach hat jede Gruppe eigene Standards. Im Admin-Menü
**Rufgruppen** sind Standardteilnahme, Eignung und externe Rechte zum Hinzufügen
und Entfernen pro Nebenstelle getrennt einstellbar. In Normal kann zusätzlich
die vorhandene Rufstufe geändert werden.

„Änderungen aus App und Middleware erlauben“ schaltet externe Aufträge ein. Der globale Schalter bleibt bei Erstinstallation aus. Die Schaltrechte der Installation werden unter **T2med · Control v2** verwaltet. Die App zeigt für jede Gruppe die bestätigte Teilnahme und ob die nächste Änderung erlaubt ist. Fon prüft beim Schalten erneut, ob mindestens ein Mitglied in der Gruppe bleibt.

Unter jeder Nebenstelle lässt sich der Gerätename dauerhaft ändern. Die optionalen Einträge in `[nebenstellennamen]` der Anlagen-TOML verwenden die Nummer als Schlüssel. Der Anlagenstatus liefert den Namen in `extensions[].label`. Ohne Eintrag verwendet Kienzlefon den bisherigen Rollennamen.

Beim Speichern übernimmt Asterisk denselben Namen in die Anruferkennung der verwalteten Nebenstelle und bestätigt den geladenen Wert. Der Fon-Installer gleicht bei Installation und Update auch die vorhandenen Namen ab. Die Rufverteilung ordnet Mitglieder über ihre Schnittstelle zu. „Telefon 201“ kann deshalb weiterhin als Mitgliedsbezeichnung in der Warteschlange erscheinen.

Ein Update der Richtlinie allein ändert die vorübergehenden Mitgliedschaften
der übrigen Telefone nicht. Ändert die Administration die Standardteilnahme
eines Telefons, gilt der neue Wert für dieses Telefon unmittelbar nach dem
Anlagenabgleich. Eine Gruppe muss sowohl ein Standardmitglied als auch ein
effektives Mitglied behalten. Das rote Telefon erhält seinen separaten ersten
Rufversuch, wenn es dafür eingerichtet ist. Anschließend klingeln die aktiven
ROT-Mitglieder gemeinsam. Ohne rotes Telefon beginnt der Gruppenruf sofort.

Der Dienst bestätigt Änderungen über den nativen Queue-Bestand. Ein
Steuerungsdienst-Neustart verwendet dieselbe Asterisk-Epoch und erhält die
laufenden Rufgruppen. Beim Asterisk-Neustart gelten wieder die administrativen
Standards. Unterbrechungen mit unbestätigter Wirkung bleiben im Auftragsjournal
offen, bis die Anlage den Ausgang belegt. Die Auftrags-ID wird nicht erneut
ausgeführt. Ungültige oder veraltete Live-Stände liefern unbekannte Zähler.

## Anbindung von Middleware und Praxis-App

Die App sendet einen gewünschten Zustand. Das folgende Beispiel meldet die Nebenstelle 300 bei Normal an. Für ROT steht `specialist` und zum Abmelden wird `member` auf `false` gesetzt.

```json
{"extension":"300","route":"normal","member":true}
```

Der App-Proxy verwendet den authentifizierten Basiszugang zur Middleware. Beim Schalten und bei der Ergebnisabfrage sendet er die gebundene Anlagenkennung in `X-Kienzlefon-Pbx-Id`. Die Middleware ergänzt die technischen Auftragsdaten aus einer aktuellen Abfrage bei Fon.

| Vorgang | App-Proxy zur Middleware | Middleware zu Fon |
| --- | --- | --- |
| Status und Rechte | `GET /api/v2/extension-routing/access` | `GET /control/v2/routing/access` |
| Teilnahme setzen | `POST /api/v2/extension-routing` | `POST /control/v2/routing/requests` |
| Ergebnis lesen | `GET /api/v2/extension-routing/requests/{request_id}` | `GET /control/v2/routing/requests/{request_id}` |

### Status und Rechte

Die Antwort enthält `schema_version=2`, `scope="installation"`, `pbx_id`, `pbx_epoch`, `generated_at`, `granted`, `remote_enabled`, `migration_required=false` und `reason_code`. Nur Fon liefert zusätzlich die `installation_id` an die Middleware. `granted` bezeichnet das Dienstrecht `routing`. Fehlt es, bleiben die Nebenstellen leer und der Grund lautet `routing_forbidden`. `remote_enabled` ist der zentrale Schalter. Bei deaktivierter Fernsteuerung gilt `global_disabled`.

`routing_control` enthält den bestätigten Stand mit `available`, `groups`, `revision`, `pbx_epoch`, `as_of`, `age_ms` und `max_age_ms`. Jede Zeile in `extensions` enthält nur `id` und `routing`. Dort steht für `normal` und `specialist` jeweils die Teilnahme und unter `permissions` je Gruppe `can_enable`, `can_disable` sowie die zugehörigen Gründe. Bei fehlender Bestätigung ist die Teilnahme unbekannt und beide Richtungen sind gesperrt. Ein Stand ab zehn Sekunden oder mit abweichender Anlagenlaufzeit erlaubt keine Änderung.

### Auftrag und Ergebnis

Fon verlangt genau die drei App-Felder und zusätzlich `request_id` (UUIDv4), `expected_revision`, `pbx_epoch` sowie `expires_at` (30 Sekunden Gültigkeit). Eine bereits erreichte, zulässige Teilnahme wird mit `changed=false` bestätigt. Die Installation und alle wirksamen Rechte werden vor der Ausführung erneut geprüft. Bei zwischenzeitlichen Änderungen verhindern Revision und Anlagenlaufzeit die Ausführung eines überholten Auftrags.

Die Antwort enthält `schema_version=2`, `request` und `error`. HTTP 202 mit `accepted` ist eine Eingangsbestätigung. Erst `applied` bestätigt die Teilnahme. Bei Antwortverlust fragt die App mit der bekannten Auftrags-ID nach. Fehlt die ID, liest sie den Gruppenstand erneut. Es erfolgt kein automatischer zweiter POST. Die ID gilt innerhalb der gekoppelten Installation. Ein identischer Auftrag mit derselben ID liefert den gespeicherten Stand, abweichende Daten führen zu `request_id_conflict`. Auch der Ergebnisabruf setzt weiterhin die Freigabe für die angefragte Richtung voraus.

### Update von Fon 3.2.2, Middleware 1.8.1 und App 3.9.8

Zuerst Fon, danach die Middleware, zuletzt die App aktualisieren. Die bestehenden Kopplungen und Dienstrechte bleiben erhalten. Bei erteiltem `routing` dürfen alle Nutzer der freigegebenen App sofort im administrativ erlaubten Umfang schalten. Frühere leere oder eingeschränkte Kennungslisten entfallen ohne erneute Bestätigung. Ein fehlendes Dienstrecht bleibt gesperrt. Der zentrale Schalter, die Richtungsrechte und der Schutz des letzten Mitglieds gelten weiterhin.

Während des Übergangs liefert Fon für die Verbindungsprüfung von T2med 1.8.1 leere `clients` und `pending` sowie für `GET /control/v2/routing/workplaces` eine abgeschaltete Freigabe mit `remote_enabled=false`, `mode="selected"` und leerem `client_ids`. Diese Antworten geben keine Rechte. Ältere Schaltaufträge mit Arbeitsplatzkennung werden abgewiesen. Die Telefonie kann während des Updates weiterlaufen. Die App-Schaltung setzt den neuen Vertrag in allen drei Modulen voraus.

## Abnahme

Der gemeinsame [Abnahmeplan](telefonie-v1/ACCEPTANCE.md) umfasst unter anderem
Rufstufen, ROT mit und ohne rotes Telefon, laufende Gespräche, konkurrierende
Aufträge, Asterisk-Neustart und Rückkehr nach Verbindungsausfall. Die lokalen
Tests nutzen synthetische AMI-Daten und die echte HTTP-Schnittstelle des
Kienzlefon-Dienstes auf Loopback.

Der Anlagenabgleich nutzt die dokumentierten Asterisk-Aktionen für
[Queue-Mitgliedschaft](https://docs.asterisk.org/Asterisk_22_Documentation/API_Documentation/AMI_Actions/QueueAdd/),
[aktive Kanäle](https://docs.asterisk.org/Asterisk_22_Documentation/API_Documentation/AMI_Actions/CoreShowChannels/)
und [Brücken](https://docs.asterisk.org/Asterisk_22_Documentation/API_Documentation/AMI_Actions/BridgeInfo/).
