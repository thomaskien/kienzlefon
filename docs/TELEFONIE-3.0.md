# Kienzlefon 3.0 und Gesprächssteuerung v2

## Einrichtung auf der Basis

Der Installer übernimmt die Kienzlefax-Hauptleitung, die Telefonzugänge, bestehende Direktnummern und die bisherigen Gruppenrechte in das Telefonieverzeichnis der lokalen TOML-Datei. Weitere Eingänge lassen sich nacheinander hinzufügen. Bei Kienzlefax 3.5.3 benötigen alle Fon-Kombinationen die Praxisqueue. Die Rollen heißen `fon`, `fax-fon`, `kim-fon` und `fax-kim-fon`. Bei `kim-fon` bleibt die Faxfunktion aus.

Im Webadmin unter **Eingangsrufnummern** die Hauptleitung oder eine zusätzliche Registrierung bearbeiten. Als Ziel stehen normaler Eingang, Warteschlange, Warteschlange mit hoher Priorität, ROT und direkte Nebenstelle zur Wahl. Die Hauptleitung ist editierbar, bleibt aber als Basisanschluss erhalten. Ein leeres Passwortfeld behält das Kennwort. Den passwortlosen Telekom-Zugang gezielt auswählen. Eine reine Zieländerung lässt die Registrierung unverändert. Separate Fax- und Ausgangszugänge bleiben bestehen.

Unter **Nebenstellen** beispielsweise 300 mit Name „Hausbesuch“, Typ „Externes Telefon“, Mobilziel und freigegebener Praxis-Absenderrufnummer anlegen. Die 300 erscheint anschließend automatisch in der App und kann dort als eigenes Telefon gewählt werden. Das Mobilziel bleibt an der Basis. SIP-Passwörter lassen sich im Webadmin auf Anforderung einzeln anzeigen. Die direkte Wahl von jedem internen Telefon benötigt keine App. Ein belegtes Mobilziel erhält kein zweites Angebot. Neue Nebenstellen sind für Normal und ROT auswählbar. Standardteilnahme, aktuelle Teilnahme und Schaltrechte verwaltet das Menü für Rufgruppen. Beim Löschen entfallen die Mitgliedschaften. Bei einem direkten Eingang zur Nebenstelle, einem laufenden Gespräch oder dem letzten aktiven oder letzten Standardmitglied zuerst die Zuordnung ändern bzw. das Gespräch beenden.

## Zugang für T2med-asterisk

Für das eigene Telefon verwendet T2med 1.8 die logische Nebenstellennummer. [Control v2](CONTROL-V2-3.2.md) beschreibt die Einrichtung, Sitzungen, Statusabfragen, Ereignisse und Wahl- und Vermittlungsaufträge. Die Rufgruppen heißen `normal` und `specialist` (ROT). Für die Anrufer- und Patientensuche `peer_number` aus dem Gesprächsstand verwenden.

## Ablauf und Abnahmetest

Ereignisse tragen `event_seq`, `at`, `request_id`, `call_id`, `leg_id`, `role`, `extension`, `group`, `phase`, `reason` und `transfer_id`. Nicht anwendbare Felder sind null. Rollen sind `employee`, `peer` und `consult_target`. Für die Zuordnung der Mitarbeiterseite die Nebenstelle verwenden, auch wenn beide Teilnehmer über denselben Trunk telefonieren.

1. `calling_employee` → `dialing` → ggf. `ringing` → `answered`. Die Basis ruft die 300 für bis zu 30 Sekunden. Die Mailbox und andere automatische Annahmen müssen auf dem Handyanschluss ausgeschaltet sein. Jede vom Netz gemeldete Annahme startet sofort die zweite Wahl. Es gibt keine Ansage oder Tastenabfrage.
2. `calling_target` → `dialing` → ggf. `ringing` → `answered` → `connected`. Die Basis prüft das Ziel und die Leitungskapazität je externem Rufabschnitt. Auf beiden externen Abschnitten die übermittelte Praxisnummer mit dem realen Provider prüfen. Der Anbieter muss die gewählte Nummer zulassen.
3. Ohne Annahme des Handys bleibt die zweite Wahl aus. `leg_ended` beendet einen Rufversuch. `ended`, `failed` oder `unknown` beschreiben den Gesprächsabschluss. Mögliche Gründe sind `busy`, `rejected`, `no_answer`, `no_capacity`, `unavailable`, `answered_elsewhere`, `normal`, `state_lost` und `unknown`. Die Genauigkeit hängt vom Netzsignal ab.
4. Bei einem Gruppenanruf an 201 und 300 beide Varianten der Annahme prüfen. Nur die annehmende Nebenstelle soll das Gespräch steuern können. Der ursprüngliche Praxisanrufer bleibt für die Patientensuche maßgeblich.
5. Blind und mit Rücksprache jeweils von und zur 300 testen, einschließlich Abbruch, Rückruf und Wartemusik. Bei Rücksprache folgen auf `consult_requested` die Zielwahl `dialing_target` und bei bestätigter Brücke `consulting`. Nach `completing` oder `cancelling` den tatsächlichen Zustand `target_connected` bzw. `returned` abwarten.
6. Verbindungsabbruch und erneuten Abruf mit derselben Auftrags-ID ausprobieren. Gesprächszustände und Ereignisse werden lokal nach sieben Tagen bereinigt. Für die Deduplizierung bleiben Auftragskennung, Prüfsumme und Ergebnis ohne Zielrufnummer erhalten.

