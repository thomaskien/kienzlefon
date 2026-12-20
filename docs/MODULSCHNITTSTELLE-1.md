# Kienzlefon 3.2.4 und Universalinstaller 1.13

Der Bash-Einstieg gehört zum Modul `kienzlefon`. Er funktioniert im vollständigen Modulverzeichnis auch ohne Universalinstaller. Für Änderungen sind Linux, root, Bash, Python ab 3.11 und systemd erforderlich. Zum Installieren oder Aktualisieren eine eigene, vollständig entpackte Ausgabe verwenden. Die aktive Installation unter `/opt/kienzlefon` bleibt bis zum Wechsel in Betrieb.

## Bedienung

| Aufruf von `bash kienzlefon-installer.sh` | Zweck |
|---|---|
| ohne Parameter | Der Installer erkennt eine neue, ältere oder gleich aktuelle Anlage und bietet Einrichtung, Update oder das Fachmenü an. |
| `--status` | Liefert genau ein JSON-Objekt. Diagnosen gehen an stderr. |
| `--pruefen` | Prüft Dateien, Prüfsummen, Versionsangaben, Bestand und Voraussetzungen ohne Dialog oder Änderungen. |
| `--installieren --direktapp --praxis praxis-1` | Legt Vorgänge lokal im Posteingang der Praxis-App ab. |
| `--installieren --verschluesseler --praxis praxis-1` | Verschlüsselt Vorgänge mit dem öffentlichen Praxisschlüssel für die Abholung. |
| `--update` | Übernimmt eine ältere Installation ohne Rollenargumente und ohne erneute Auswahl der Einstellungen. |
| `--konfigurieren` | Öffnet das Fachmenü bei gleicher Version. Ein expliziter Einrichtungsauftrag mit Zustellung, optionalem `--mit-t2med` und Praxiskennung wird ebenfalls unterstützt. |

Für die T2med-Kopplung `--mit-t2med` vor `--praxis` ergänzen. Fachfragen bleiben interaktiv. Die alten Aufrufe `--kombi` und `--kombi --mit-t2med` stehen weiterhin zur Verfügung. Beim Wechsel von einer älteren Ausgabe zuerst das Softwareupdate abschließen. Für eine neue Anbindung anschließend die Konfiguration aufrufen.

Die Praxiskennung umfasst 1 bis 29 Kleinbuchstaben, Ziffern und Bindestriche und beginnt mit einem Buchstaben. `root`, `www-data` und `state` sind reserviert. Bei einer gemeinsamen Einrichtung muss der zur Zustellung passende App-Posteingang unter `/srv/telepraxis/<praxis>/inbox` vor dem Fon-Schritt vorhanden sein. Beim Einzelstart bleiben auch individuelle Ausgabepfade möglich.

## Abhängigkeiten und Zuständigkeiten

- Kienzlefax ab 3.3.19 stellt die gemeinsame Kanalkontrolle `kfx_external_capacity` bereit. Fon prüft zusätzlich die eingeschaltete Telefoniebasis, PJSIP-Dateien, die Einwahlkontexte und die Praxisqueue. Die Basis ist auch bei einer Installation ohne Faxnummer erforderlich. Fax und KIM werden in Kienzlefax verwaltet.
- Bei gemeinsamer Neueinrichtung mit `--mit-t2med` zuerst Fon und danach T2med ab 1.8 einplanen. Die Planprüfung weist ältere T2med-Installationspakete für diese Kopplung zurück. Der Installer prüft Netzwerkschnittstelle und Bindung. Der Einmalcode erscheint nur am Terminal. App-Telefone verwenden die [freie Telefonwahl](CONTROL-V2-3.2.md).
- Bei Updates entfallen frühere Telefonbindungen. Den bestehenden Dienstzugang nach Möglichkeit vorher auf Verzeichnisbetrieb umstellen. Die alte AMI-Verbindung kann der Administrator nach erfolgreicher Probe stilllegen.
- Der Universalinstaller übergibt den absoluten Pfad seines Plans als `KIENZLE_PLAN`. Bei der Vorprüfung dürfen frühere Planschritte noch ausstehen. Vor der Änderung prüft Fon den Bestand, die inzwischen registrierten Versionen und die lokalen Voraussetzungen erneut. Der Plan bleibt unverändert.

