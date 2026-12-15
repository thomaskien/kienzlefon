<!--
kienzlefon
Version: 3.2.3
Changelog:
- 2.4.0: Ansagenmodi, AI-Shortcut im Hauptmenue und zeitabhaengigen Abschluss dokumentiert.
- 1.8.3: Fortsetzung aller Feldaufnahmen trotz schweigend uebersprungener Felder dokumentiert.
- 1.8.2: Bereitschaftsdienst vor erster und nach letzter Tagesoeffnung dokumentiert.
- 1.8: Verhalten bei Abbruch vor der ersten Aufnahme dokumentiert.
- 1.7.1: Weiteres Klingeln des roten Telefons in der Sonderqueue dokumentiert.
- 1.7: Optionales Rottelefon und priorisierte Sonderqueue dokumentiert.
- 1.5: Signalton und normalisierte 16-kHz-Ansagenaufnahme dokumentiert.
- 1.4: PIN entfernt und unbegrenzte Fuenf-Sekunden-Wiederholung dokumentiert.
- 1.3: Telefonzeit-Wochenende und internes Ansagen-IVR dokumentiert.
- 1.2: Zusammengefasste Oeffnungs- und Telefonzeitansagen dokumentiert.
- 1.1: Menueeinleitung, Aufnahmeabschluss und Notfallfallback dokumentiert.
- 1.0: Freigegebenen IVR-Ablauf dokumentiert.
-->

# IVR-Ablauf

## Hauptmenue

Die Liste zeigt die Standardbelegung. Im Webadmin unter **Anrufsbaum** lassen sich die Tasten für Hauptmenü, Untermenüs und Folgeanliegen ändern. Eine leere Belegung deaktiviert die Funktion. Jede Taste darf innerhalb desselben Menüs nur einmal vorkommen. Die folgenden Tastenbeispiele setzen die Standardbelegung voraus.

- Taste 0: Kienzlefon AI lautlos versuchen, sofern aktuell moeglich
- Taste 1: persönlicher Praxiskontakt, nur während der Telefonzeiten
- Taste 2: Rezeptbestellung
- Taste 3: Ueberweisung
- Taste 4: Termin
- Taste 5: Untermenue fuer Rueckrufbitte oder sonstiges Anliegen
- Taste 6: regulaere Praxisoeffnungszeiten der gesamten Woche
- Taste 8: Apotheke mit erhoehter Prioritaet in der Praxisqueue
- Taste 9: Fachstelle zum roten Telefon oder direkt zur priorisierten Sonderqueue

Nach Taste 5 waehlt Taste 1 die Rueckrufbitte und Taste 2 das sonstige
Anliegen. Das Hauptmenue wird zweimal angeboten. Taste 6 kehrt zum Hauptmenue
zurueck und verbraucht keinen dieser beiden Durchlaeufe.

Ist fuer Taste 0 keine AI-Kapazitaet freigemeldet, wird ohne zusaetzliche
Ansage zum klassischen Hauptmenue zurueckgekehrt. Nach einer vorherigen
AI-Uebergabe wird kein erneuter AI-Kreisverkehr gestartet.

Vor jedem Menue-Durchlauf fordert eine eigene Ansage zur Tastenauswahl auf.
Zwischen den einzelnen IVR-Ansagen liegt standardmaessig eine Pause von 700
Millisekunden. Auch waehrend dieser Pause werden Tastendruecke angenommen.

### Persönlicher Praxiskontakt

Im Webadmin unter **Anrufsbaum** führen die Praxistaste und zwei Durchläufe ohne gültige Auswahl während der Telefonzeiten zum gewählten Ziel. 8802 und direkte Eingänge zur normalen Warteschlange folgen der gleichen Einstellung. Hohe Priorität, 8803, Apotheke und ROT bleiben ausgenommen. Taste 5 und danach Taste 1 bleibt die ausführliche Rückrufbitte.

- **Warteschlange** bleibt die Voreinstellung. Anzahl und Wartezeit sind getrennt zuschaltbar und anfangs ausgeschaltet. Bei drei Wartenden erhält der vierte Anrufer die Kurzaufnahme. Wer schon wartet, behält seinen Platz. Die Grenze muss unter dem technischen Maximum der Kienzlefax-Queue liegen. Vorgelagerte Leitungsgrenzen bleiben wirksam.
- **Wartezeit** ist auf 120 Sekunden voreingestellt. Der Wechsel erfolgt bei Asterisk-Queue-Timeout. Eine bereits hergestellte Verbindung bleibt bestehen. Laufende Queue-Ansagen und Rufzyklen können den Zeitpunkt beeinflussen.
- **Ausschließlich kurze Rückrufaufnahme** führt direkt zur Aufnahme. Die normale Ansage lautet „Bitte sagen Sie uns kurz, worum es geht. Wir rufen Sie zurück. Anschließend können Sie einfach auflegen.“ Direkte Aufnahme, volle Warteschlange und Zeitablauf haben jeweils eine eigene editierbare Ansage.
- Bei unterdrückter Nummer fragt Fon zuerst nach einer Rückrufnummer. Danach wird nur das Anliegen aufgenommen. Der Typ bleibt `rueckruf_tel_grund`. Im Feld `grund` steht vor dem Text der Auslöser. **Auch ohne Nachricht wird ein Rückruf erzeugt** ist standardmäßig ausgeschaltet und setzt eine Rückrufnummer voraus. Es gibt keinen automatischen Anruf. Bei Aufnahmeausfall versucht die Anlage die reguläre Warteschlange einmal ohne weitere Rückrufumleitung.

Außerhalb der Telefonzeiten beginnt nach zwei Durchläufen ohne gültige Auswahl die bisherige freie Aufnahme mit der Ansage „Ich werde jetzt eine Nachricht für die Praxis aufnehmen.“ Es folgt die Bitte um Vorname, Nachname, Geburtstag, Anliegen und gegebenenfalls Rückrufnummer. Ein weiteres Anliegen ist in diesem Ablauf weiterhin möglich.

## Aufnahmen

Kienzlefon speichert die Anruferaufnahmen einschließlich der kurzen Rückrufe
direkt als WAV mit 16 kHz, 16 Bit und einem Kanal. Bei einer durchgängigen
G.722-Verbindung bleibt die höhere Sprachqualität erhalten. Bei einem
schmalbandigen Anruf bleibt die Qualität durch die Verbindung begrenzt.

Vorname, Nachname und Geburtsdatum werden getrennt aufgenommen. Das
Geburtsdatum wird als Tag, Monat und Jahr abgefragt und ohne Interpretation als
Whisper-Text uebernommen. Eine Telefonnummer wird nur aufgenommen, wenn keine
Caller-ID uebermittelt wurde.

Rezeptmedikamente werden einzeln aufgenommen. Taste 1 fuegt ein weiteres
Medikament hinzu, Taste 2 beendet die Liste. Fehlende Auswahl oder Auflegen
sind ebenfalls normale Abschluesse. Die Transkripte werden mit Zeilenumbruechen
in `medikamente` verbunden.

Bei Ueberweisungen werden `fachrichtung` und `grund` getrennt aufgenommen.
Termin, Rueckruf und sonstiges Anliegen verwenden jeweils ihr festgelegtes
Inhaltsfeld.

Schweigen bei einem einzelnen Personenfeld gilt als fehlende Angabe. Die
folgenden Personenfelder und das eigentliche Vorgangsfeld werden trotzdem
aufgenommen. Der Worker verarbeitet alle vorhandenen Aufnahmen; leere
Einzeltranskripte erzeugen keinen technischen Fehler und blockieren keine
spaeteren Inhalte. Im fertigen JSON bleiben nicht genannte Felder leer.

Die Aufnahme startet ohne Signalton unmittelbar nach der jeweiligen Feldansage.
Sie endet bei der konfigurierten Stille, nach der Höchstdauer oder durch eine
beliebige DTMF-Taste. Diese Taste wird verbraucht. Beim Auflegen schließt
Kienzlefon die WAV-Datei mit den bis dahin empfangenen Sprachdaten ab.

Wird aufgelegt, bevor eine verwertbare Aufnahme entstanden ist, wird kein
leerer Vorgang ausgegeben. Bereits vorhandene Aufnahmen bleiben erhalten.
Technische Fehler werden auch ohne Aufnahme weiterhin gemeldet.

Nach einem Rezept folgt die konfigurierte Rezeptinformation. Wenn die Folgeauswahl aktiviert ist, bietet das IVR bei Standardbelegung mit Taste 1 ein weiteres Anliegen und mit Taste 2 den Abschluss an. Für weitere Anliegen derselben Person gelten die bereits aufgenommenen Personendaten. Nach Abschluss folgt die Abschiedsansage.