## Bestand und Wiederherstellung

Ohne Installation lautet die Antwort `{"modul":"kienzlefon","version":null,"funktionen":{}}`. Bei bestehenden Anlagen wertet Fon die installierte Python-Distribution, ersatzweise die installierten Quellen, und die aktuelle Konfiguration aus. Ein widersprüchlicher Stand stoppt den Vorgang. Auch ein pausierter Worker gehört zum installierten Bestand.

Die Statusdatei `/var/lib/kienzle/kienzlefon.json` enthält Modul, installierte Version, Praxiskennung, Abhängigkeiten, Kompatibilität und Funktionsschalter für Telefonanlage, Direktablage, Verschlüsselung, Webadministration und Middleware. Sie wird erst nach den Betriebsprüfungen atomar ersetzt. Geheimnisse, Rufnummern, Namen und Gesprächsdaten gehören nicht in diese Datei.

Beim Update entstehen unter `/opt/kienzlefon/wechsel-*` ein neuer Quellstand und eine eigene Python-Umgebung. Der Installer prüft die Abhängigkeiten und testet die Migration an einer Kopie. Relative Schlüsselpfade beziehen sich auf das Konfigurationsverzeichnis. Bestehende Werte bleiben erhalten. Nur fehlende Einträge und bei Bedarf das Telefonieverzeichnis werden ergänzt. Für Änderungen an Funktionen dient `--konfigurieren`. Vor einer Abschaltung nennt der Installer die Auswirkungen. Enter oder Nein bricht die Änderung ab.

Für den Wechsel prüft Fon die Asterisk-Kanäle einschließlich Fax, auch wenn ein Worker pausiert ist. Die Sicherung unter `wechsel-*/sicherung` enthält vertrauliche Konfiguration und ist nur für root zugänglich. Aktive Dienste werden nach dem Wechsel wieder gestartet. Die Prüfungen umfassen Konfiguration, Asterisk, Queue und Vermittlung sowie je nach Bestand Worker, Steuerungsdienst, Webdateien und AMI-Übergabe. Die aktive Python-Umgebung kann auf `wechsel-*` verweisen. Diese Verzeichnisse nicht pauschal löschen.

Bei einem Abbruch nach Beginn der Aktivierung bleibt das Protokoll `/var/lib/kienzle/.kienzlefon-wechsel/stand.json` erhalten. Die lesenden Aufrufe melden den offenen Wechsel. Nach Ende laufender Verbindungen den vollständigen Modulinstaller erneut eigenständig als root starten. Er stellt den alten Stand vor einer weiteren Änderung wieder her. Nach Code 5 den Status prüfen und den gewünschten Vorgang erneut starten. Bei Code 6 Protokoll und Sicherung für die manuelle Prüfung erhalten.

| Code | Ergebnis |
|---|---|
| 0 | Erfolgreich |
| 1 | Allgemeiner Fehler |
| 2 | Benutzerabbruch |
| 3 | Fehlende Voraussetzung oder unklarer Bestand |
| 4 | Belegt, konkurrierender Lauf oder ausstehende Wiederherstellung |
| 5 | Aktivierung fehlgeschlagen und vorheriger Stand wiederhergestellt |
| 6 | Wiederherstellung unvollständig, manuelle Prüfung erforderlich |

Die Rücknahme betrifft den Fon-Programmstand, die verwalteten Dateien und die erfassten Dienstzustände. Bereits installierte Systempakete, weitere Module und heruntergeladene Modellbestände bleiben auf dem Rechner.

## Prüfung vor dem Paketbau

`bash scripts/pack.sh --pruefen` kontrolliert den Bestand ohne Archivbau. Mit `--pruefen --dateiliste` gibt das Skript die ermittelten Pfade aus. `KZF_TEST_OHNE_ARCHIV=1 python3 -m pytest -q` verwendet diese Dateien für die isolierten Kombi-Tests. Die Tests simulieren die Telefonanlage und Systemdienste. Die Archivprüfung mit `--pakete-pruefen` setzt ein separat gebautes Archiv voraus. Am Linux-Testsystem anschließend beide Zustellungsarten, echte Telefonie und Fax, AMI, die Webanmeldung sowie eine unterbrochene Aktualisierung prüfen.