Ist ein eigenes rotes Telefon aktiviert, klingelt es zuerst allein, standardmäßig 20 Sekunden. Bei Nichtannahme, Besetzt oder Nichterreichbarkeit gelangt der Anruf standardmäßig mit `QUEUE_PRIO=100` in die Sonderqueue. Dort klingeln die aktuell in ROT angemeldeten und erreichbaren Nebenstellen. Das rote Telefon kann erneut mitklingeln, wenn es der Gruppe angehört. Ohne eigenes rotes Telefon beginnt der Gruppenruf sofort. [Rufgruppen verwalten](ANLAGENSTEUERUNG.md#rufgruppen)

## Zeitlogik

Praxisoeffnungszeiten steuern die Begruessung mit `geoeffnet` oder
`geschlossen`. Telefonzeiten steuern den regulären Zugang zur Praxisqueue sowie den Abschluss ohne Tasteneingabe. Vor der ersten
und nach der letzten Praxisoeffnungszeit des Tages sowie an vollstaendig
geschlossenen Tagen wird auf 116117 hingewiesen. Zwischen zwei Oeffnungsbloecken
bleibt der Hinweis aus. Die Nummern werden als `eins eins zwei` beziehungsweise
`eins eins sechs, eins eins sieben` gesprochen.

Eine wirksame Sonderansage steht je nach Einstellung vor, nach oder anstelle der Begrüßung. Optional sperrt sie den regulären Telefonzugang und die Ansage der Telefonzeiten. Taste 6 nennt
weiterhin die regulaeren Wochenoeffnungszeiten.

Identische Vormittagsoeffnungszeiten von Montag bis Freitag werden als „jeden
Werktag vormittags“ zusammengefasst. Nur vorhandene Nachmittagszeiten werden
tageweise angesagt. Sind Samstag und Sonntag leer, lautet der gemeinsame
Hinweis „An Wochenenden ist die Praxis geschlossen.“ Identische Telefonzeiten
von Montag bis Freitag werden als „werktäglich“ zusammengefasst.
Sind auch dort Samstag und Sonntag leer, lautet die gemeinsame Ansage:
„Am Wochenende sind wir telefonisch nicht erreichbar.“

Unter `[ansagen_modus]` koennen Ansagen explizit aktiviert oder deaktiviert
werden. Fuer Begruessungen und den Notfallhinweis stehen `immer`, `offen`, `zu`
und `deaktiviert` zur Verfuegung. `offen` und `zu` beziehen sich auf die
Praxisoeffnung; eine wirksame Sonderansage mit Telefonzeitensperre behaelt die
bisherige Auswahl der Geschlossen-Begruessung. Das Deaktivieren veraendert nur
die Wiedergabe und nicht den danach vorgesehenen Anrufweg.

## Internes Ansagen-IVR

Nebenstelle `777` ist ausschliesslich intern erreichbar und besitzt keine
PIN-Abfrage. Nach Auswahl einer stabilen Ansagenummer kann die aktive Fassung
angehoert, eine neue Fassung nach dem Signalton aufgenommen, als Kandidat
kontrolliert und aktiviert werden. Die Rueckschaltung auf die generierte
TTS-Fassung ist jederzeit moeglich. Die Feiertags- und Sonderansage kann
aktiviert, deaktiviert und wahlweise mit einer Sperrung der Telefonzeiten
verbunden werden.

Hauptmenue, Ansagenummernauswahl, Aktionsmenue und Sonderansagenmenue warten
jeweils fuenf Sekunden auf eine Eingabe. Ohne Eingabe wird die vollstaendige
Anweisung unbegrenzt wiederholt. Eine Zeitueberschreitung trennt das Gespraech
nicht. Taste `0`, Auflegen oder ein technischer Verbindungsabbruch beenden den
jeweiligen Ablauf.

Bei einer neuen Ansagenaufnahme ertönt unmittelbar vor Aufnahmebeginn ein
Signalton. Die Aufnahme wird als `wav16` mit 16 kHz erfasst und vor dem ersten
Anhören auf die konfigurierte Sprachlautheit normalisiert. Die Vorschau
entspricht damit bereits der aufbereiteten Fassung. Diese Regel gilt nur für
die interne Ansagenverwaltung; Patientenaufnahmen starten weiterhin ohne
Signalton.
