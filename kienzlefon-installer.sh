#!/usr/bin/env bash
# ==============================================================================
# kienzlefon-installer.sh
#
# Version: 3.2.5
# Changelog:
# - 2.6.12: Nebenstellennamen in Asterisk uebernehmen und nach dem PJSIP-Reload pruefen.
# - 2.4.4: G.722 und lokale Codec-Praeferenz fuer KI-Endpunkte dauerhaft erzeugen.
# - 2.4.3: Separate Kokoro-Python-Laufzeit bei fehlendem Python 3.11/3.12 installieren.
# - 2.4.2: Zahlen und Uhrzeiten vor der Spracherzeugung deutsch ausschreiben.
# - 2.4.1: Paketinstallationen warten bis zu 300 Sekunden auf die dpkg-Sperre.
# - 2.4.1: Kokoro-Thorsten als lokale Standard-TTS integriert.
# - 2.4.0: Webinterface in die Hauptversion integriert und Bestandsupdate vereinheitlicht.
# - 2.3.2: Sofortige AI-Medienbridge fuer das Backend-Greeting freigegeben.
# - 2.3.1: Eingangs- und Menuephase ohne DTMF-Eingabe korrigiert.
# - 2.3: Sicheren AI-Handoff, Call-Policy, Assistentenansage und DTMF-Rueckkehr integriert.
# - 2.2: Push-basierten AI-Admission-Listener und freigemeldete KI-Nebenstellen integriert.
# - 2.1.2: Passwortloser Webzugriff bleibt nach einem Systemneustart erhalten.
# - 2.1.1: Installation oder Aktualisierung des Webinterfaces wird immer angeboten.
# - 2.1: Gezielte neue Qwen-Varianten und WireGuard-KI-Client veroeffentlicht.
# - 2.0: Qwen3-TTS-Bootstrap, Modell- und Sprecherwahl sowie differenzielle Ansagenupdates.
# - 1.9.3: Worker ohne Telepraxis-Ausgabe fuer vollstaendig inhaltslose fehlerfreie Anrufe installiert.
# - 1.9.2: Nicht-Demo-Updates ueberspringen die Demo-Anonymisierungsabfrage fehlerfrei.
# - 1.9.1: Falschnegative Asterisk-wav16-Pruefung korrigiert und erfolgreichen Worker-Neustart wiederhergestellt.
# - 1.9: Optionale Rufnummernanonymisierung fuer neue und bestehende Demo-Konfigurationen ergaenzt.
# - 1.8.3: Verlustfreie Teiltranskription bei leeren Einzelfeldern installiert.
# - 1.8.2: Bereitschaftsdienst- und Ansagetextkorrekturen installiert.
# - 1.8.1: Gruppenschreibbare Telepraxis-Ausgabe und passende Worker-Gruppe ergaenzt.
# - 1.8: Gewarnten Demomodus ohne Public Key und unverschluesselte JSON-Ausgabe ergaenzt.
# - 1.7.1: Aktiviertes rotes Telefon in die priorisierte Sonderqueue aufgenommen.
# - 1.7: Optionales rotes Telefon, Sonderqueue und Caller-ID-Anzeige ergaenzt.
# - 1.6.2: Patchrelease mit korrigierter AGI-Hangup-Behandlung installiert.
# - 1.6.1: Falschnegative FFmpeg-loudnorm-Pruefung unter pipefail korrigiert.
# - 1.6: Getrennte Whisper-Modellwahl mit RAM-Hinweis und Mehrfachdownload ergaenzt.
# - 1.5: 16-kHz-Ansagen und Lautheitsnormalisierung in die Installation aufgenommen.
# - 1.4: PIN entfernt und Ansagen-IVR-Menues auf klare Wiederholung umgestellt.
# - 1.3: Konfigurationsmigration, Ansagen-IVR, Zusatztelefone und Wahlregeln ergaenzt.
# - 1.2: Zeitabfragen, Zeitkopien und TOML-Persistenzpruefung korrigiert.
# - 1.1: Versionsfreigabe und neue TTS-, IVR- und Notfallparameter ergaenzt.
# - 1.0: Erstinstallation mit Kienzlefax-Basis, Asterisk, Whisper und Piper.
# ==============================================================================

set -Eeuo pipefail

VERSION="3.2.5"
PROJECT_URL="https://github.com/thomaskien/kienzlefon"
ARCHIVE_URL="${PROJECT_URL}/archive/refs/heads/main.tar.gz"
KFX_INSTALLER_URL="https://raw.githubusercontent.com/thomaskien/kienzlefax-fuer-linux/main/kienzlefax-installer.sh"
QWEN_INSTALLER_URL="https://raw.githubusercontent.com/thomaskien/kienzlefon-ai/refs/heads/main/install-kienzlefon-qwen3-tts-v1.5.sh"
QWEN_INSTALLER_SHA256="2dd36de682e797f52486352a6ae395559dbeacdb6a47abfa9e82990c8c72dcc3"
QWEN_GENERATOR="/usr/local/bin/kienzlefon-qwen3-tts-generate"
GOOGLE_GENERATOR="/usr/local/bin/kienzlefon-google-tts-generate"
GOOGLE_CONFIG="/etc/kienzlefon/google-tts.conf"
KFX_ENV="/etc/kienzlefax-installer.env"
ASTERISK_DIR="/etc/asterisk"
CONFIG_DIR="/etc/kienzlefon"
CONFIG_FILE="${CONFIG_DIR}/kienzlefon.toml"
PUBLIC_KEY_FILE="${CONFIG_DIR}/telepraxis-public.pem"
INSTALL_ROOT="/opt/kienzlefon"
SOURCE_TARGET="${INSTALL_ROOT}/src"
VENV="${INSTALL_ROOT}/venv"
SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
KOMBI="n"
MIT_T2MED="n"
FULL_PBX_ID=""
REPORTING_ERROR="n"
EXISTING_INSTALL="n"
KZF_INSTALL_QWEN="n"
KZF_GOOGLE_API_KEY=""
GOOGLE_DEFAULT_VOICE="de-DE-Chirp3-HD-Enceladus"
KZF_GOOGLE_VOICE="$GOOGLE_DEFAULT_VOICE"
KZF_GOOGLE_LANG="de-DE"
KZF_GOOGLE_RATE="0.93"
KZF_FORCE_PROMPTS="n"

log(){ printf '[%s] %s\n' "$(date -Is)" "$*"; }
die(){ printf 'ERROR: %s\n' "$*" >&2; exit 1; }
sep(){ printf '\n======================================================================\n== %s\n======================================================================\n' "$*"; }

report_installer_error(){
  local code="$1" message="$2"
  [[ "$REPORTING_ERROR" == "n" ]] || return 0
  REPORTING_ERROR="y"
  if [[ -x "${VENV}/bin/kienzlefon-fehler" && -r "$CONFIG_FILE" ]]; then
    "${VENV}/bin/kienzlefon-fehler" --config "$CONFIG_FILE" \
      --code "$code" --phase installation --message "$message" >/dev/null 2>&1 || true
  fi
  REPORTING_ERROR="n"
}

on_error(){
  local status=$? line="${BASH_LINENO[0]:-?}" command="${BASH_COMMAND:-unbekannt}"
  report_installer_error "INSTALLER_FAILED" "Zeile ${line}, Status ${status}: ${command}"
  printf 'ERROR: Installation abgebrochen in Zeile %s: %s\n' "$line" "$command" >&2
  exit "$status"
}
trap on_error ERR

require_root(){ [[ ${EUID:-0} -eq 0 ]] || die "Bitte als root ausfuehren."; }

ask_yes_no(){
  local __var="$1" prompt="$2" default="$3" value=""
  while true; do
    read -r -p "${prompt} [${default}]: " value
    value="${value:-$default}"
    case "$value" in
      y|Y|yes|YES|j|J|ja|JA) printf -v "$__var" 'y'; return 0 ;;
      n|N|no|NO|nein|NEIN) printf -v "$__var" 'n'; return 0 ;;
      *) printf 'Bitte j/n eingeben.\n' ;;
    esac
  done
}

ask_value(){
  local __var="$1" prompt="$2" default="${3-}" __answer=""
  read -r -p "${prompt}${default:+ [${default}]}: " __answer
  printf -v "$__var" '%s' "${__answer:-$default}"
}

qwen_voice_from_choice(){
  case "$1" in
    1) printf 'ryan' ;;
    2) printf 'vivian' ;;
    3) printf 'serena' ;;
    4) printf 'aiden' ;;
    5) printf 'eric' ;;
    6) printf 'dylan' ;;
    7) printf 'uncle_fu' ;;
    8) printf 'ono_anna' ;;
    9) printf 'sohee' ;;
    *) return 1 ;;
  esac
}

qwen_choice_from_voice(){
  case "$1" in
    ryan) printf '1' ;;
    vivian) printf '2' ;;
    serena) printf '3' ;;
    aiden) printf '4' ;;
    eric) printf '5' ;;
    dylan) printf '6' ;;
    uncle_fu) printf '7' ;;
    ono_anna) printf '8' ;;
    sohee) printf '9' ;;
    *) printf '1' ;;
  esac
}

qwen_generator_knows_worker(){
  [[ -x "$QWEN_GENERATOR" ]] || return 1
  grep -Fq 'kienzlefon-worker.service' "$QWEN_GENERATOR" 2>/dev/null
}

google_conf_value(){
  # usage: google_conf_value KEY  (liest einen Wert aus der Google-TTS-Konfiguration)
  [[ -r "$GOOGLE_CONFIG" ]] || return 0
  sed -nE "s/^[[:space:]]*${1}[[:space:]]*=[[:space:]]*//p" "$GOOGLE_CONFIG" |
    tail -n 1 | sed -E "s/[[:space:]]+$//; s/^[\"']//; s/[\"']$//"
}

choose_google_voice(){
  local voices=(
    Achernar Achird Algenib Algieba Alnilam Aoede Autonoe Callirrhoe Charon Despina
    Enceladus Erinome Fenrir Gacrux Iapetus Kore Laomedeia Leda Orus Puck
    Pulcherrima Rasalgethi Sadachbia Sadaltager Schedar Sulafat Umbriel Vindemiatrix Zephyr Zubenelgenubi
  )
  local i voice label choice default="$KZF_GOOGLE_VOICE"
  printf '\nGoogle-Stimmen für Deutsch (Deutschland)\n'
  for i in "${!voices[@]}"; do
    voice="de-DE-Chirp3-HD-${voices[i]}"
    label=""
    [[ "$voice" != "$GOOGLE_DEFAULT_VOICE" ]] || label=" (Standard)"
    [[ "$voice" != "$KZF_GOOGLE_VOICE" ]] || default="$((i + 1))"
    printf '%2d  %s%s\n' "$((i + 1))" "$voice" "$label"
  done
  while true; do
    ask_value choice "Google-Stimme (Nummer oder vollständige Bezeichnung)" "$default"
    if [[ "$choice" =~ ^[0-9]+$ ]]; then
      if [[ "$choice" =~ ^[0-9]{1,2}$ ]] && (( 10#$choice >= 1 && 10#$choice <= ${#voices[@]} )); then
        KZF_GOOGLE_VOICE="de-DE-Chirp3-HD-${voices[10#$choice - 1]}"
        return
      fi
    elif [[ "$choice" =~ ^[A-Za-z0-9_-]+$ ]]; then
      KZF_GOOGLE_VOICE="$choice"
      return
    fi
    printf 'Bitte eine Nummer von 1 bis %d oder die vollständige Stimmbezeichnung eingeben.\n' "${#voices[@]}"
  done
}

collect_google_tts_configuration(){
  local keep="n" key="" admin_rate=""
  if [[ -r "$CONFIG_FILE" ]]; then
    GOOGLE_CONFIG="$("${VENV}/bin/python" -c 'import sys,tomllib; print(tomllib.load(open(sys.argv[1],"rb")).get("tts",{}).get("google_konfig",sys.argv[2]))' "$CONFIG_FILE" "$GOOGLE_CONFIG")"
    admin_rate="$("${VENV}/bin/python" -c 'import sys,tomllib; print(tomllib.load(open(sys.argv[1],"rb")).get("tts",{}).get("google_sprechtempo",""))' "$CONFIG_FILE")"
    [[ "$GOOGLE_CONFIG" == /* ]] || die "Der Pfad zur Google-TTS-Konfiguration muss absolut sein."
  fi
  KZF_GOOGLE_API_KEY="$(google_conf_value API_KEY)"
  KZF_GOOGLE_VOICE="$(google_conf_value VOICE)"
  KZF_GOOGLE_VOICE="${KZF_GOOGLE_VOICE:-$GOOGLE_DEFAULT_VOICE}"
  KZF_GOOGLE_LANG="$(google_conf_value LANG)"; KZF_GOOGLE_LANG="${KZF_GOOGLE_LANG:-de-DE}"
  KZF_GOOGLE_RATE="$(google_conf_value RATE)"; KZF_GOOGLE_RATE="${admin_rate:-${KZF_GOOGLE_RATE:-0.93}}"
  KZF_GOOGLE_ENDPOINT="$(google_conf_value ENDPOINT)"
  printf '\nGoogle Cloud Text-to-Speech (Chirp 3 HD):\n'
  printf '  Die Ansagetexte werden einmalig an Google uebertragen; es entstehen nur beim Erzeugen Kosten.\n'
  printf '  Benoetigt wird ein API-Schluessel mit Zugriff auf die Cloud Text-to-Speech API.\n'
  if [[ -n "$KZF_GOOGLE_API_KEY" ]]; then
    printf '  Google-API-Schlüssel (schon gesetzt)\n'
    ask_yes_no keep "Gespeicherten Schlüssel beibehalten?" "j"
  fi
  if [[ "$keep" != "y" ]]; then
    while true; do
      read -r -s -p "Google-API-Schluessel (Eingabe bleibt unsichtbar): " key
      printf '\n'
      [[ "$key" =~ ^[A-Za-z0-9_-]{20,}$ ]] && break
      printf 'Der Schluessel darf nur Buchstaben, Ziffern, - und _ enthalten (mindestens 20 Zeichen).\n'
    done
    KZF_GOOGLE_API_KEY="$key"
    write_google_tts_configuration
  fi
  choose_google_voice
  while true; do
    ask_value KZF_GOOGLE_RATE "Sprechtempo (0.25 bis 2.0; kleiner = langsamer)" "$KZF_GOOGLE_RATE"
    "${VENV}/bin/python" -c 'import sys; v=float(sys.argv[1]); sys.exit(0 if 0.25 <= v <= 2.0 else 1)' \
      "$KZF_GOOGLE_RATE" 2>/dev/null && break
    printf 'Bitte eine Zahl zwischen 0.25 und 2.0 eingeben.\n'
  done
}

collect_tts_configuration(){
  local current_engine="kokoro" current_piper="de_DE-thorsten-high" current_qwen="ryan"
  local current_length="1.3" current_silence="0.8" install_prompt=""
  local qwen_planned="n" engine_choice="" voice_choice="" default_engine="1"

  if [[ -r "$CONFIG_FILE" ]]; then
    current_engine="$(${VENV}/bin/python -c 'import sys,tomllib; print(tomllib.load(open(sys.argv[1],"rb"))["tts"].get("engine","kokoro"))' "$CONFIG_FILE")"
    current_piper="$(${VENV}/bin/python -c 'import sys,tomllib; print(tomllib.load(open(sys.argv[1],"rb"))["tts"].get("stimme","de_DE-thorsten-high"))' "$CONFIG_FILE")"
    current_qwen="$(${VENV}/bin/python -c 'import sys,tomllib; print(tomllib.load(open(sys.argv[1],"rb"))["tts"].get("qwen_stimme","ryan"))' "$CONFIG_FILE")"
    current_length="$(${VENV}/bin/python -c 'import sys,tomllib; print(tomllib.load(open(sys.argv[1],"rb"))["tts"].get("length_scale",1.3))' "$CONFIG_FILE")"
    current_silence="$(${VENV}/bin/python -c 'import sys,tomllib; print(tomllib.load(open(sys.argv[1],"rb"))["tts"].get("sentence_silence",0.8))' "$CONFIG_FILE")"
  fi

  if [[ -x "$QWEN_GENERATOR" ]]; then
    qwen_planned="y"
    ask_yes_no install_prompt "Qwen3-TTS v1.5 erneut installieren oder aktualisieren?" "n"
  else
    ask_yes_no install_prompt "Lokales Qwen3-TTS v1.5 jetzt installieren?" "n"
  fi
  if [[ "$install_prompt" == "y" ]]; then
    KZF_INSTALL_QWEN="y"
    qwen_planned="y"
  fi

  [[ "$current_engine" == "qwen" ]] && default_engine="3"
  [[ "$current_engine" == "google" ]] && default_engine="4"
  if [[ "$current_engine" == "piper" ]]; then
    printf "Bisherige Engine: Piper. Standard ab 2.4.1 ist Kokoro-Thorsten; Piper bleibt ueber Auswahl 2 erhalten.\n"
  fi
  printf '\nErzeugungsmodell fuer automatische Ansagen:\n'
  printf '  1) Kokoro-Thorsten (Standard, Deutsch, CPU)\n'
  printf '  2) Piper (CPU)\n'
  if [[ "$qwen_planned" == "y" ]]; then
    printf '  3) Qwen3-TTS 0.6B CustomVoice (hochwertig, Einmalgenerierung)\n'
  else
    printf '  3) Qwen3-TTS 0.6B CustomVoice (nicht installiert)\n'
    [[ "$default_engine" != "3" ]] || default_engine="1"
  fi
  printf '  4) Google Cloud TTS Chirp 3 HD (sehr natuerlich, API-Schluessel noetig)\n'
  while true; do
    ask_value engine_choice "Auswahl des Erzeugungsmodells (1 bis 4)" "$default_engine"
    case "$engine_choice" in
      1) KZF_TTS_ENGINE="kokoro"; break ;;
      2) KZF_TTS_ENGINE="piper"; break ;;
      3)
        [[ "$qwen_planned" == "y" ]] \
          || { printf 'Qwen3-TTS muss zuerst installiert werden.\n'; continue; }
        KZF_TTS_ENGINE="qwen"; break ;;
      4) KZF_TTS_ENGINE="google"; collect_google_tts_configuration; break ;;
      *) printf 'Bitte 1, 2, 3 oder 4 eingeben.\n' ;;
    esac
  done

  KZF_TTS_VOICE="$current_piper"
  KZF_QWEN_VOICE="$current_qwen"
  KZF_TTS_LENGTH_SCALE="$current_length"
  KZF_TTS_SENTENCE_SILENCE="$current_silence"
  if [[ "$KZF_TTS_ENGINE" == "qwen" ]]; then
    printf '\nQwen3-TTS-Sprecher (global fuer alle automatischen Ansagen):\n'
    printf '  1) ryan       2) vivian     3) serena\n'
    printf '  4) aiden      5) eric       6) dylan\n'
    printf '  7) uncle_fu   8) ono_anna   9) sohee\n'
    while true; do
      ask_value voice_choice "Sprecher (1 bis 9)" "$(qwen_choice_from_voice "$current_qwen")"
      KZF_QWEN_VOICE="$(qwen_voice_from_choice "$voice_choice")" && break
      printf 'Bitte eine Zahl von 1 bis 9 eingeben.\n'
    done
  elif [[ "$KZF_TTS_ENGINE" == "piper" ]]; then
    ask_value KZF_TTS_VOICE "Piper-Stimme" "$current_piper"
    ask_value KZF_TTS_LENGTH_SCALE "Piper length_scale (groesser=langsamer)" "$current_length"
    [[ "$KZF_TTS_LENGTH_SCALE" =~ ^([0-9]+([.][0-9]*)?|[.][0-9]+)$ ]] \
      || die "Piper length_scale muss eine positive Dezimalzahl sein."
    [[ ! "$KZF_TTS_LENGTH_SCALE" =~ ^0*([.]0*)?$ ]] \
      || die "Piper length_scale muss groesser als 0 sein."
    ask_value KZF_TTS_SENTENCE_SILENCE "Piper sentence_silence in Sekunden" "$current_silence"
    [[ "$KZF_TTS_SENTENCE_SILENCE" =~ ^([0-9]+([.][0-9]*)?|[.][0-9]+)$ ]] \
      || die "Piper sentence_silence muss eine nichtnegative Dezimalzahl sein."
  fi

  if [[ "$KZF_TTS_ENGINE" == "qwen" && "$KZF_INSTALL_QWEN" != "y" ]] \
      && ! qwen_generator_knows_worker; then
    printf 'Der vorhandene Qwen-Generator kennt den Kienzlefon-Worker noch nicht.\n'
    printf 'Qwen3-TTS v1.5 wird nach Einrichtung der Diensteinheit erneut installiert.\n'
    KZF_INSTALL_QWEN="y"
  fi
  export KZF_TTS_ENGINE KZF_TTS_VOICE KZF_QWEN_VOICE
  export KZF_TTS_LENGTH_SCALE KZF_TTS_SENTENCE_SILENCE KZF_INSTALL_QWEN
}

whisper_model_from_choice(){
  case "$1" in
    1) printf 'large-v3-turbo' ;;
    2) printf 'large-v3' ;;
    *) return 1 ;;
  esac
}

whisper_choice_from_model(){
  case "$1" in
    large-v3-turbo) printf '1' ;;
    large-v3) printf '2' ;;
    *) return 1 ;;
  esac
}

collect_whisper_models(){
  local default_standard="1" default_names="2" default_medications="1"
  local choice_standard="" choice_names="" choice_medications="" confirmation=""
  local ram_mib="" ram_gib="unbekannt" unique_count=1

  if [[ -r "$CONFIG_FILE" ]]; then
    default_standard="$("${VENV}/bin/python" -c \
      'import sys,tomllib; v=tomllib.load(open(sys.argv[1],"rb"))["whisper"]["modell_standard"]; print(1 if v == "large-v3-turbo" else 2)' \
      "$CONFIG_FILE")"
    default_names="$("${VENV}/bin/python" -c \
      'import sys,tomllib; v=tomllib.load(open(sys.argv[1],"rb"))["whisper"]["modell_namen"]; print(1 if v == "large-v3-turbo" else 2)' \
      "$CONFIG_FILE")"
    default_medications="$("${VENV}/bin/python" -c \
      'import sys,tomllib; v=tomllib.load(open(sys.argv[1],"rb"))["whisper"]["modell_medikamente"]; print(1 if v == "large-v3-turbo" else 2)' \
      "$CONFIG_FILE")"
  fi

  if [[ -r /proc/meminfo ]]; then
    ram_mib="$(awk '/^MemTotal:/ { print int($2 / 1024); exit }' /proc/meminfo)"
    if [[ -n "$ram_mib" ]]; then
      ram_gib="$(awk -v mib="$ram_mib" 'BEGIN { printf "%.1f", mib / 1024 }')"
    fi
  fi

  printf '\nWhisper-Modellwahl (erkannter Arbeitsspeicher: %s GB):\n' "$ram_gib"
  printf '  1 = large-v3-turbo (etwa dreimal so schnell wie large-v3 und speichersparender)\n'
  printf '  2 = large-v3 (langsamer, bei Eigennamen moeglicherweise genauer)\n'
  printf 'Mit 16 GB Arbeitsspeicher koennen beide Modelle dauerhaft geladen werden.\n'
  printf 'Mit 8 GB ist die Verwendung beider Modelle moeglich, aber nicht empfohlen.\n\n'

  while true; do
    ask_value choice_names "Whisper-Modell fuer Vor- und Nachnamen (1 oder 2)" "$default_names"
    whisper_model_from_choice "$choice_names" >/dev/null \
      || { printf 'Bitte 1 oder 2 eingeben.\n'; continue; }
    ask_value choice_medications \
      "Whisper-Modell fuer Medikamente und Wirkstoffe (1 oder 2)" \
      "$default_medications"
    whisper_model_from_choice "$choice_medications" >/dev/null \
      || { printf 'Bitte 1 oder 2 eingeben.\n'; continue; }
    ask_value choice_standard \
      "Whisper-Modell fuer alle uebrigen Aufnahmen (1 oder 2)" \
      "$default_standard"
    whisper_model_from_choice "$choice_standard" >/dev/null \
      || { printf 'Bitte 1 oder 2 eingeben.\n'; continue; }

    KZF_MODEL_NAMES="$(whisper_model_from_choice "$choice_names")"
    KZF_MODEL_MEDICATIONS="$(whisper_model_from_choice "$choice_medications")"
    KZF_MODEL_STANDARD="$(whisper_model_from_choice "$choice_standard")"
    if [[ "$KZF_MODEL_NAMES" != "$KZF_MODEL_STANDARD" \
      || "$KZF_MODEL_MEDICATIONS" != "$KZF_MODEL_STANDARD" ]]; then
      unique_count=2
    else
      unique_count=1
    fi

    if (( unique_count > 1 )) && { [[ -z "$ram_mib" ]] || (( ram_mib < 15360 )); }; then
      printf '\nWARNUNG: Beide Whisper-Modelle werden dauerhaft im Arbeitsspeicher gehalten.\n'
      printf 'Auf einem System mit weniger als 16 GB ist diese Auswahl nicht empfohlen.\n'
      printf 'Sie ist zulaessig, kann aber zu Speicherdruck oder einem Abbruch des Workers fuehren.\n'
      ask_yes_no confirmation "Beide Modelle trotzdem verwenden?" "n"
      if [[ "$confirmation" != "y" ]]; then
        printf 'Bitte die drei Modellbereiche erneut auswaehlen.\n'
        continue
      fi
    fi
    break
  done
  export KZF_MODEL_STANDARD KZF_MODEL_NAMES KZF_MODEL_MEDICATIONS
}

update_existing_whisper_models(){
  "${VENV}/bin/kienzlefon-migration" \
    --config "$CONFIG_FILE" \
    --template "$SOURCE_TARGET/config/kienzlefon.toml.example" \
    --standard-model "$KZF_MODEL_STANDARD" \
    --name-model "$KZF_MODEL_NAMES" \
    --medication-model "$KZF_MODEL_MEDICATIONS" \
    --commander-ip "$KZF_COMMANDER_IP" --commander-enabled "$KZF_COMMANDER_ENABLED"
}

configure_commander_token(){
  local file="$1" token="" keep=""
  if [[ -f "$file" ]]; then
    ask_yes_no keep "Gespeicherten Kienzledoku-Commander-Token fuer ${KZF_COMMANDER_IP} beibehalten?" "j"
    [[ "$keep" != "y" ]] || return 0
    printf 'Neuen Token eingeben oder mit Enter den gespeicherten Token entfernen.\n'
  fi
  IFS= read -r -s -p "Kienzledoku-Commander-Token (optional): " token || die "Token-Eingabe abgebrochen."
  printf '\n'
  if [[ -n "$token" ]]; then
    printf '%s' "$token" | "${VENV}/bin/python" -m kienzlefon.commander_token "$file"
  elif [[ -f "$file" ]]; then
    rm -f -- "$file"
  fi
}

collect_commander_configuration(){
  local current="" default="-" choice="" file=""
  if [[ -r "$CONFIG_FILE" ]]; then
    read -r default current < <("${VENV}/bin/python" - "$CONFIG_FILE" <<'PY'
import sys, tomllib
with open(sys.argv[1], "rb") as handle:
    settings = tomllib.load(handle).get("whisper", {})
ip = settings.get("commander_ip", "")
default = ip if settings.get("commander_aktiv", True) else ""
print(default or "-", ip)
PY
    )
  fi
  while true; do
    ask_value choice "IP-Adresse des kienzledoku-Commanders im Praxisnetz (- = nur CPU)" "$default"
    if [[ "$choice" == "-" ]]; then
      KZF_COMMANDER_IP="$current"
      KZF_COMMANDER_ENABLED=false
      break
    fi
    if file="$("${VENV}/bin/python" - "$choice" "$CONFIG_FILE" <<'PY'
import sys
from pathlib import Path
from kienzlefon.commander_token import token_path
try:
    print(token_path(Path(sys.argv[2]), sys.argv[1]))
except ValueError:
    raise SystemExit(1)
PY
)"
    then
      KZF_COMMANDER_IP="$choice"
      KZF_COMMANDER_ENABLED=true
      configure_commander_token "$file"
      break
    fi
    printf 'Bitte eine gueltige IP-Adresse oder - eingeben.\n'
  done
  export KZF_COMMANDER_IP KZF_COMMANDER_ENABLED
}

update_existing_tts(){
  "${VENV}/bin/kienzlefon-migration" \
    --config "$CONFIG_FILE" \
    --template "$SOURCE_TARGET/config/kienzlefon.toml.example" \
    --tts-engine "$KZF_TTS_ENGINE" \
    --piper-voice "$KZF_TTS_VOICE" \
    --qwen-voice "$KZF_QWEN_VOICE"
}

install_qwen_tts(){
  local installer checksum online="n"
  local packaged="${SOURCE_TARGET}/install-kienzlefon-qwen3-tts-v1.5.sh"
  [[ "$KZF_INSTALL_QWEN" == "y" ]] || return 0
  if [[ ! -e "$packaged" && ! -L "$packaged" ]]; then
    [[ "$KOMBI" != "y" ]] || die "Qwen3-TTS-Installer v1.5 fehlt im Fon-Paket."
    ask_yes_no online "Der Qwen3-TTS-Installer v1.5 fehlt im Fon-Paket. Jetzt von GitHub herunterladen?" "n"
    [[ "$online" == "y" ]] || die "Download abgelehnt. Bitte ein vollständiges Fon-Paket verwenden oder eine andere TTS-Engine wählen."
  fi
  installer="$(mktemp /tmp/kienzlefon-qwen3-tts-v1.5.XXXXXX)"
  if [[ "$online" == "y" ]]; then
    if ! download "$QWEN_INSTALLER_URL" "$installer"; then
      rm -f -- "$installer"
      die "Qwen3-TTS-Installer v1.5 konnte nicht geladen werden."
    fi
  elif [[ ! -f "$packaged" ]] || ! cp -- "$packaged" "$installer"; then
    rm -f -- "$installer"
    die "Qwen3-TTS-Installer v1.5 im Fon-Paket konnte nicht gelesen werden."
  fi
  if ! bash -n "$installer"; then
    rm -f -- "$installer"
    die "Qwen3-TTS-Installer v1.5 hat eine ungueltige Shell-Syntax."
  fi
  checksum="$(sha256sum "$installer" | awk '{print $1}')"
  if [[ "$checksum" != "$QWEN_INSTALLER_SHA256" ]]; then
    rm -f -- "$installer"
    die "Qwen3-TTS-Installer v1.5 stimmt nicht mit der freigegebenen SHA-256-Pruefsumme ueberein."
  fi
  printf 'Qwen3-TTS-Installer v1.5 verifiziert (SHA-256: %s).\n' "$checksum"
  if ! bash "$installer" --offline-only; then
    rm -f -- "$installer"
    die "Qwen3-TTS-Installation v1.5 ist fehlgeschlagen."
  fi
  rm -f -- "$installer"
  [[ -x "$QWEN_GENERATOR" ]] \
    || die "Qwen3-TTS-Generator fehlt nach der Installation: ${QWEN_GENERATOR}"
  qwen_generator_knows_worker \
    || die "Qwen3-TTS-Generator hat den Kienzlefon-Worker nicht in seiner Positivliste."
  "$QWEN_GENERATOR" --help >/dev/null
}

configure_demo_anonymization(){
  local demo_mode="" current="" default="n" choice="" value="false"
  demo_mode="$(${VENV}/bin/python -c \
    'import sys,tomllib; print("y" if tomllib.load(open(sys.argv[1],"rb"))["telepraxis"].get("demo", False) else "n")' \
    "$CONFIG_FILE")"
  [[ "$demo_mode" == "y" ]] || return 0
  current="$(${VENV}/bin/python -c \
    'import sys,tomllib; print("y" if tomllib.load(open(sys.argv[1],"rb"))["telepraxis"].get("anrufernummern_anonymisieren", False) else "n")' \
    "$CONFIG_FILE")"
  [[ "$current" == "y" ]] && default="j"
  printf '\nDie optionale Anonymisierung ersetzt in der lokalen JSON-Ablage id und telefon durch #anonymisiert demo#.\n'
  printf 'Audiodateien und in Freitexten genannte Rufnummern werden dadurch nicht veraendert.\n'
  ask_yes_no choice "Anrufernummern in der lokalen JSON-Ablage anonymisieren?" "$default"
  [[ "$choice" == "y" ]] && value="true"
  "${VENV}/bin/kienzlefon-migration" \
    --config "$CONFIG_FILE" \
    --template "$SOURCE_TARGET/config/kienzlefon.toml.example" \
    --demo-anonymize "$value"
}

validated_public_key(){
  # Read only the supplied file or pipe, never read ahead on the dialog terminal.
  "${VENV}/bin/python" -c '
import sys
from pathlib import Path
from cryptography.hazmat.primitives import serialization
from kienzlefon.crypto import EncryptionError, parse_rsa_public_key

try:
    pem = Path(sys.argv[1]).read_bytes() if len(sys.argv) > 1 else sys.stdin.buffer.read()
    key = parse_rsa_public_key(pem)
except OSError as exc:
    sys.exit(f"Die PEM-Datei konnte nicht gelesen werden: {exc.strerror}.")
except EncryptionError as exc:
    sys.exit(str(exc))
sys.stdout.buffer.write(key.public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo))
' "$@"
}

collect_delivery_public_key() (
  local method source line first pem verified temporary
  printf '\nBenötigt wird der RSA-Public-Key des Praxisservers.\n'
  printf 'Der App-Installer gibt ihn bei der Einrichtung der App mit Abholer aus.\n'
  while true; do
    printf '\nWie möchtest du den RSA-Public-Key angeben?\n'
    printf '  1  PEM-Block hier einfügen\n  2  Vorhandene PEM-Datei auf diesem Server auswählen\n'
    ask_value method "Auswahl" "1"
    case "$method" in
      1)
        printf 'Bitte den vollständigen RSA-Public-Key einfügen,\n'
        printf 'von -----BEGIN PUBLIC KEY----- bis einschließlich -----END PUBLIC KEY-----.\n'
        IFS= read -r first || die "Die Schlüsseleingabe wurde beendet."
        first="${first%$'\r'}"
        if [[ "$first" != "-----BEGIN "*----- ]]; then
          printf 'Die erste Zeile muss -----BEGIN PUBLIC KEY----- sein. Bitte erneut eingeben.\n' >&2
          continue
        fi
        pem="$first"
        while true; do
          IFS= read -r line || die "Der PEM-Block endet vor der END-Zeile."
          line="${line%$'\r'}"
          pem+=$'\n'"$line"
          [[ "$line" != "-----END "* ]] || break
        done
        if [[ "$first" != "-----BEGIN PUBLIC KEY-----" || "$line" != "-----END PUBLIC KEY-----" ]]; then
          printf 'Erwartet wird ein öffentlicher PEM-Block mit BEGIN PUBLIC KEY und END PUBLIC KEY.\n' >&2
          continue
        fi
        verified="$(printf '%s\n' "$pem" | validated_public_key)" || continue
        ;;
      2)
        ask_value source "Pfad zur Telepraxis-Public-Key-PEM-Datei" ""
        if [[ ! -f "$source" || ! -r "$source" ]]; then
          printf 'Die angegebene PEM-Datei fehlt oder ist nicht lesbar.\n' >&2
          continue
        fi
        verified="$(validated_public_key "$source")" || continue
        ;;
      *) printf 'Bitte 1 oder 2 eingeben.\n' >&2; continue ;;
    esac
    break
  done

  [[ -d "$CONFIG_DIR" ]] || install -d -m 0755 "$CONFIG_DIR"
  [[ ! -d "$PUBLIC_KEY_FILE" ]] || die "Der Zielpfad für den RSA-Public-Key ist ein Verzeichnis."
  temporary="$(mktemp "${PUBLIC_KEY_FILE}.XXXXXX")"
  trap 'rm -f -- "$temporary"' EXIT
  printf '%s\n' "$verified" > "$temporary"
  chmod 0644 "$temporary"
  mv -f -- "$temporary" "$PUBLIC_KEY_FILE"
)

collect_delivery_configuration(){
  local default="2" choice="" audio_default="n" keep_key="n"
  local -a current=()
  if [[ -r "$CONFIG_FILE" ]]; then
    mapfile -t current < <("${VENV}/bin/python" - "$CONFIG_FILE" <<'PY'
import sys, tomllib
with open(sys.argv[1], "rb") as handle:
    data = tomllib.load(handle).get("telepraxis", {})
print("1" if data.get("demo") else "2")
print("j" if data.get("audio_beilegen") else "n")
print(data.get("public_key", ""))
print("j" if data.get("anrufernummern_anonymisieren") else "n")
PY
    )
    default="${current[0]:-2}"
    audio_default="${current[1]:-n}"
  fi
  printf '\nWie sollen die Vorgänge an die Kienzlefon-App übergeben werden?\n'
  printf '  1) Lokale Ablage in der Praxis (unverschlüsselt)\n'
  printf '     Wenn Kienzlefon direkt in der Praxis betrieben wird.\n'
  printf '     Kienzlefon legt die Vorgänge direkt in der Inbox der App ab.\n'
  printf '  2) Verschlüsselte Ablage zur Abholung\n'
  printf '     Zum Beispiel für Kienzlefon auf einem Root-Server im Rechenzentrum.\n'
  printf '     In der Praxis muss ein lokaler Abholer eingerichtet werden.\n'
  printf '     Er holt die verschlüsselten Vorgänge ab und entschlüsselt sie vor Ort.\n'
  printf '     Die Anfragen werden ausschließlich in der Praxis bearbeitet.\n'
  while true; do
    case "${KZF_ZUSTELLUNG:-}" in
      direktapp) choice=1 ;;
      verschluesseler) choice=2 ;;
      *) ask_value choice "Auswahl (1 oder 2)" "$default" ;;
    esac
    case "$choice" in 1|2) break ;; esac
    printf 'Bitte 1 oder 2 eingeben.\n'
  done
  KZF_DEMO_MODE="n"
  KZF_DEMO_ANONYMIZE="n"
  KZF_DELIVERY_PUBLIC_KEY="${current[2]:-$PUBLIC_KEY_FILE}"
  local key_file="$KZF_DELIVERY_PUBLIC_KEY"
  [[ "$key_file" == /* ]] || key_file="$CONFIG_DIR/$key_file"
  if [[ "$choice" == "1" ]]; then
    KZF_DEMO_MODE="y"
    KZF_DELIVERY_PUBLIC_KEY=""
    [[ "${current[3]:-n}" != "j" ]] || KZF_DEMO_ANONYMIZE="y"
  elif [[ ! -f "$key_file" ]] || ! validated_public_key "$key_file" >/dev/null; then
    collect_delivery_public_key
    KZF_DELIVERY_PUBLIC_KEY="$PUBLIC_KEY_FILE"
  fi
  ask_yes_no KZF_ATTACH_AUDIO "Audio beilegen? Bei Nein wird nur JSON ausgegeben." "$audio_default"
  if [[ "$choice" == "2" && "$KZF_ATTACH_AUDIO" == "y" && ( "$default" != "2" || "$audio_default" != "j" ) ]]; then
    ask_yes_no keep_key "Der lokale Praxis-Abholer unterstützt Vorgangspaket v1 und Quittungen?" "n"
    [[ "$keep_key" == "y" ]] || die "Bitte den kompatiblen Abholer einrichten oder Nur JSON wählen."
  fi
  export KZF_DEMO_MODE KZF_DEMO_ANONYMIZE KZF_DELIVERY_PUBLIC_KEY KZF_ATTACH_AUDIO
}

update_existing_delivery(){
  local local_delivery=false attach_audio=false
  [[ "$KZF_DEMO_MODE" != "y" ]] || local_delivery=true
  [[ "$KZF_ATTACH_AUDIO" != "y" ]] || attach_audio=true
  "${VENV}/bin/kienzlefon-migration" --config "$CONFIG_FILE" \
    --template "$SOURCE_TARGET/config/kienzlefon.toml.example" \
    --local-delivery "$local_delivery" --attach-audio "$attach_audio" \
    --delivery-public-key "$KZF_DELIVERY_PUBLIC_KEY"
}

collect_statistics_configuration(){
  local current="" choice="" control_id=""
  if [[ "$MIT_T2MED" == y ]]; then
    export KZF_STATISTICS_PBX_ID="$FULL_PBX_ID"
    return
  fi
  if [[ -r "$CONFIG_FILE" ]]; then
    control_id="$("${VENV}/bin/python" -c 'import sys,tomllib; c=tomllib.load(open(sys.argv[1],"rb")).get("control_api",{}); print(c.get("pbx_id","") if c.get("enabled") else "")' "$CONFIG_FILE")"
    if [[ -n "$control_id" ]]; then
      log "Anrufstatistik verwendet die vorhandene Anlagenkennung der Rufgruppensteuerung: $control_id"
      export KZF_STATISTICS_PBX_ID="$control_id"
      return
    fi
    current="$("${VENV}/bin/python" -c \
      'import sys,tomllib; print(tomllib.load(open(sys.argv[1],"rb")).get("anrufstatistik", {}).get("pbx_id", ""))' \
      "$CONFIG_FILE")"
  fi
  ask_value choice "Anlagenkennung fuer die Anrufstatistik (- = aus, identisch zur Middleware)" "${current:--}"
  [[ "$choice" != "-" ]] || choice=""
  if [[ -n "$choice" && ! "$choice" =~ ^[A-Za-z0-9_.-]{1,64}$ ]]; then
    die "Die Anlagenkennung ist ungueltig."
  fi
  export KZF_STATISTICS_PBX_ID="$choice"
}

configure_hold_music(){
  local current_installed="y" current_mode="musik"
  local install_music="" mode_choice="1" default_install="n" default_mode="1"
  mapfile -t hold_current < <("${VENV}/bin/python" - "$CONFIG_FILE" <<'PY'
import sys, tomllib
with open(sys.argv[1], "rb") as handle:
    section = tomllib.load(handle).get("wartemusik", {})
print("y" if section.get("installiert", True) else "n")
print(section.get("modus", "musik" if section.get("installiert", True) else "klingelzeichen"))
PY
  )
  current_installed="${hold_current[0]:-y}"
  current_mode="${hold_current[1]:-musik}"
  [[ "$current_installed" == "y" ]] && default_install="j"
  [[ "$current_mode" == "musik" ]] && default_mode="2"
  ask_yes_no install_music "Wartemusik von Johannes Plachetka installieren?" "$default_install"
  if [[ "$install_music" == "y" ]]; then
    printf '\nWiedergabe in Praxis-, Apotheken- und Sonderqueue:\n'
    printf '  1) Klingelzeichen (Musik bleibt ueber 8805 hoerbar)\n'
    printf '  2) Melodie\n'
    while true; do
      ask_value mode_choice "Wiedergabe (1 oder 2)" "$default_mode"
      case "$mode_choice" in
        1) current_mode="klingelzeichen"; break ;;
        2) current_mode="musik"; break ;;
        *) printf 'Bitte 1 oder 2 eingeben.\n' ;;
      esac
    done
  else
    current_mode="klingelzeichen"
  fi
  export CONFIG_FILE KZF_HOLD_INSTALLED="$install_music" KZF_HOLD_MODE="$current_mode"
  "${VENV}/bin/python" - <<'PY'
import json, os, re, tomllib
from pathlib import Path

target = Path(os.environ["CONFIG_FILE"])
text = target.read_text(encoding="utf-8")
values = {
    "installiert": os.environ["KZF_HOLD_INSTALLED"] == "y",
    "modus": os.environ["KZF_HOLD_MODE"],
}
for key, value in values.items():
    literal = ("true" if value else "false") if isinstance(value, bool) else json.dumps(value)
    pattern = re.compile(
        rf"(^\[wartemusik\]\n(?:(?!^\[).)*?^{key}\s*=\s*)[^\n]*$", re.M | re.S
    )
    text, count = pattern.subn(rf"\g<1>{literal}", text, count=1)
    if count != 1:
        raise SystemExit(f"ERROR: [wartemusik].{key} fehlt nach der Migration")
tomllib.loads(text)
temporary = target.with_name(f".{target.name}.wartemusik.{os.getpid()}")
temporary.write_text(text, encoding="utf-8")
os.chmod(temporary, target.stat().st_mode & 0o777)
os.replace(temporary, target)
PY
}

install_hold_music(){
  local installed source formats
  installed="$(${VENV}/bin/python -c \
    'import sys,tomllib; print("y" if tomllib.load(open(sys.argv[1],"rb"))["wartemusik"]["installiert"] else "n")' \
    "$CONFIG_FILE")"
  [[ "$installed" == "y" ]] || return 0
  source="${SOURCE_TARGET}/johannes-plachetka-warteschlange.wav"
  [[ -s "$source" ]] || die "Freigegebene Wartemusik-Quelldatei fehlt: ${source}"
  formats="$(asterisk -rx "core show file formats")" \
    || die "Asterisk-Dateiformate konnten nicht geprueft werden."
  for format in g722 sln16 alaw ulaw; do
    [[ "$formats" =~ (^|[[:space:]])${format}([[:space:]]|$) ]] \
      || die "Asterisk unterstuetzt das erforderliche Audioformat ${format} nicht."
  done
  asterisk_supports_music_on_hold \
    || die "Die Asterisk-Anwendung MusicOnHold ist nicht verfuegbar."
  "${VENV}/bin/python" -m kienzlefon.hold_music \
    --config "$CONFIG_FILE" --source "$source"
}

ask_secret(){
  local __var="$1" prompt="$2" value=""
  read -r -s -p "${prompt}: " value
  printf '\n'
  [[ -n "$value" ]] || die "${prompt} darf nicht leer sein."
  printf -v "$__var" '%s' "$value"
}

download(){
  local url="$1" target="$2"
  local temporary="${target}.tmp.$$"
  curl -fsSL "$url" -o "$temporary"
  [[ -s "$temporary" ]] || die "Download leer: ${url}"
  mv -f "$temporary" "$target"
}

ffmpeg_supports_filter(){
  local filter="$1" filters=""
  filters="$(ffmpeg -hide_banner -filters 2>/dev/null)" || return 1
  [[ "$filters" =~ [[:space:]]${filter}[[:space:]] ]]
}

asterisk_supports_format(){
  local format="$1" formats=""
  formats="$(asterisk -rx "core show file formats")" || return 1
  [[ "$formats" =~ (^|[[:space:]])${format}([[:space:]]|$) ]]
}

asterisk_supports_music_on_hold(){
  local application=""
  application="$(asterisk -rx "core show application MusicOnHold" 2>&1)" || return 1
  [[ "$application" != *"No application"* && "$application" == *"MusicOnHold("* ]]
}

ensure_kienzlefax(){
  local install_kfx=""
  if [[ ! -f "$KFX_ENV" || ! -r "$KFX_ENV" ]]; then
    [[ "$KOMBI" != "y" ]] || die "Kienzlefax-Grundinstallation fehlt: ${KFX_ENV}"
    ask_yes_no install_kfx "Kienzlefax-Grundinstallation fehlt. Jetzt installieren?" "j"
    [[ "$install_kfx" == "y" ]] || die "Kienzlefon setzt eine Kienzlefax-Telefoniebasis voraus."
    local installer
    installer="$(mktemp)"
    download "$KFX_INSTALLER_URL" "$installer"
    chmod +x "$installer"
    "$installer"
    rm -f "$installer"
  fi

  unset KFX_PHONE_QUEUE_ENABLED
  # shellcheck disable=SC1090
  source "$KFX_ENV"
  if [[ "${KFX_PHONE_QUEUE_ENABLED:-n}" != "y" ]]; then
    [[ "$KOMBI" != "y" ]] || die "Kienzlefax-Praxisqueue ist in ${KFX_ENV} nicht aktiviert."
    ask_yes_no install_kfx "Kienzlefax-Praxisqueue ist nicht aktiv. Kienzlefax erneut konfigurieren?" "j"
    [[ "$install_kfx" == "y" ]] || die "Die bestehende Queue 'praxis' ist erforderlich."
    local installer
    installer="$(mktemp)"
    download "$KFX_INSTALLER_URL" "$installer"
    chmod +x "$installer"
    "$installer"
    rm -f "$installer"
    # shellcheck disable=SC1090
    source "$KFX_ENV"
  fi

  [[ "${KFX_PHONE_QUEUE_ENABLED:-n}" == "y" ]] || die "Kienzlefax-Praxisqueue ist weiterhin deaktiviert."
  local dialplan="${ASTERISK_DIR}/extensions-kfx-telefonie.conf"
  local pjsip="${ASTERISK_DIR}/pjsip-kfx-telefonie.conf"
  local queues="${ASTERISK_DIR}/queues-kfx.conf"
  [[ -f "$dialplan" && -r "$dialplan" && -s "$dialplan" ]] || die "Kienzlefax-Telefoniedialplan fehlt oder ist leer: ${dialplan}"
  [[ -f "$pjsip" && -r "$pjsip" && -s "$pjsip" ]] || die "Kienzlefax-PJSIP-Konfiguration fehlt oder ist leer: ${pjsip}"
  [[ -f "$queues" && -r "$queues" ]] || die "Kienzlefax-Queue-Konfiguration fehlt: ${queues}"
  grep -q '^[[:space:]]*\[praxis\]' "$queues" || die "Kienzlefax-Queue [praxis] fehlt in ${queues}."
  grep -qs '^[[:space:]]*\[kfx_external_capacity\]' "${ASTERISK_DIR}/extensions.conf" \
    || grep -q '^[[:space:]]*\[kfx_external_capacity\]' "$dialplan" \
    || die "Gemeinsamer Kienzlefax-Kapazitaetsguard fehlt; mindestens Stand 3.3.19 ist erforderlich."
  if [[ "$KOMBI" == "y" ]]; then
    # install_asterisk_config adds includes to these existing Asterisk files.
    local name context
    for name in extensions.conf pjsip.conf queues.conf features.conf; do
      [[ -f "${ASTERISK_DIR}/${name}" && -r "${ASTERISK_DIR}/${name}" ]] \
        || die "Asterisk-Grundkonfiguration fehlt: ${ASTERISK_DIR}/${name}"
    done
    for context in kfx-phone-in kfx-phone-queue; do
      grep -Fxq "[${context}]" "$dialplan" || die "Kienzlefax-Dialplankontext [${context}] fehlt: ${dialplan}"
    done
  fi
}

prepare_source(){
  if [[ "$KOMBI" == "y" ]]; then
    SOURCE_DIR="$SCRIPT_DIR"
    local inventory="${SOURCE_DIR}/scripts/package-files.txt" file path
    [[ -f "$inventory" && -r "$inventory" && -s "$inventory" ]] \
      || die "Fon-Paket unvollstaendig: Dateiliste fehlt: ${inventory}"
    while IFS= read -r file || [[ -n "$file" ]]; do
      path="${SOURCE_DIR}/${file}"
      [[ -n "$file" && "$file" != /* && "/$file/" != */../* && -f "$path" && -r "$path" \
         && ( -s "$path" || "${file##*/}" == __init__.py ) && "$(readlink -f "$path")" == "$path" ]] \
        || die "Fon-Paket unvollstaendig oder ungueltig: ${file}"
    done < "$inventory"
    bash -n "${SOURCE_DIR}/kienzlefon-webinterface-installer.sh" || die "Webinterface-Installer enthaelt einen Syntaxfehler."
    return 0
  fi
  if [[ -f "${SCRIPT_DIR}/pyproject.toml" && -d "${SCRIPT_DIR}/kienzlefon" ]]; then
    SOURCE_DIR="$SCRIPT_DIR"
    return
  fi
  local archive extract
  archive="$(mktemp)"
  extract="$(mktemp -d)"
  download "$ARCHIVE_URL" "$archive"
  tar -xzf "$archive" -C "$extract"
  SOURCE_DIR="$(find "$extract" -mindepth 1 -maxdepth 1 -type d -name 'kienzlefon-*' | head -n1)"
  [[ -n "$SOURCE_DIR" && -f "${SOURCE_DIR}/pyproject.toml" ]] || die "Projektarchiv ist unvollstaendig."
}

install_packages(){
  export DEBIAN_FRONTEND=noninteractive
  local packages=(python3 python3-venv python3-pip ffmpeg curl wget openssl rsync acl libgomp1 iproute2)
  [[ "${KOMBI:-n}" != "y" ]] || packages+=(php-cli)
  apt-get update
  apt-get -o DPkg::Lock::Timeout=300 install -y "${packages[@]}"
  ffmpeg_supports_filter loudnorm \
    || die "Das installierte FFmpeg unterstuetzt den erforderlichen loudnorm-Filter nicht."
  python3 - <<'PY'
import sys
if sys.version_info < (3, 11):
    raise SystemExit("ERROR: Python 3.11 oder neuer ist erforderlich.")
PY
}

copy_and_install_project(){
  install -d -m 0755 "$INSTALL_ROOT" "$SOURCE_TARGET"
  if [[ "$(readlink -f "$SOURCE_DIR")" != "$(readlink -f "$SOURCE_TARGET")" ]]; then
    local listing="$SOURCE_DIR/scripts/package-files.txt" helper=install-kienzlefon-qwen3-tts-v1.5.sh
    if [[ "$KOMBI" == n && ! -e "$SOURCE_DIR/$helper" ]]; then
      # Legacy standalone setup can explicitly fetch the pinned helper later.
      listing=-
    fi
    rsync -a --checksum --files-from="$listing" \
      "${SOURCE_DIR}/" "${SOURCE_TARGET}/" < <(if [[ "$listing" == - ]]; then
        grep -Fxv "$helper" "$SOURCE_DIR/scripts/package-files.txt"
      fi)
  fi
  if [[ ! -x "${VENV}/bin/python" ]]; then
    python3 -m venv "$VENV"
  fi
  "${VENV}/bin/python" -m pip install --upgrade pip wheel
  "${VENV}/bin/python" -m pip install --upgrade "$SOURCE_TARGET"
  for command in kienzlefon-ansagen kienzlefon-config kienzlefon-status kienzlefon-asterisk kienzlefon-fehler kienzlefon-migration; do
    ln -sfn "${VENV}/bin/${command}" "/usr/local/sbin/${command}"
  done
}

ask_schedule_value() {
  local field="$1" prompt="$2" earlier="${3:-}" required="${4:-n}"
  local candidate status
  while true; do
    ask_value "$field" "$prompt" ""
    candidate="${!field}"
    if [[ "$required" == "y" && -z "${candidate//[[:space:]]/}" ]]; then
      printf 'Bitte die gemeinsame Vormittagsöffnungszeit eingeben.\n'
      continue
    fi
    if [[ -n "$earlier" ]]; then
      candidate="${earlier}${candidate:+,${candidate}}"
    fi
    if "${VENV}/bin/python" -m kienzlefon.installer_times validate "$candidate"; then
      return 0
    else
      status=$?
      [[ "$status" == 2 ]] || return "$status"
    fi
  done
}

collect_schedule() {
  local prefix="$1"
  local label="$2"
  local day day_key variable
  local value=""

  for day in montag dienstag mittwoch donnerstag freitag samstag sonntag; do
    case "$day" in
      montag) day_key="MONTAG" ;;
      dienstag) day_key="DIENSTAG" ;;
      mittwoch) day_key="MITTWOCH" ;;
      donnerstag) day_key="DONNERSTAG" ;;
      freitag) day_key="FREITAG" ;;
      samstag) day_key="SAMSTAG" ;;
      sonntag) day_key="SONNTAG" ;;
    esac
    variable="${prefix}_${day_key}"
    value=""

    ask_schedule_value value \
      "${label} ${day} (ohne Klammern; z.B. 08:00-12:00,14:00-17:00; leer=geschlossen)"

    printf -v "$variable" '%s' "$value"
    export "$variable"
  done
}


set_schedule_value() {
  local prefix="$1" day_key="$2" value="$3" variable
  variable="${prefix}_${day_key}"
  printf -v "$variable" '%s' "$value"
  export "$variable"
}


collect_opening_schedule() {
  local same_morning="" morning="" afternoon="" combined="" weekend=""
  local day day_key day_label

  ask_yes_no same_morning \
    "Sind die Vormittagsoeffnungszeiten montags bis freitags gleich?" "j"
  if [[ "$same_morning" != "y" ]]; then
    collect_schedule KZF_OPEN "Praxisoeffnungszeiten"
    return
  fi

  ask_schedule_value morning \
    "Gemeinsame Vormittagsoeffnungszeit Montag bis Freitag (z.B. 08:00-12:00)" "" y

  for day in montag dienstag mittwoch donnerstag freitag; do
    case "$day" in
      montag) day_key="MONTAG"; day_label="Montag" ;;
      dienstag) day_key="DIENSTAG"; day_label="Dienstag" ;;
      mittwoch) day_key="MITTWOCH"; day_label="Mittwoch" ;;
      donnerstag) day_key="DONNERSTAG"; day_label="Donnerstag" ;;
      freitag) day_key="FREITAG"; day_label="Freitag" ;;
    esac
    ask_schedule_value afternoon \
      "Praxisoeffnungszeit ${day_label} nachmittags (leer=geschlossen)" "$morning"
    combined="$morning"
    if [[ -n "$afternoon" ]]; then
      combined="${combined},${afternoon}"
    fi
    set_schedule_value KZF_OPEN "$day_key" "$combined"
  done

  ask_schedule_value weekend "Praxisoeffnungszeiten Samstag (leer=geschlossen)" ""
  set_schedule_value KZF_OPEN "SAMSTAG" "$weekend"
  ask_schedule_value weekend "Praxisoeffnungszeiten Sonntag (leer=geschlossen)" ""
  set_schedule_value KZF_OPEN "SONNTAG" "$weekend"
}


collect_phone_schedule() {
  local same_weekdays="" weekdays="" weekend="" day_key
  ask_yes_no same_weekdays "Sind die Telefonzeiten montags bis freitags gleich?" "j"
  if [[ "$same_weekdays" != "y" ]]; then
    collect_schedule KZF_PHONE "Telefonzeiten"
    return
  fi

  ask_schedule_value weekdays \
    "Gemeinsame Telefonzeiten Montag bis Freitag (z.B. 08:00-12:00)" ""
  for day_key in MONTAG DIENSTAG MITTWOCH DONNERSTAG FREITAG; do
    set_schedule_value KZF_PHONE "$day_key" "$weekdays"
  done
  ask_schedule_value weekend "Telefonzeiten Samstag (leer=geschlossen)" ""
  set_schedule_value KZF_PHONE "SAMSTAG" "$weekend"
  ask_schedule_value weekend "Telefonzeiten Sonntag (leer=geschlossen)" ""
  set_schedule_value KZF_PHONE "SONNTAG" "$weekend"
}


copy_schedule() {
  local source_prefix="$1" target_prefix="$2" day_key source_variable
  for day_key in MONTAG DIENSTAG MITTWOCH DONNERSTAG FREITAG SAMSTAG SONNTAG; do
    source_variable="${source_prefix}_${day_key}"
    set_schedule_value "$target_prefix" "$day_key" "${!source_variable}"
  done
}


collect_time_configuration() {
  local same_hours=""
  collect_opening_schedule
  collect_phone_schedule
  ask_yes_no same_hours \
    "Apothekenzugang zu denselben Zeiten wie die Praxisoeffnungszeiten anbieten?" "j"
  if [[ "$same_hours" == "y" ]]; then
    copy_schedule KZF_OPEN KZF_PHARMACY
  else
    collect_schedule KZF_PHARMACY "Apothekenzugang"
  fi
  ask_yes_no same_hours \
    "Fachstellenzugang zu denselben Zeiten wie die Praxisoeffnungszeiten anbieten?" "j"
  if [[ "$same_hours" == "y" ]]; then
    copy_schedule KZF_OPEN KZF_SPECIALIST
  else
    collect_schedule KZF_SPECIALIST "Fachstellenzugang"
  fi
}


update_existing_times() {
  "${VENV}/bin/python" -m kienzlefon.installer_times "${1:-update}" "$CONFIG_FILE"
}

direct_number_available(){
  local other="" other_label=""
  if [[ "$1" == KZF_RED_LINE && "${KZF_QUEUE_LINE_AKTIV:-n}" == y ]]; then
    other="$KZF_QUEUE_LINE_DID"; other_label="direkte Praxisqueue"
  fi
  "${VENV}/bin/python" - "$2" "${KZF_AREA_CODE:-}" "$CONFIG_FILE" \
    "${KFX_PHONE_IN_SIP_NUMBER:-}" "${KFX_FAX_DID:-}" "$other" "$other_label" <<'PY_DID'
import sys, tomllib
from pathlib import Path
from kienzlefon.config import did_variants
did, area, config, main, fax, other, label = sys.argv[1:]
if not area and Path(config).is_file():
    with open(config, "rb") as handle:
        area = tomllib.load(handle).get("wahlregeln", {}).get("ortsvorwahl", "")
for used, role in ((main, "Hauptnummer mit Begrüßung und IVR"), (fax, "Fax"), (other, label)):
    if did_variants(did, area) & did_variants(used, area):
        print(f"Die Rufnummer {did} ist bereits belegt ({role}). Bitte eine eigene Direktnummer wählen.", file=sys.stderr)
        sys.exit(1)
PY_DID
}

collect_sip_line(){
  local prefix="$1" label="$2" section="$3"
  local enabled did user password domain proxy expiration outbound change keep
  local -a current=()
  if [[ -r "$CONFIG_FILE" ]]; then
    mapfile -t current < <("${VENV}/bin/python" - "$CONFIG_FILE" "$section" <<'PY'
import sys, tomllib
with open(sys.argv[1], "rb") as handle:
    line = tomllib.load(handle).get(sys.argv[2], {})
print("y" if line.get("aktiv", False) else "n")
for key in ("rufnummer", "benutzer", "passwort", "domain", "outbound_proxy"):
    print(line.get(key, ""))
print(line.get("expiration", 300))
print("y" if line.get("ausgehend_verwenden", False) else "n")
PY
    )
  fi
  enabled="${current[0]:-n}"
  did="${current[1]:-}"; user="${current[2]:-}"; password="${current[3]:-}"
  domain="${current[4]:-}"; proxy="${current[5]:-}"
  expiration="${current[6]:-300}"; outbound="${current[7]:-n}"
  ask_yes_no change "Separate externe Rufnummer fuer ${label} einrichten oder aendern?" "n"
  if [[ "$change" == n && "$enabled" == y ]] && ! direct_number_available "$prefix" "$did"; then
    change=y
  fi
  if [[ "$change" == "y" ]]; then
    if [[ "$enabled" == "y" ]]; then
      ask_yes_no enabled "Direktnummer fuer ${label} aktiv lassen?" "j"
    else
      enabled="y"
    fi
    if [[ "$enabled" == "y" ]]; then
      while true; do
        ask_value did "Externe Rufnummer/DID fuer ${label}" "$did"
        if [[ "$did" =~ ^\+?[0-9]+$ ]] && direct_number_available "$prefix" "$did"; then break; fi
        log "Bitte eine gültige, freie DID eingeben."
        did=""
      done
      did="${did#+}"
      ask_value user "SIP-Benutzer fuer ${label}" "${user:-$did}"
      keep="n"
      if [[ -n "$password" ]]; then
        ask_yes_no keep "Vorhandenes SIP-Passwort fuer ${label} beibehalten?" "j"
      fi
      [[ "$keep" == "y" ]] || ask_secret password "SIP-Passwort fuer ${label}"
      ask_value domain "SIP-Domain fuer ${label}" "${domain:-${KFX_PHONE_IN_SIP_DOMAIN:-}}"
      [[ -n "$domain" ]] || die "SIP-Domain fuer ${label} fehlt."
      ask_value proxy "Outbound-Proxy fuer ${label} (- = keiner)" "${proxy:-${KFX_PHONE_IN_SIP_OUTBOUND_PROXY:--}}"
      [[ "$proxy" != "-" ]] || proxy=""
      ask_value expiration "Registration-Expiration fuer ${label}" "$expiration"
      [[ "$expiration" =~ ^[1-9][0-9]*$ ]] || die "Registration-Expiration muss positiv sein."
      local outbound_default="n"
      [[ "$outbound" != "y" ]] || outbound_default="j"
      ask_yes_no outbound "Diese Rufnummer ausgehend verwenden? Empfehlung: Praxis-Hauptnummer" "$outbound_default"
    else
      did=""; user=""; password=""; domain=""; proxy=""; expiration="300"; outbound="n"
    fi
  fi
  printf -v "${prefix}_AKTIV" '%s' "$enabled"
  printf -v "${prefix}_DID" '%s' "$did"
  printf -v "${prefix}_USER" '%s' "$user"
  printf -v "${prefix}_PASSWORD" '%s' "$password"
  printf -v "${prefix}_DOMAIN" '%s' "$domain"
  printf -v "${prefix}_PROXY" '%s' "$proxy"
  printf -v "${prefix}_EXPIRATION" '%s' "$expiration"
  printf -v "${prefix}_OUTBOUND" '%s' "$outbound"
  export "${prefix}_AKTIV" "${prefix}_DID" "${prefix}_USER" "${prefix}_PASSWORD"
  export "${prefix}_DOMAIN" "${prefix}_PROXY" "${prefix}_EXPIRATION" "${prefix}_OUTBOUND"
}

collect_direct_numbers(){
  log "Hauptnummer mit Begrüßung und IVR (Telefoniebasis): ${KFX_PHONE_IN_SIP_NUMBER:-unbekannt}; Fax: ${KFX_FAX_DID:-nicht eingerichtet}."
  collect_sip_line KZF_QUEUE_LINE "die direkte Praxisqueue" sip_direkte_queue
  collect_sip_line KZF_RED_LINE "den Rufweg ROT" sip_rotes_telefon
}

update_existing_direct_numbers(){
  export CONFIG_FILE
  "${VENV}/bin/python" - <<'PY'
import json, os, re, tempfile
from pathlib import Path
from kienzlefon.config import load_config

target = Path(os.environ["CONFIG_FILE"])
text = target.read_text(encoding="utf-8")
if os.environ.get("KZF_MAIN_NUMBER"):
    from kienzlefon.webadmin import _set_toml_value
    text = _set_toml_value(text, "asterisk", "hauptausgang_nummer", os.environ["KZF_MAIN_NUMBER"])
    text = _set_toml_value(text, "asterisk", "hauptausgang_endpoint", os.environ["KZF_MAIN_ENDPOINT"])
for section, prefix in (("sip_direkte_queue", "KZF_QUEUE_LINE"), ("sip_rotes_telefon", "KZF_RED_LINE")):
    head = f"[{section}]\n"
    start = text.index(head) + len(head)
    end = text.find("\n[", start)
    if end < 0:
        end = len(text)
    body = text[start:end]
    for key, suffix in (
        ("aktiv", "AKTIV"), ("rufnummer", "DID"), ("benutzer", "USER"),
        ("passwort", "PASSWORD"), ("domain", "DOMAIN"), ("outbound_proxy", "PROXY"),
        ("expiration", "EXPIRATION"), ("ausgehend_verwenden", "OUTBOUND"),
    ):
        value = os.environ[f"{prefix}_{suffix}"]
        if suffix in ("AKTIV", "OUTBOUND"):
            value = value == "y"
        elif suffix == "EXPIRATION":
            value = int(value)
        body, count = re.subn(rf"^{key}\s*=.*$", lambda _: f"{key} = {json.dumps(value)}",
                              body, count=1, flags=re.M)
        if count != 1:
            raise SystemExit(f"Fehlendes Installationsfeld [{section}].{key}")
    text = text[:start] + body + text[end:]
with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=target.parent, delete=False) as handle:
    handle.write(text)
    temporary = Path(handle.name)
try:
    os.chmod(temporary, target.stat().st_mode & 0o777)
    load_config(temporary)
    os.replace(temporary, target)
finally:
    temporary.unlink(missing_ok=True)
PY
}

configure_provider_target_formats(){
  local -a endpoints=()
  if [[ "${KFX_PHONE_IN_PROVIDER:-}" == "voip2gsm" ]]; then
    endpoints+=(kfx-phone-in-endpoint)
  fi
  if [[ "${KFX_PHONE_OUT_PROVIDER:-}" == "voip2gsm" ]]; then
    endpoints+=(kfx-phone-out-endpoint)
  fi
  if [[ "${KZF_QUEUE_LINE_DOMAIN:-}" == *.vsip.eu ]]; then
    endpoints+=(kienzlefon-direct-queue-endpoint)
  fi
  if [[ "${KZF_RED_LINE_DOMAIN:-}" == *.vsip.eu ]]; then
    endpoints+=(kienzlefon-direct-red-endpoint)
  fi
  "${VENV}/bin/python" - "$CONFIG_FILE" "${endpoints[@]}" <<'PY'
import sys
from pathlib import Path
from kienzlefon.migration import set_provider_target_defaults

set_provider_target_defaults(Path(sys.argv[1]), sys.argv[2:])
PY
}

configure_additional_extensions(){
  local configure="" count="0" red
  red="$(${VENV}/bin/python -c 'import sys,tomllib; print(tomllib.load(open(sys.argv[1],"rb"))["ivr"]["rote_nebenstelle"])' "$CONFIG_FILE")"
  ask_yes_no configure "Zusaetzliche interne Nebenstellen ausserhalb der Queue konfigurieren?" "n"
  [[ "$configure" == "y" ]] || return 0
  ask_value count "Anzahl zusaetzlicher Nebenstellen direkt nach ${red}" "0"
  [[ "$count" =~ ^[0-9]+$ ]] || die "Die Anzahl zusaetzlicher Nebenstellen ist ungueltig."
  export CONFIG_FILE KZF_EXTRA_COUNT="$count"
  "${VENV}/bin/python" - <<'PY'
# kienzlefon installer extension updater
# Version: 1.8
# Changelog:
# - 1.8: Zusatznebenstellen unveraendert in den 1.8-Installer uebernommen.
# - 1.7.1: Zusatznebenstellen unveraendert in den 1.7.1-Installer uebernommen.
# - 1.7: Zusatznebenstellen fuer die Auswahl der Sonderqueue bereitgestellt.
# - 1.6.2: Zusatznebenstellen unveraendert in den 1.6.2-Installer uebernommen.
# - 1.6.1: Zusatznebenstellen unveraendert in den 1.6.1-Installer uebernommen.
# - 1.6: Zusatznebenstellen unveraendert in den 1.6-Installer uebernommen.
# - 1.5: Zusatznebenstellen unveraendert in den 1.5-Installer uebernommen.
# - 1.4: Zusatznebenstellen unveraendert in den 1.4-Installer uebernommen.
# - 1.3: Zusatznebenstellen atomar aktualisiert und vorhandene Passwoerter bewahrt.
import json
import os
import re
import secrets
import tomllib
from pathlib import Path

target = Path(os.environ["CONFIG_FILE"])
with target.open("rb") as handle:
    raw = tomllib.load(handle)
red = int(raw["ivr"]["rote_nebenstelle"])
count = int(os.environ["KZF_EXTRA_COUNT"])
extensions = [str(red + offset) for offset in range(1, count + 1)]
if "777" in extensions:
    raise SystemExit("ERROR: Zusatznebenstellen duerfen die feste Ansagen-Nebenstelle 777 nicht belegen")
old = dict(zip(
    raw["zusaetzliche_nebenstellen"].get("nebenstellen", []),
    raw["zusaetzliche_nebenstellen"].get("passwoerter", []),
))
passwords = [old.get(extension) or secrets.token_urlsafe(24) for extension in extensions]
text = target.read_text(encoding="utf-8")

def replace(key, value):
    global text
    lines = text.splitlines()
    in_section = False
    for index, line in enumerate(lines):
        if line == "[zusaetzliche_nebenstellen]":
            in_section = True
            continue
        if in_section and line.startswith("["):
            break
        if in_section and re.match(rf"^{re.escape(key)}\s*=", line):
            lines[index] = f"{key} = {json.dumps(value)}"
            text = "\n".join(lines) + "\n"
            return
    raise SystemExit(f"ERROR: TOML-Feld fehlt: {key}")

replace("nebenstellen", extensions)
replace("passwoerter", passwords)
temporary = target.with_name(f".{target.name}.tmp.{os.getpid()}")
temporary.write_text(text, encoding="utf-8")
os.chmod(temporary, 0o640)
os.replace(temporary, target)
PY
}

configure_special_queue(){
  local preset_red="${1-}" red_enabled="" default_red="j"
  local known="" current="" selected="" use_additional="" default_additional="n"

  printf '\nIm Rufweg ROT klingelt zuerst das separate rote Telefon, sofern eingerichtet.\n'
  printf 'Ist es besetzt, nicht erreichbar oder nicht angenommen, klingelt die Rufgruppe ROT gemeinsam.\n'
  printf 'Ohne separates rotes Telefon beginnt der Gruppenruf sofort. Bei aktiver Rufgruppensteuerung\n'
  printf 'gelten die ROT-Mitgliedschaften aus der Administration.\n'
  if [[ -n "$preset_red" ]]; then
    red_enabled="$preset_red"
  else
    default_red="$(${VENV}/bin/python -c \
      'import sys,tomllib; print("j" if tomllib.load(open(sys.argv[1],"rb"))["ivr"].get("rotes_telefon_aktiv", True) else "n")' \
      "$CONFIG_FILE")"
    ask_yes_no red_enabled \
      "Wird ein rotes Telefon verwendet? Ohne rotes Telefon klingelt die Rufgruppe ROT sofort." \
      "$default_red"
  fi

  known="$(${VENV}/bin/python -c \
    'import sys,tomllib; print(",".join(tomllib.load(open(sys.argv[1],"rb"))["zusaetzliche_nebenstellen"]["nebenstellen"]))' \
    "$CONFIG_FILE")"
  current="$(${VENV}/bin/python -c \
    'import sys,tomllib; d=tomllib.load(open(sys.argv[1],"rb")); known=set(d["zusaetzliche_nebenstellen"]["nebenstellen"]); print(",".join(v for v in d["sonderqueue"].get("zusaetzliche_nebenstellen", []) if v in known))' \
    "$CONFIG_FILE")"
  if [[ -n "$known" ]]; then
    printf 'Verfuegbare zusaetzliche Nebenstellen: %s\n' "$known"
    [[ -z "$current" ]] || default_additional="j"
    ask_yes_no use_additional \
      "Sollen zusaetzliche Nebenstellen in der Sonderqueue mitklingeln?" \
      "$default_additional"
    if [[ "$use_additional" == "y" ]]; then
      ask_value selected \
        "Welche zusaetzlichen Nebenstellen sollen mitklingeln (kommagetrennt)" \
        "${current:-$known}"
    fi
  else
    printf 'Es sind keine zusaetzlichen Nebenstellen konfiguriert.\n'
  fi

  export CONFIG_FILE KZF_RED_ENABLED="$red_enabled" KZF_SPECIAL_MEMBERS="$selected"
  "${VENV}/bin/python" - <<'PY'
# kienzlefon installer special queue updater
# Version: 1.8
# Changelog:
# - 1.8: Sonderqueue-Auswahl unveraendert in den 1.8-Installer uebernommen.
# - 1.7.1: Sonderqueue-Auswahl unveraendert in den 1.7.1-Installer uebernommen.
# - 1.7: Rotes Telefon und zusaetzliche Sonderqueue-Mitglieder atomar aktualisiert.
import json
import os
import re
import tomllib
from pathlib import Path

target = Path(os.environ["CONFIG_FILE"])
with target.open("rb") as handle:
    raw = tomllib.load(handle)
known = [str(value) for value in raw["zusaetzliche_nebenstellen"]["nebenstellen"]]
selected = [
    value.strip()
    for value in os.environ.get("KZF_SPECIAL_MEMBERS", "").split(",")
    if value.strip()
]
if len(selected) != len(set(selected)):
    raise SystemExit("ERROR: Nebenstellen der Sonderqueue duerfen nicht doppelt vorkommen")
unknown = [value for value in selected if value not in known]
if unknown:
    raise SystemExit(
        "ERROR: Unbekannte zusaetzliche Nebenstellen fuer die Sonderqueue: "
        + ", ".join(unknown)
    )
text = target.read_text(encoding="utf-8")

def replace(section, key, value):
    global text
    rendered = "true" if value is True else "false" if value is False else json.dumps(value)
    lines = text.splitlines()
    in_section = False
    for index, line in enumerate(lines):
        if line == f"[{section}]":
            in_section = True
            continue
        if in_section and line.startswith("["):
            break
        if in_section and re.match(rf"^{re.escape(key)}\s*=", line):
            lines[index] = f"{key} = {rendered}"
            text = "\n".join(lines) + "\n"
            return
    raise SystemExit(f"ERROR: TOML-Feld fehlt: [{section}].{key}")

replace("ivr", "rotes_telefon_aktiv", os.environ["KZF_RED_ENABLED"] == "y")
replace("sonderqueue", "zusaetzliche_nebenstellen", selected)
temporary = target.with_name(f".{target.name}.tmp.{os.getpid()}")
temporary.write_text(text, encoding="utf-8")
os.chmod(temporary, 0o640)
os.replace(temporary, target)
PY
}

migrate_version_1_8(){
  local area="" number=""
  if ! "${VENV}/bin/python" -c 'import sys,tomllib; d=tomllib.load(open(sys.argv[1],"rb")); raise SystemExit(0 if "wahlregeln" in d else 1)' "$CONFIG_FILE"; then
    while true; do
      ask_value area "Ortsvorwahl der Praxis mit fuehrender Null" ""
      [[ "$area" =~ ^0[1-9][0-9]+$ ]] && break
      printf 'Bitte die Ortsvorwahl nur mit Ziffern und fuehrender Null eingeben.\n'
    done
    while true; do
      ask_value number "Lokale Praxisrufnummer ohne Vorwahl" ""
      [[ "$number" =~ ^[0-9]+$ ]] && break
      printf 'Bitte die Praxisrufnummer nur mit Ziffern eingeben.\n'
    done
  fi
  local arguments=(--config "$CONFIG_FILE" --template "$SOURCE_TARGET/config/kienzlefon.toml.example")
  [[ -z "$area" ]] || arguments+=(--area-code "$area")
  [[ -z "$number" ]] || arguments+=(--practice-number "$number")
  "${VENV}/bin/kienzlefon-migration" "${arguments[@]}"
}

configure_ai_integration(){
  local current_enabled="n" current_mode="local" current_ip="127.0.0.1"
  local current_port="8190" current_count="0" enabled="" count="" mode_choice="1"
  local listener_mode="local" listener_ip="127.0.0.1" listener_port="8190"
  local reduce=""

  mapfile -t ai_current < <("${VENV}/bin/python" - "$CONFIG_FILE" <<'PY'
import sys, tomllib
with open(sys.argv[1], "rb") as handle:
    section = tomllib.load(handle).get("ki_integration", {})
print("y" if section.get("aktiv", False) else "n")
print(section.get("listener_bindung", "local"))
print(section.get("listener_ip", "127.0.0.1"))
print(section.get("listener_port", 8190))
print(section.get("anzahl_nebenstellen", 0))
PY
  )
  current_enabled="${ai_current[0]:-n}"
  current_mode="${ai_current[1]:-local}"
  current_ip="${ai_current[2]:-127.0.0.1}"
  current_port="${ai_current[3]:-8190}"
  current_count="${ai_current[4]:-0}"

  printf '\nDer KI-Rechner meldet freie und nicht freie Slots aktiv an dieses Kienzlefon.\n'
  printf 'Ohne aktuelle Freimeldung und gueltige Lease wird kein Anruf an die KI geleitet.\n'
  ask_yes_no enabled "Soll Kienzlefon AI angebunden werden?" \
    "$([[ "$current_enabled" == "y" ]] && printf 'j' || printf 'n')"

  if [[ "$enabled" == "y" ]]; then
    ask_value count "Anzahl der anzulegenden KI-Nebenstellen" \
      "$([[ "$current_count" -gt 0 ]] && printf '%s' "$current_count" || printf '3')"
    [[ "$count" =~ ^[0-9]+$ ]] && (( count >= 1 && count <= 90 )) \
      || die "Es muessen zwischen 1 und 90 KI-Nebenstellen angelegt werden."
    if (( count < current_count )); then
      ask_yes_no reduce \
        "KI-Nebenstellen wirklich von ${current_count} auf ${count} reduzieren?" "n"
      [[ "$reduce" == "y" ]] || count="$current_count"
    fi

    printf '\nBindung des Admission-Listeners auf dem Haupt-Kienzlefon:\n'
    printf '  1) Lokal auf 127.0.0.1 (KI spaeter auf derselben Maschine)\n'
    printf '  2) Konkrete WireGuard-IP\n'
    printf '  3) Konkrete LAN-IP\n'
    case "$current_mode" in wireguard) mode_choice="2" ;; lan) mode_choice="3" ;; *) mode_choice="1" ;; esac
    while true; do
      ask_value mode_choice "Bindungsart (1 bis 3)" "$mode_choice"
      case "$mode_choice" in
        1) listener_mode="local"; listener_ip="127.0.0.1"; break ;;
        2) listener_mode="wireguard"; ask_value listener_ip "WireGuard-IP dieses Kienzlefons" "$current_ip"; break ;;
        3) listener_mode="lan"; ask_value listener_ip "LAN-IP dieses Kienzlefons" "$current_ip"; break ;;
        *) printf 'Bitte 1, 2 oder 3 eingeben.\n' ;;
      esac
    done
    ask_value listener_port "TCP-Port des Admission-Listeners" "$current_port"
    [[ "$listener_port" =~ ^[0-9]+$ ]] \
      && (( listener_port >= 1 && listener_port <= 65535 )) \
      || die "Der Admission-Port muss zwischen 1 und 65535 liegen."

    "${VENV}/bin/python" - "$listener_mode" "$listener_ip" <<'PY'
import ipaddress
import json
import subprocess
import sys

mode, raw = sys.argv[1:]
try:
    address = ipaddress.ip_address(raw)
except ValueError as exc:
    raise SystemExit(f"ERROR: Ungueltige Listener-IP: {raw}") from exc
if address.is_unspecified or address.is_multicast:
    raise SystemExit("ERROR: Wildcard- und Multicast-Bindungen sind nicht erlaubt.")
if mode == "local" and not address.is_loopback:
    raise SystemExit("ERROR: Lokale Bindung erfordert eine Loopback-IP.")
if mode != "local" and address.is_loopback:
    raise SystemExit("ERROR: WireGuard-/LAN-Bindung darf keine Loopback-IP verwenden.")
interfaces = json.loads(subprocess.check_output(["ip", "-j", "address", "show"], text=True))
matches = [
    item.get("ifname", "")
    for item in interfaces
    for info in item.get("addr_info", [])
    if info.get("local") == str(address)
]
if not matches:
    raise SystemExit(f"ERROR: Listener-IP {address} ist auf diesem Rechner nicht konfiguriert.")
if mode == "wireguard" and not any(name.startswith("wg") for name in matches):
    raise SystemExit(f"ERROR: {address} gehoert zu keiner erkennbaren WireGuard-Schnittstelle.")
PY
  else
    count="0"
    listener_mode="local"
    listener_ip="127.0.0.1"
    listener_port="$current_port"
  fi

  export CONFIG_FILE KZF_AI_ENABLED="$enabled" KZF_AI_COUNT="$count"
  export KZF_AI_LISTENER_MODE="$listener_mode" KZF_AI_LISTENER_IP="$listener_ip"
  export KZF_AI_LISTENER_PORT="$listener_port"
  "${VENV}/bin/python" - <<'PY'
# kienzlefon installer AI config updater
# Version: 1.0
import json
import os
import re
import secrets
import tomllib
from pathlib import Path

target = Path(os.environ["CONFIG_FILE"])
text = target.read_text(encoding="utf-8")
with target.open("rb") as handle:
    current = tomllib.load(handle).get("ki_integration", {})

enabled = os.environ["KZF_AI_ENABLED"] == "y"
count = int(os.environ["KZF_AI_COUNT"])
passwords = [str(value) for value in current.get("sip_passwoerter", [])][:count]
while len(passwords) < count:
    passwords.append(secrets.token_urlsafe(32))

def literal(value):
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    return json.dumps(value, ensure_ascii=False)

def replace(key, value):
    global text
    pattern = re.compile(
        rf"(^\[ki_integration\]\n(?:(?!^\[).)*?^{re.escape(key)}\s*=\s*)[^\n]*$",
        re.M | re.S,
    )
    text, changed = pattern.subn(rf"\g<1>{literal(value)}", text, count=1)
    if changed != 1:
        raise SystemExit(f"ERROR: [ki_integration].{key} fehlt")

replace("aktiv", enabled)
replace("listener_bindung", os.environ["KZF_AI_LISTENER_MODE"])
replace("listener_ip", os.environ["KZF_AI_LISTENER_IP"])
replace("listener_port", int(os.environ["KZF_AI_LISTENER_PORT"]))
replace("anzahl_nebenstellen", count)
replace("sip_passwoerter", passwords)

temporary = target.with_name(f".{target.name}.tmp.{os.getpid()}")
temporary.write_text(text, encoding="utf-8")
os.chmod(temporary, 0o640)
os.replace(temporary, target)
PY
}

read_main_outbound(){
  if [[ "${KFX_PHONE_SEPARATE_OUTBOUND:-n}" == "y" ]]; then
    KZF_MAIN_ENDPOINT="kfx-phone-out-endpoint"
    KZF_MAIN_NUMBER="${KFX_PHONE_OUT_SIP_NUMBER:-}"
  else
    KZF_MAIN_ENDPOINT="kfx-phone-in-endpoint"
    KZF_MAIN_NUMBER="${KFX_PHONE_IN_SIP_NUMBER:-}"
  fi
  [[ -n "$KZF_MAIN_NUMBER" ]] || die "Kienzlefax-Hauptausgangsnummer fehlt."
  export KZF_MAIN_ENDPOINT KZF_MAIN_NUMBER
}

collect_configuration(){
  collect_base_configuration
  sep "Eingangsrufnummern und Nebenstellen"
  "${VENV}/bin/python" -m kienzlefon.installer_directory --config "$CONFIG_FILE" --env "$KFX_ENV"
}

collect_base_configuration(){
  local reuse="" reconfigure_times="" suggested_red
  if [[ -r "$CONFIG_FILE" ]]; then
    migrate_version_1_8
    ask_yes_no reuse "Vorhandene Kienzlefon-Konfiguration unveraendert wiederverwenden?" "j"
    if [[ "$reuse" == "y" ]]; then
      collect_tts_configuration
      update_existing_tts
      collect_whisper_models
      collect_commander_configuration
      update_existing_whisper_models
      ask_yes_no reconfigure_times "Zeitprofile jetzt neu konfigurieren?" "n"
      if [[ "$reconfigure_times" == "y" ]]; then
        collect_time_configuration
        update_existing_times
      else
        update_existing_times repair
      fi
      if ! grep -Fxq '[telefonie]' "$CONFIG_FILE"; then
        configure_additional_extensions
        configure_special_queue
      fi
      read_main_outbound
      configure_provider_target_formats
      collect_delivery_configuration
      update_existing_delivery
      collect_statistics_configuration
      "${VENV}/bin/kienzlefon-migration" --config "$CONFIG_FILE" \
        --template "$SOURCE_TARGET/config/kienzlefon.toml.example" \
        --statistics-pbx-id "$KZF_STATISTICS_PBX_ID"
      configure_demo_anonymization
      configure_ai_integration
      return
    fi
  fi

  local previous_name="Praxisname"
  if [[ -r "$CONFIG_FILE" ]]; then
    previous_name="$("${VENV}/bin/python" -c 'import sys,tomllib; print(tomllib.load(open(sys.argv[1],"rb"))["praxis"]["name"])' "$CONFIG_FILE")"
  fi
  ask_value KZF_PRACTICE_NAME "Praxisname fuer die Ansagen" "$previous_name"
  if [[ -n "${KZF_PRAXIS:-}" ]]; then
    KZF_CHANNEL="$KZF_PRAXIS"
    KZF_OUTPUT_DIR="/srv/telepraxis/${KZF_CHANNEL}/inbox"
  else
    while true; do
      ask_value KZF_CHANNEL "Telepraxis-Kanal/SSH-Benutzer" "dahl"
      [[ "$KZF_CHANNEL" =~ ^[a-z][a-z0-9-]{0,28}$ && ! "$KZF_CHANNEL" =~ ^(root|www-data|state)$ ]] && break
      printf 'Ungueltige Praxiskennung.\n'
    done
    ask_value KZF_OUTPUT_DIR "Telepraxis-Ausgabeverzeichnis" "/srv/telepraxis/${KZF_CHANNEL}/inbox"
  fi
  collect_delivery_configuration
  collect_statistics_configuration
  collect_tts_configuration
  ask_value KZF_ANNOUNCEMENT_PAUSE_MS "Pause zwischen IVR-Ansagen in Millisekunden" "700"
  [[ "$KZF_ANNOUNCEMENT_PAUSE_MS" =~ ^[0-9]+$ ]] \
    || die "Die IVR-Ansagepause muss eine nichtnegative ganze Zahl sein."
  (( KZF_ANNOUNCEMENT_PAUSE_MS <= 10000 )) \
    || die "Die IVR-Ansagepause darf hoechstens 10000 Millisekunden betragen."
  ask_value KZF_CPU_THREADS "Whisper CPU-Threads (0=automatisch)" "0"
  collect_whisper_models
  collect_commander_configuration
  while true; do
    ask_value KZF_AREA_CODE "Ortsvorwahl der Praxis mit fuehrender Null" ""
    [[ "$KZF_AREA_CODE" =~ ^0[1-9][0-9]+$ ]] && break
    printf 'Bitte die Ortsvorwahl nur mit Ziffern und fuehrender Null eingeben.\n'
  done
  while true; do
    ask_value KZF_PRACTICE_NUMBER "Lokale Praxisrufnummer ohne Vorwahl" ""
    [[ "$KZF_PRACTICE_NUMBER" =~ ^[0-9]+$ ]] && break
    printf 'Bitte die Praxisrufnummer nur mit Ziffern eingeben.\n'
  done

  suggested_red=$((${KFX_PHONE_FIRST_EXTENSION:-201} + ${KFX_PHONE_COUNT:-1}))
  ask_yes_no KZF_RED_ENABLED \
    "Wird ein rotes Telefon verwendet? Ohne rotes Telefon klingelt die Rufgruppe ROT sofort." \
    "j"
  KZF_RED_EXTENSION="$suggested_red"
  KZF_RED_RING_SECONDS="20"
  if [[ "$KZF_RED_ENABLED" == "y" ]]; then
    ask_value KZF_RED_EXTENSION "Nebenstelle fuer das rote Telefon" "$suggested_red"
    [[ "$KZF_RED_EXTENSION" =~ ^[1-9][0-9]+$ ]] || die "Rote Nebenstelle ist ungueltig."
    ask_value KZF_RED_RING_SECONDS "Klingeldauer des roten Telefons in Sekunden" "20"
    [[ "$KZF_RED_RING_SECONDS" =~ ^[1-9][0-9]*$ ]] \
      || die "Die Klingeldauer des roten Telefons muss mindestens 1 Sekunde betragen."
  fi
  ask_value KZF_RED_PRIORITY "Prioritaet der Sonderqueue" "100"
  [[ "$KZF_RED_PRIORITY" =~ ^[1-9][0-9]*$ ]] \
    || die "Die Prioritaet der Sonderqueue muss positiv sein."
  (( KZF_RED_PRIORITY > 10 )) \
    || die "Die Prioritaet der Sonderqueue muss groesser als 10 sein."
  KZF_RED_PASSWORD="$(openssl rand -base64 24 | tr -d '\n')"

  collect_time_configuration

  # V3 collects every additional number in a single loop after base configuration.
  read_main_outbound
  KZF_OUT_COUNTS="${KFX_PHONE_OUT_COUNTS_PROVIDER_LIMIT:-y}"
  KZF_FIRST_EXTENSION="${KFX_PHONE_FIRST_EXTENSION:-201}"
  KZF_EXTENSION_COUNT="${KFX_PHONE_COUNT:-1}"

  export KZF_PRACTICE_NAME KZF_CHANNEL KZF_OUTPUT_DIR KZF_TTS_ENGINE KZF_TTS_VOICE GOOGLE_CONFIG
  export KZF_QWEN_VOICE KZF_TTS_LENGTH_SCALE KZF_TTS_SENTENCE_SILENCE
  export KZF_ANNOUNCEMENT_PAUSE_MS KZF_CPU_THREADS
  export KZF_MODEL_STANDARD KZF_MODEL_NAMES KZF_MODEL_MEDICATIONS
  export KZF_RED_ENABLED KZF_RED_EXTENSION KZF_RED_RING_SECONDS KZF_RED_PRIORITY KZF_RED_PASSWORD
  export KZF_MAIN_ENDPOINT KZF_MAIN_NUMBER KZF_OUT_COUNTS
  export KZF_FIRST_EXTENSION KZF_EXTENSION_COUNT CONFIG_FILE PUBLIC_KEY_FILE SOURCE_TARGET
  export KZF_AREA_CODE KZF_PRACTICE_NUMBER KZF_DEMO_MODE KZF_DEMO_ANONYMIZE

  install -d -m 0755 "$CONFIG_DIR"
  "${VENV}/bin/python" - <<'PY'
# kienzlefon installer config writer
# Version: 2.0
# Changelog:
# - 2.0: TTS-Engine und globalen Qwen-Sprecher sicher in TOML geschrieben.
# - 1.9.3: Konfigurationsschreiber unveraendert fuer Kienzlefon 1.9.3 uebernommen.
# - 1.9.2: Konfigurationsschreiber unveraendert fuer Kienzlefon 1.9.2 uebernommen.
# - 1.9.1: Konfigurationsschreiber unveraendert fuer Kienzlefon 1.9.1 uebernommen.
# - 1.9: Optionale Demo-Anonymisierung sicher in die TOML-Konfiguration geschrieben.
# - 1.8: Demo-Ausgabemodus und optional leeren Public-Key-Pfad sicher geschrieben.
# - 1.7.1: Konfigurationsschreiber fuer Kienzlefon 1.7.1 aktualisiert.
# - 1.7: Nutzung des roten Telefons sicher in TOML geschrieben.
# - 1.6.2: Konfigurationsschreiber unveraendert fuer Patchrelease uebernommen.
# - 1.6.1: Konfigurationsschreiber unveraendert fuer Patchrelease uebernommen.
# - 1.6: Drei Whisper-Modellzuordnungen sicher in TOML geschrieben.
# - 1.5: Neue Audioziele aus der 1.5-Vorlage uebernommen.
# - 1.4: PIN-Felder aus der geschriebenen TOML-Konfiguration entfernt.
# - 1.3: Ansagen-IVR- und Wahlregelwerte sicher in TOML geschrieben.
# - 1.2: Geschriebene Zeitprofile werden aus TOML zurueckgelesen und verglichen.
# - 1.1: Neue TTS-, IVR- und Notfallparameter sicher in TOML geschrieben.
# - 1.0: Erstfassung der sicheren TOML-Erzeugung.
import json
import os
import re
import tomllib
from pathlib import Path

template = Path(os.environ["SOURCE_TARGET"]) / "config/kienzlefon.toml.example"
from kienzlefon.config import WEEKDAYS, parse_schedule_input

target = Path(os.environ["CONFIG_FILE"])
# Migration has filled missing fields before any reconfiguration. Preserve
# settings owned by the admin UI and by the middleware and web installers.
base = target if target.exists() else template
text = base.read_text(encoding="utf-8")

def toml(value):
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    return json.dumps(value, ensure_ascii=False)

def set_value(section, key, value):
    global text
    lines = text.splitlines()
    in_section = False
    for index, line in enumerate(lines):
        if line == f"[{section}]":
            in_section = True
            continue
        if in_section and line.startswith("["):
            break
        if in_section and re.match(rf"^{re.escape(key)}\s*=", line):
            lines[index] = f"{key} = {toml(value)}"
            text = "\n".join(lines) + "\n"
            return
    raise SystemExit(f"ERROR: TOML-Feld nicht gefunden: [{section}].{key}")

def schedule(prefix):
    return {
        day: parse_schedule_input(os.environ[f"{prefix}_{day.upper()}"], f"{prefix} {day}")
        for day in WEEKDAYS
    }

set_value("praxis", "name", os.environ["KZF_PRACTICE_NAME"])
set_value("ivr", "rotes_telefon_aktiv", os.environ["KZF_RED_ENABLED"] == "y")
set_value("ivr", "rote_nebenstelle", os.environ["KZF_RED_EXTENSION"])
set_value("ivr", "ansage_pause_ms", int(os.environ["KZF_ANNOUNCEMENT_PAUSE_MS"]))
set_value(
    "ivr",
    "rotes_telefon_klingeldauer_sekunden",
    int(os.environ["KZF_RED_RING_SECONDS"]),
)
set_value("ivr", "rotes_telefon_queue_prioritaet", int(os.environ["KZF_RED_PRIORITY"]))
set_value("sonderqueue", "gewicht", int(os.environ["KZF_RED_PRIORITY"]))
set_value("whisper", "cpu_threads", int(os.environ["KZF_CPU_THREADS"]))
set_value("whisper", "modell_standard", os.environ["KZF_MODEL_STANDARD"])
set_value("whisper", "modell_namen", os.environ["KZF_MODEL_NAMES"])
set_value("whisper", "modell_medikamente", os.environ["KZF_MODEL_MEDICATIONS"])
set_value("whisper", "commander_ip", os.environ.get("KZF_COMMANDER_IP", ""))
set_value("whisper", "commander_aktiv", os.environ.get("KZF_COMMANDER_ENABLED", "true") == "true")
set_value("telepraxis", "kanal", os.environ["KZF_CHANNEL"])
set_value("telepraxis", "ausgabeverzeichnis", os.environ["KZF_OUTPUT_DIR"])
demo_mode = os.environ["KZF_DEMO_MODE"] == "y"
set_value("telepraxis", "demo", demo_mode)
set_value("telepraxis", "audio_beilegen", os.environ.get("KZF_ATTACH_AUDIO") == "y")
set_value("anrufstatistik", "pbx_id", os.environ.get("KZF_STATISTICS_PBX_ID", ""))
set_value(
    "telepraxis",
    "anrufernummern_anonymisieren",
    demo_mode and os.environ["KZF_DEMO_ANONYMIZE"] == "y",
)
set_value("telepraxis", "public_key", "" if demo_mode else os.environ.get("KZF_DELIVERY_PUBLIC_KEY", os.environ["PUBLIC_KEY_FILE"]))
set_value("tts", "engine", os.environ["KZF_TTS_ENGINE"])
if os.environ["KZF_TTS_ENGINE"] == "google":
    set_value("tts", "google_konfig", os.environ["GOOGLE_CONFIG"])
set_value("tts", "stimme", os.environ["KZF_TTS_VOICE"])
set_value("tts", "qwen_stimme", os.environ["KZF_QWEN_VOICE"])
set_value("tts", "length_scale", float(os.environ["KZF_TTS_LENGTH_SCALE"]))
set_value("tts", "sentence_silence", float(os.environ["KZF_TTS_SENTENCE_SILENCE"]))
red_password = tomllib.loads(text)["asterisk"]["rotes_telefon_passwort"]
if not red_password or red_password == "CHANGE_ME_RED_PHONE_SECRET":
    set_value("asterisk", "rotes_telefon_passwort", os.environ["KZF_RED_PASSWORD"])
set_value("asterisk", "hauptausgang_endpoint", os.environ["KZF_MAIN_ENDPOINT"])
set_value("asterisk", "hauptausgang_nummer", os.environ["KZF_MAIN_NUMBER"])
set_value("asterisk", "ausgehend_zaehlt_kanalgrenze", os.environ["KZF_OUT_COUNTS"] == "y")
set_value("asterisk", "erste_queue_nebenstelle", int(os.environ["KZF_FIRST_EXTENSION"]))
set_value("asterisk", "queue_nebenstellen_anzahl", int(os.environ["KZF_EXTENSION_COUNT"]))
set_value("wahlregeln", "ortsvorwahl", os.environ.get("KZF_AREA_CODE", "02331"))
set_value("wahlregeln", "praxisrufnummer", os.environ.get("KZF_PRACTICE_NUMBER", "123456"))

for section, prefix in (
    ("oeffnungszeiten", "KZF_OPEN"),
    ("telefonzeiten", "KZF_PHONE"),
    ("apothekenzeiten", "KZF_PHARMACY"),
    ("fachstellenzeiten", "KZF_SPECIALIST"),
):
    for key, value in schedule(prefix).items():
        set_value(section, key, value)

temporary = target.with_name(f".{target.name}.tmp.{os.getpid()}")
temporary.write_text(text, encoding="utf-8")
os.chmod(temporary, 0o640)
os.replace(temporary, target)

with target.open("rb") as handle:
    stored = tomllib.load(handle)
for section, prefix in (
    ("oeffnungszeiten", "KZF_OPEN"),
    ("telefonzeiten", "KZF_PHONE"),
    ("apothekenzeiten", "KZF_PHARMACY"),
    ("fachstellenzeiten", "KZF_SPECIALIST"),
):
    expected = schedule(prefix)
    actual = {day: stored[section][day] for day in expected}
    if actual != expected:
        raise SystemExit(
            f"ERROR: Zeitprofil [{section}] wurde nicht korrekt in {target} gespeichert"
        )
PY
#  chown root:asterisk "$CONFIG_FILE"
  chown root:root "$CONFIG_FILE"
  chmod 0640 "$CONFIG_FILE"
  configure_additional_extensions
  configure_special_queue "$KZF_RED_ENABLED"
  configure_provider_target_formats
  configure_ai_integration
}

#prepare_directories(){
#  local output channel spool models voices uploads masters prompts
#  output="$(${VENV}/bin/python -c 'import sys,tomllib; print(tomllib.load(open(sys.argv[1],"rb"))["telepraxis"]["ausgabeverzeichnis"])' "$CONFIG_FILE")"
#  channel="$(${VENV}/bin/python -c 'import sys,tomllib; print(tomllib.load(open(sys.argv[1],"rb"))["telepraxis"]["kanal"])' "$CONFIG_FILE")"
#  spool="$(${VENV}/bin/python -c 'import sys,tomllib; print(tomllib.load(open(sys.argv[1],"rb"))["pfade"]["spool"])' "$CONFIG_FILE")"
#  models="$(${VENV}/bin/python -c 'import sys,tomllib; print(tomllib.load(open(sys.argv[1],"rb"))["whisper"]["modellverzeichnis"])' "$CONFIG_FILE")"
#  voices="$(${VENV}/bin/python -c 'import sys,tomllib; print(tomllib.load(open(sys.argv[1],"rb"))["tts"]["stimmenverzeichnis"])' "$CONFIG_FILE")"
#  uploads="$(${VENV}/bin/python -c 'import sys,tomllib; print(tomllib.load(open(sys.argv[1],"rb"))["tts"]["uploadverzeichnis"])' "$CONFIG_FILE")"
#  masters="$(${VENV}/bin/python -c 'import sys,tomllib; print(tomllib.load(open(sys.argv[1],"rb"))["pfade"]["ansagen_master"])' "$CONFIG_FILE")"
#  prompts="$(${VENV}/bin/python -c 'import sys,tomllib; print(tomllib.load(open(sys.argv[1],"rb"))["pfade"]["ansagen"])' "$CONFIG_FILE")"
#  install -d -o asterisk -g asterisk -m 2770 "$spool"
#  for state in recording queue processing ready error; do
#   install -d -o asterisk -g asterisk -m 2770 "${spool}/${state}"
#  done
#  install -d -o asterisk -g asterisk -m 0750 /var/lib/kienzlefon "$models" "$voices"
#  install -d -o root -g asterisk -m 2770 "$uploads"
#  install -d -o asterisk -g asterisk -m 0755 "$masters" "$prompts"
#  if [[ ! -d "$output" ]]; then
#    install -d -o asterisk -g asterisk -m 2770 "$output"
#  fi
#  setfacl -m u:asterisk:rwx "$output"
#  setfacl -m d:u:asterisk:rwx "$output"
#  if getent passwd "$channel" >/dev/null; then
#    setfacl -m "u:${channel}:rwx" "$output"
#    setfacl -m "d:u:${channel}:rwx" "$output"
#  fi
#  runuser -u asterisk -- test -w "$output" || die "Benutzer asterisk kann nicht nach ${output} schreiben."
#}



inbox_group() {
  local output="$1" output_gid group_record
  output_gid="$(stat -c '%g' -- "$output")" || die "Gruppe der Inbox $output konnte nicht ermittelt werden."
  group_record="$(getent group "$output_gid")" \
    || die "Gruppe ${output_gid} des Telepraxis-Ausgabeverzeichnisses ist nicht aufloesbar."
  printf '%s\n' "${group_record%%:*}"
}

check_inbox_write() {
  local output="$1" user="$2" group="${3-}"
  local identity=(-u "$user")
  [[ -z "$group" ]] || identity+=(-g "$group")
  runuser "${identity[@]}" -- python3 -I - "$output" <<'PY' || die "Inbox-Schreibprobe für ${user}${group:+:${group}} in ${output} fehlgeschlagen."
import os
import sys
import tempfile

try:
    with tempfile.NamedTemporaryFile(dir=sys.argv[1], prefix=".kienzlefon-schreibprobe-", suffix=".tmp") as probe:
        probe.write(b"1")
        probe.flush()
        os.fsync(probe.fileno())
except OSError as exc:
    sys.exit(f"Dateisystemfehler bei der Inbox-Schreibprobe: {exc}")
PY
}

prepare_directories() {
  local output channel spool models voices uploads masters prompts queue_digits
  local asterisk_user asterisk_group
  local state

  # Tatsächlichen Asterisk-Benutzer anhand des laufenden Prozesses ermitteln.
  # Auf deinem System ergibt das root:root.
  asterisk_user="$(
    ps -eo user=,comm= |
      awk '$2 == "asterisk" { print $1; exit }'
  )"
  asterisk_user="${asterisk_user:-root}"

  if ! getent passwd "$asterisk_user" >/dev/null 2>&1; then
    die "Ermittelter Asterisk-Benutzer '${asterisk_user}' existiert nicht."
  fi

  asterisk_group="$(id -gn "$asterisk_user")"

  output="$(
    "${VENV}/bin/python" -c \
      'import sys,tomllib; print(tomllib.load(open(sys.argv[1],"rb"))["telepraxis"]["ausgabeverzeichnis"])' \
      "$CONFIG_FILE"
  )"

  channel="$(
    "${VENV}/bin/python" -c \
      'import sys,tomllib; print(tomllib.load(open(sys.argv[1],"rb"))["telepraxis"]["kanal"])' \
      "$CONFIG_FILE"
  )"

  spool="$(
    "${VENV}/bin/python" -c \
      'import sys,tomllib; print(tomllib.load(open(sys.argv[1],"rb"))["pfade"]["spool"])' \
      "$CONFIG_FILE"
  )"

  models="$(
    "${VENV}/bin/python" -c \
      'import sys,tomllib; print(tomllib.load(open(sys.argv[1],"rb"))["whisper"]["modellverzeichnis"])' \
      "$CONFIG_FILE"
  )"

  voices="$(
    "${VENV}/bin/python" -c \
      'import sys,tomllib; print(tomllib.load(open(sys.argv[1],"rb"))["tts"]["stimmenverzeichnis"])' \
      "$CONFIG_FILE"
  )"

  uploads="$(
    "${VENV}/bin/python" -c \
      'import sys,tomllib; print(tomllib.load(open(sys.argv[1],"rb"))["tts"]["uploadverzeichnis"])' \
      "$CONFIG_FILE"
  )"

  masters="$(
    "${VENV}/bin/python" -c \
      'import sys,tomllib; print(tomllib.load(open(sys.argv[1],"rb"))["pfade"]["ansagen_master"])' \
      "$CONFIG_FILE"
  )"

  prompts="$(
    "${VENV}/bin/python" -c \
      'import sys,tomllib; print(tomllib.load(open(sys.argv[1],"rb"))["pfade"]["ansagen"])' \
      "$CONFIG_FILE"
  )"
  queue_digits="${prompts%/*}/de_kienzlefon/digits"

  install -d \
    -o "$asterisk_user" \
    -g "$asterisk_group" \
    -m 2770 \
    "$spool"

  for state in recording queue processing ready error; do
    install -d \
      -o "$asterisk_user" \
      -g "$asterisk_group" \
      -m 2770 \
      "${spool}/${state}"
  done

  install -d \
    -o "$asterisk_user" \
    -g "$asterisk_group" \
    -m 0750 \
    /var/lib/kienzlefon \
    "$models" \
    "$voices"

  install -d \
    -o root \
    -g root \
    -m 0700 \
    /var/lib/kienzlefon/ai-call-results

  install -d \
    -o root \
    -g "$asterisk_group" \
    -m 2770 \
    "$uploads" \
    "$uploads/kandidaten" \
    "$uploads/inaktiv"

  install -d \
    -o "$asterisk_user" \
    -g "$asterisk_group" \
    -m 0755 \
    "$masters" \
    "$prompts" \
    "$queue_digits"

  if [[ ! -d "$output" ]]; then
    install -d \
      -o "$asterisk_user" \
      -g "$asterisk_group" \
      -m 2770 \
      "$output"
  fi

  # Der Asterisk-Benutzer ist Eigentümer. Eine zusätzliche ACL für root
  # wäre auf deinem System redundant, schadet aber auch nicht. Daher nur
  # hinzufügen, wenn Asterisk nicht ohnehin als root läuft.
  if [[ "$asterisk_user" != "root" ]]; then
    setfacl -m "u:${asterisk_user}:rwx" "$output"
    setfacl -m "d:u:${asterisk_user}:rwx" "$output"
  fi

  if getent passwd "$channel" >/dev/null 2>&1; then
    setfacl -m "u:${channel}:rwx" "$output"
    setfacl -m "d:u:${channel}:rwx" "$output"
  else
    printf 'WARNUNG: Konfigurierter Kanal-Benutzer %q existiert nicht.\n' \
      "$channel" >&2
  fi

  local worker_group
  worker_group="$(inbox_group "$output")"
  check_inbox_write "$output" root "$worker_group"
  if [[ "$asterisk_user" != root ]]; then
    check_inbox_write "$output" "$asterisk_user"
  fi
}




install_systemd_unit(){
  local output spool output_group
  output="$(${VENV}/bin/python -c 'import sys,tomllib; print(tomllib.load(open(sys.argv[1],"rb"))["telepraxis"]["ausgabeverzeichnis"])' "$CONFIG_FILE")"
  spool="$(${VENV}/bin/python -c 'import sys,tomllib; print(tomllib.load(open(sys.argv[1],"rb"))["pfade"]["spool"])' "$CONFIG_FILE")"
  output_group="$(inbox_group "$output")"
  cat >/etc/systemd/system/kienzlefon-worker.service <<EOF
# kienzlefon-worker.service
# Version: 2.0
# Changelog:
# - 2.0: Diensteinheit fuer den Qwen3-TTS-Wartungsmodus aktualisiert.
# - 1.9.3: Diensteinheit fuer den Worker mit Leeranrufunterdrueckung aktualisiert.
# - 1.9.2: Diensteinheit unveraendert fuer Kienzlefon 1.9.2 uebernommen.
# - 1.9.1: Diensteinheit fuer den nach korrigierter Formatpruefung gestarteten Worker aktualisiert.
# - 1.9: Diensteinheit unveraendert fuer Kienzlefon 1.9 uebernommen.
# - 1.8.3: Diensteinheit fuer Kienzlefon 1.8.3 uebernommen.
# - 1.8.2: Diensteinheit fuer Kienzlefon 1.8.2 uebernommen.
# - 1.8.1: Primaergruppe aus dem Ausgabeverzeichnis und UMask 0007 gesetzt.
# - 1.8: Diensteinheit fuer Kienzlefon 1.8 aktualisiert.
# - 1.7.1: Diensteinheit fuer Kienzlefon 1.7.1 aktualisiert.
# - 1.7: Diensteinheit fuer Kienzlefon 1.7 aktualisiert.
# - 1.6.2: Diensteinheit fuer Kienzlefon 1.6.2 aktualisiert.
# - 1.6.1: Diensteinheit fuer Kienzlefon 1.6.1 aktualisiert.
# - 1.6: Diensteinheit fuer den Mehrmodell-Worker aktualisiert.
# - 1.5: Diensteinheit fuer Kienzlefon 1.5 aktualisiert.
# - 1.4: Diensteinheit fuer Kienzlefon 1.4 aktualisiert.
# - 1.3: Diensteinheit fuer Kienzlefon 1.3 aktualisiert.
# - 1.2: Diensteinheit fuer Kienzlefon 1.2 aktualisiert.
# - 1.1: Worker-Diensteinheit fuer Kienzlefon 1.1 aktualisiert.
# - 1.0: Dauerhafter CPU-Worker mit automatischem Wiederanlauf.

[Unit]
Description=Kienzlefon Whisper Worker
After=network-online.target asterisk.service
Wants=network-online.target
Requires=asterisk.service

[Service]
Type=simple
User=root
Group=${output_group}
UMask=0007
Environment=KIENZLEFON_CONFIG=${CONFIG_FILE}
ExecStart=${VENV}/bin/kienzlefon-worker --config ${CONFIG_FILE}
Restart=always
RestartSec=3
Nice=10
CPUWeight=20
NoNewPrivileges=true
PrivateTmp=true
ProtectHome=true
ProtectSystem=strict
ReadWritePaths=${spool} /run/kienzlefon ${output}
RuntimeDirectory=kienzlefon
RuntimeDirectoryMode=0750

[Install]
WantedBy=multi-user.target
EOF
  chmod 0644 /etc/systemd/system/kienzlefon-worker.service
  systemctl daemon-reload
  [[ "${KZF_UNIT_ONLY:-n}" == y ]] || systemctl enable kienzlefon-worker.service
}

install_admission_listener_unit(){
  local enabled bind_ip bind_port
  enabled="$(${VENV}/bin/python -c 'import sys,tomllib; print("y" if tomllib.load(open(sys.argv[1],"rb"))["ki_integration"]["aktiv"] else "n")' "$CONFIG_FILE")"
  if [[ "$enabled" != "y" ]]; then
    [[ "${KZF_UNIT_ONLY:-n}" != y ]] || return 0
    systemctl disable --now kienzlefon-admission-listener.service >/dev/null 2>&1 || true
    rm -f /etc/systemd/system/kienzlefon-admission-listener.service
    systemctl daemon-reload
    return 0
  fi
  bind_ip="$(${VENV}/bin/python -c 'import sys,tomllib; print(tomllib.load(open(sys.argv[1],"rb"))["ki_integration"]["listener_ip"])' "$CONFIG_FILE")"
  bind_port="$(${VENV}/bin/python -c 'import sys,tomllib; print(tomllib.load(open(sys.argv[1],"rb"))["ki_integration"]["listener_port"])' "$CONFIG_FILE")"
  cat >/etc/systemd/system/kienzlefon-admission-listener.service <<EOF
# kienzlefon-admission-listener.service
# Version: 1.1
# Changelog:
# - 1.1: Dauerhaften geschuetzten Call-Result-Speicher freigegeben.
[Unit]
Description=Kienzlefon AI Admission-Listener
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=root
Group=root
UMask=0077
Environment=PYTHONDONTWRITEBYTECODE=1
ExecStart=${VENV}/bin/kienzlefon-admission-listener --config ${CONFIG_FILE}
Restart=always
RestartSec=2
NoNewPrivileges=true
PrivateTmp=true
ProtectHome=true
ProtectSystem=strict
ReadWritePaths=/var/lib/kienzlefon/ai-call-results
RestrictAddressFamilies=AF_INET AF_INET6

[Install]
WantedBy=multi-user.target
EOF
  chmod 0644 /etc/systemd/system/kienzlefon-admission-listener.service
  systemctl daemon-reload
  [[ "${KZF_UNIT_ONLY:-n}" != y ]] || return 0
  systemctl enable kienzlefon-admission-listener.service
  systemctl restart kienzlefon-admission-listener.service
  systemctl is-active --quiet kienzlefon-admission-listener.service \
    || die "Admission-Listener konnte auf ${bind_ip}:${bind_port} nicht gestartet werden."
}

write_google_tts_configuration()(
  umask 077
  mkdir -p -- "$(dirname "$GOOGLE_CONFIG")"
  local temporary
  temporary="$(mktemp "${GOOGLE_CONFIG}.XXXXXX")"
  trap 'rm -f -- "$temporary"' EXIT
  {
    printf 'API_KEY=%s\nVOICE=%s\nLANG=%s\nRATE=%s\n' \
      "$KZF_GOOGLE_API_KEY" "$KZF_GOOGLE_VOICE" "$KZF_GOOGLE_LANG" "$KZF_GOOGLE_RATE"
    if [[ -n "${KZF_GOOGLE_ENDPOINT:-}" ]]; then
      printf 'ENDPOINT=%s\n' "$KZF_GOOGLE_ENDPOINT"
    fi
  } > "$temporary"
  chown root:root "$temporary"
  mv -f -- "$temporary" "$GOOGLE_CONFIG"
)

install_google_tts(){
  if [[ "${KZF_TTS_ENGINE:-}" != google ]]; then
    if [[ -x "$GOOGLE_GENERATOR" ]]; then
      install -m 0755 "${SOURCE_TARGET}/scripts/google-tts/kienzlefon-google-tts-generate" "$GOOGLE_GENERATOR"
    fi
    return 0
  fi
  [[ -n "$KZF_GOOGLE_API_KEY" ]] || die "Google-TTS ist gewaehlt, aber es liegt kein API-Schluessel vor."
  install -d -m 0755 "$(dirname "$GOOGLE_GENERATOR")"
  install -m 0755 "${SOURCE_TARGET}/scripts/google-tts/kienzlefon-google-tts-generate" "$GOOGLE_GENERATOR"
  write_google_tts_configuration
  [[ -x "$GOOGLE_GENERATOR" && -r "$GOOGLE_CONFIG" ]] \
    || die "Google-TTS konnte nicht eingerichtet werden."
  if [[ -r "$CONFIG_FILE" ]]; then
    "${VENV}/bin/python" - "$CONFIG_FILE" <<'PY_RATE'
import sys, tomllib
from pathlib import Path
from kienzlefon.migration import set_string
path = Path(sys.argv[1])
with path.open("rb") as handle:
    if tomllib.load(handle).get("tts", {}).get("google_sprechtempo", "") != "":
        set_string(path, "tts", "google_sprechtempo", "")
PY_RATE
  fi
  printf 'Google-TTS eingerichtet: Stimme %s, Tempo %s.\n' "$KZF_GOOGLE_VOICE" "$KZF_GOOGLE_RATE"
}

install_kokoro_tts(){
  local engine
  engine="$("${VENV}/bin/python" -c 'import sys,tomllib; print(tomllib.load(open(sys.argv[1],"rb"))["tts"].get("engine","kokoro"))' "$CONFIG_FILE")"
  [[ "$engine" == "kokoro" ]] || return 0
  apt-get -o DPkg::Lock::Timeout=300 install -y git espeak-ng libsndfile1
  "${VENV}/bin/python" "${SOURCE_TARGET}/scripts/kokoro/install.py" --config "$CONFIG_FILE"
}

install_models_and_prompts(){
  local voice voices engine prompt_arguments
  voice="$(${VENV}/bin/python -c 'import sys,tomllib; print(tomllib.load(open(sys.argv[1],"rb"))["tts"]["stimme"])' "$CONFIG_FILE")"
  voices="$(${VENV}/bin/python -c 'import sys,tomllib; print(tomllib.load(open(sys.argv[1],"rb"))["tts"]["stimmenverzeichnis"])' "$CONFIG_FILE")"
  engine="$(${VENV}/bin/python -c 'import sys,tomllib; print(tomllib.load(open(sys.argv[1],"rb"))["tts"].get("engine","kokoro"))' "$CONFIG_FILE")"
#  runuser -u asterisk -- "${VENV}/bin/python" -m piper.download_voices \
#    --data-dir "$voices" "$voice"
#  runuser -u asterisk -- "${VENV}/bin/kienzlefon-modell-laden" --config "$CONFIG_FILE"
#  runuser -u asterisk -- "${VENV}/bin/kienzlefon-ansagen" --config "$CONFIG_FILE" --all
  runuser -u root -- "${VENV}/bin/python" -m piper.download_voices \
    --data-dir "$voices" "$voice"
  runuser -u root -- "${VENV}/bin/kienzlefon-modell-laden" --config "$CONFIG_FILE"
  if [[ "$engine" == "qwen" ]]; then
    [[ -x "$QWEN_GENERATOR" ]] \
      || die "Qwen ist ausgewaehlt, aber der Generator fehlt: ${QWEN_GENERATOR}"
    qwen_generator_knows_worker \
      || die "Der Qwen-Generator darf den Kienzlefon-Worker nicht sicher verwalten."
  fi
  if [[ "$engine" == "google" ]]; then
    [[ -x "$GOOGLE_GENERATOR" && -r "$GOOGLE_CONFIG" ]] \
      || die "Google-TTS ist ausgewaehlt, aber Generator oder Konfiguration fehlt: ${GOOGLE_GENERATOR}, ${GOOGLE_CONFIG}"
  fi
  prompt_arguments=(--config "$CONFIG_FILE")
  [[ "$KZF_FORCE_PROMPTS" != "y" ]] || prompt_arguments+=(--all)
  runuser -u root -- "${VENV}/bin/kienzlefon-ansagen" "${prompt_arguments[@]}"
}

collect_regeneration_choice(){
  [[ "$EXISTING_INSTALL" == "y" ]] || return 0
  printf '\nOhne Vollerzeugung werden nur fehlende oder tatsaechlich geaenderte Ansagen aktualisiert.\n'
  printf 'Ein Wechsel von Erzeugungsmodell oder Stimme wird automatisch als Aenderung erkannt.\n'
  ask_yes_no KZF_FORCE_PROMPTS "Jetzt alle automatisch erzeugten Ansagen neu erzeugen?" "n"
  export KZF_FORCE_PROMPTS
}

install_control_unit(){
  cat >/etc/systemd/system/kienzlefon-control.service <<EOF
[Unit]
Description=Kienzlefon Anlagensteuerung und Live-Statistik
After=asterisk.service network-online.target
Wants=network-online.target

[Service]
Type=simple
User=root
UMask=0077
ExecStart=${VENV}/bin/kienzlefon-control --config ${CONFIG_FILE}
Restart=on-failure
RestartSec=2
StateDirectory=kienzlefon/control
StateDirectoryMode=0700
NoNewPrivileges=true
PrivateTmp=true
ProtectSystem=strict
ProtectHome=true
RestrictAddressFamilies=AF_UNIX AF_INET AF_INET6

[Install]
WantedBy=multi-user.target
EOF
  chmod 0644 /etc/systemd/system/kienzlefon-control.service
  systemctl daemon-reload
  [[ "${KZF_UNIT_ONLY:-n}" == y ]] || systemctl enable --now kienzlefon-control.service
}

configure_local_routing(){
  local enable identifier suggested
  if "${VENV}/bin/python" -c 'import sys,tomllib; sys.exit(not tomllib.load(open(sys.argv[1],"rb")).get("control_api",{}).get("enabled",False))' "$CONFIG_FILE"; then
    log "Vorhandene Rufgruppensteuerung wird weiterverwendet."
    return
  fi
  if [[ "$MIT_T2MED" != y ]]; then
    ask_yes_no enable "Lokale Verwaltung der Rufgruppen Normal und ROT im Admin-Menü einrichten?" "j"
    [[ "$enable" == "y" ]] || return 0
  fi
  identifier="${KZF_STATISTICS_PBX_ID:-}"
  if [[ ! "$identifier" =~ ^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$ ]]; then
    if [[ -n "$identifier" ]]; then
      log "Die bisherige Statistikkennung ist für die Rufgruppensteuerung ungültig. Die neue Kennung gilt auch für die Anrufstatistik."
    fi
    suggested="$(hostname -s | tr -cd 'A-Za-z0-9_-' | cut -c1-64)"
    while true; do
      ask_value identifier "Anlagenkennung für die lokale Rufgruppensteuerung" "${suggested:-praxis}"
      [[ "$identifier" =~ ^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$ ]] && break
      log "Bitte eine Anlagenkennung aus Buchstaben, Zahlen, Bindestrich und Unterstrich eingeben."
    done
  fi
  "${VENV}/bin/kienzlefon-control-setup" --config "$CONFIG_FILE" enable-local --pbx-id "$identifier"
  KZF_CONTROL_FIRST_ACTIVATION=y
}

configure_asterisk(){
  local red_enabled red_extension special_queue ai_enabled ai_count hold_installed control_enabled
  control_enabled="$(${VENV}/bin/python -c 'import sys,tomllib; print("y" if tomllib.load(open(sys.argv[1],"rb")).get("control_api",{}).get("enabled",False) else "n")' "$CONFIG_FILE")"
  if [[ "$control_enabled" == "y" ]]; then
    "${VENV}/bin/kienzlefon-control-setup" --config "$CONFIG_FILE" provision
    asterisk -rx "manager reload"
    "${VENV}/bin/kienzlefon-control-setup" --config "$CONFIG_FILE" preflight
  fi
  "${VENV}/bin/kienzlefon-asterisk" --config "$CONFIG_FILE"
  "${VENV}/bin/kienzlefon-control-setup" --config "$CONFIG_FILE" sync-names
  asterisk -rx "dialplan reload"
  asterisk -rx "module reload features"
  asterisk -rx "moh reload"
  "${VENV}/bin/kienzlefon-queue-setup" reload --config "$CONFIG_FILE"
  if [[ "$control_enabled" == "y" ]]; then
    if ! "${VENV}/bin/kienzlefon-control-setup" --config "$CONFIG_FILE" initialize; then
      if [[ "${KZF_CONTROL_FIRST_ACTIVATION:-n}" == y ]]; then
        log "Erstabgleich fehlgeschlagen. Die statische Queue-Besetzung wird wieder eingerichtet."
        "${VENV}/bin/python" -c 'import sys; from pathlib import Path; from kienzlefon.migration import set_boolean; set_boolean(Path(sys.argv[1]), "control_api", "enabled", False)' "$CONFIG_FILE"
        "${VENV}/bin/kienzlefon-asterisk" --config "$CONFIG_FILE"
        asterisk -rx "dialplan reload"
        "${VENV}/bin/kienzlefon-queue-setup" reload --config "$CONFIG_FILE"
        "${VENV}/bin/kienzlefon-queue-setup" verify --config "$CONFIG_FILE"
      fi
      die "Asterisk hat die Rufgruppen bei der Initialisierung nicht bestätigt."
    fi
    [[ "${KZF_UNIT_ONLY:-n}" == y ]] || install_control_unit
    [[ "${KZF_UNIT_ONLY:-n}" == y ]] || systemctl restart kienzlefon-control.service
  fi
  "${VENV}/bin/kienzlefon-queue-setup" verify --config "$CONFIG_FILE"
  "${VENV}/bin/kienzlefon-transfer-setup" verify --config "$CONFIG_FILE"
  asterisk_supports_format wav16 \
    || die "Asterisk stellt das erforderliche Aufnahmeformat wav16 nicht bereit."
  red_enabled="$(${VENV}/bin/python -c 'import sys,tomllib; print("y" if tomllib.load(open(sys.argv[1],"rb"))["ivr"]["rotes_telefon_aktiv"] else "n")' "$CONFIG_FILE")"
  red_extension="$(${VENV}/bin/python -c 'import sys,tomllib; print(tomllib.load(open(sys.argv[1],"rb"))["ivr"]["rote_nebenstelle"])' "$CONFIG_FILE")"
  special_queue="$(${VENV}/bin/python -c 'import sys,tomllib; print(tomllib.load(open(sys.argv[1],"rb"))["sonderqueue"]["name"])' "$CONFIG_FILE")"
  if [[ "$red_enabled" == "y" ]]; then
    asterisk -rx "pjsip show endpoint ${red_extension}"
  fi
  ai_enabled="$(${VENV}/bin/python -c 'import sys,tomllib; print("y" if tomllib.load(open(sys.argv[1],"rb"))["ki_integration"]["aktiv"] else "n")' "$CONFIG_FILE")"
  ai_count="$(${VENV}/bin/python -c 'import sys,tomllib; print(tomllib.load(open(sys.argv[1],"rb"))["ki_integration"]["anzahl_nebenstellen"])' "$CONFIG_FILE")"
  if [[ "$ai_enabled" == "y" && "$ai_count" -gt 0 ]]; then
    asterisk -rx "pjsip show endpoint 8810"
    asterisk -rx "dialplan show 8800@kienzlefon-internal-targets"
  fi
  asterisk -rx "queue show praxis"
  asterisk -rx "queue show ${special_queue}"
  hold_installed="$(${VENV}/bin/python -c 'import sys,tomllib; print("y" if tomllib.load(open(sys.argv[1],"rb"))["wartemusik"]["installiert"] else "n")' "$CONFIG_FILE")"
  if [[ "$hold_installed" == "y" ]]; then
    asterisk -rx "dialplan show 8805@kienzlefon-internal-targets"
    asterisk -rx "moh show classes"
  fi
}

start_and_verify(){
  systemctl restart kienzlefon-worker.service
  local waited
  for (( waited=0; waited<300; waited+=5 )); do
    if "${VENV}/bin/kienzlefon-status" --config "$CONFIG_FILE" >/dev/null 2>&1; then
      log "Whisper-Worker ist bereit."
      return
    fi
    sleep 5
  done
  systemctl status kienzlefon-worker.service --no-pager -l || true
  die "Whisper-Worker ist nach 300 Sekunden nicht bereit."
}

install_or_update_webinterface(){
  local choice="n"
  local installer="${SOURCE_TARGET}/kienzlefon-webinterface-installer.sh"
  if [[ "${KOMBI:-n}" == "y" ]]; then
    choice="y"
  elif [[ -f /etc/kienzlefon/webinterface.json \
     || -f /usr/share/kienzlefon-webinterface/admin.php \
     || -f /etc/systemd/system/kienzlefon-webinterface-worker.service ]]; then
    choice="y"
    printf '\nVorhandenes Kienzlefon-Webinterface wird mit der Hauptversion aktualisiert.\n'
  else
    ask_yes_no choice "Administrations-Webinterface bei dieser Erstinstallation aktivieren?" "n"
  fi

  if [[ "$choice" != "y" ]]; then
    printf 'Webinterface: Aktivierung uebersprungen.\n'
    return 0
  fi

  [[ -f "$installer" ]] \
    || die "Webinterface-Installer fehlt im installierten Quellstand: ${installer}"
  [[ -f "${SOURCE_TARGET}/webinterface/admin.php" ]] \
    || die "PHP-Datei des Webinterfaces fehlt im installierten Quellstand."
  bash -n "$installer" \
    || die "Webinterface-Installer enthaelt einen Syntaxfehler."
  local status
  bash "$installer" --from-main-installer || {
    status=$?
    printf 'ERROR: Webinterface-Installation oder -Aktualisierung ist fehlgeschlagen (Status %s).\n' "$status" >&2
    return "$status"
  }
}

print_sip_accounts() (
  if [[ ! -t 1 ]]; then
    if { exec >/dev/tty; } 2>/dev/null; then :; else
      log "SIP-Zugangsdaten werden nur an einem interaktiven Terminal ausgegeben."
      return 0
    fi
  fi
  local first="${KFX_PHONE_FIRST_EXTENSION:-201}" count="${KFX_PHONE_COUNT:-1}" number key
  export KFX_PHONE_FIRST_EXTENSION KFX_PHONE_COUNT
  for ((number=first; number<first+count; number++)); do
    key="KFX_PHONE_ENDPOINT_${number}_PASSWORD"
    export "$key"
  done
  sep "SIP-Zugangsdaten für die Einrichtung der Endgeräte"
  printf 'Interner SIP-Registrar: %s:%s (UDP)\n' "${KFX_PHONE_BIND_IP:-IP des Telefonieservers}" "${KFX_PHONE_INTERNAL_PORT:-5060}"
  "${VENV}/bin/python" -m kienzlefon.installer_sip "$CONFIG_FILE" "${ASTERISK_DIR}/pjsip-kfx-telefonie.conf"
)

main(){
  local install_now="" demo_mode="" option
  for option in "$@"; do
    case "$option" in
      --kombi) KOMBI="y" ;;
      --mit-t2med) MIT_T2MED="y" ;;
      -h|--help) printf 'Aufruf: bash kienzlefon-installer.sh [--kombi [--mit-t2med]]\n'; return 0 ;;
      *) die "Unbekannte Option: ${option}" ;;
    esac
  done
  [[ "$MIT_T2MED" == "n" || "$KOMBI" == "y" ]] || die "--mit-t2med setzt --kombi voraus."
  printf 'Kienzlefon Installer\nVersion: %s\n\n' "$VERSION"
  if [[ "$KOMBI" == "n" && "${KZF_BESTAETIGT:-n}" != "y" ]]; then
    ask_yes_no install_now "Kienzlefon jetzt installieren?" "n"
    if [[ "$install_now" != "y" ]]; then
      trap - ERR
      printf 'Installation nicht gestartet.\n'
      return 0
    fi
  fi
  require_root
  [[ -r "$CONFIG_FILE" ]] && EXISTING_INSTALL="y"
  if [[ "$KOMBI" == "y" ]]; then
    sep "Lokales Fon-Paket und Kienzlefax-Grundlage pruefen"
    prepare_source
    ensure_kienzlefax
  fi
  sep "Systempakete installieren"
  install_packages
  if [[ "$KOMBI" == "n" ]]; then
    sep "Kienzlefax-Grundlage pruefen"
    ensure_kienzlefax
    sep "Kienzlefon-Quellstand vorbereiten"
    prepare_source
  fi
  copy_and_install_project
  sep "Konfiguration erfassen"
  if [[ "$MIT_T2MED" == y ]]; then
    FULL_PBX_ID="$("${VENV}/bin/python" -Im kienzlefon.t2med_counters pbx-id --config "$CONFIG_FILE")" || die "Gemeinsame Anlagenkennung konnte nicht ermittelt werden."
  fi
  collect_configuration
  configure_local_routing
  sep "Optionale Middleware-Anbindung"
  local middleware_args=(--config "$CONFIG_FILE")
  [[ "$KOMBI" == "n" ]] || middleware_args+=(--kombi)
  if [[ "$KOMBI" == "n" || "$MIT_T2MED" == "y" ]]; then
    "${VENV}/bin/kienzlefon-middleware" configure "${middleware_args[@]}"
  fi
  "$VENV/bin/python" -Ic 'import sys; from pathlib import Path; from kienzlefon.control_transition import prepare_control; prepare_control(Path(sys.argv[1]))' "$CONFIG_FILE"
  configure_hold_music
  collect_regeneration_choice
  "${VENV}/bin/kienzlefon-config" --config "$CONFIG_FILE"
  demo_mode="$(${VENV}/bin/python -c 'import sys,tomllib; print("y" if tomllib.load(open(sys.argv[1],"rb"))["telepraxis"].get("demo", False) else "n")' "$CONFIG_FILE")"
  if [[ "$demo_mode" == "y" ]]; then
    printf 'Lokale Ablage in der Praxis (unverschlüsselt).\n'
  else
    local key_check="$KZF_DELIVERY_PUBLIC_KEY"
    [[ "$key_check" == /* ]] || key_check="$CONFIG_DIR/$key_check"
    openssl pkey -pubin -in "$key_check" -noout >/dev/null
  fi
  sep "Asterisk-Vorpruefung"
  "${VENV}/bin/kienzlefon-transfer-setup" preflight --config "$CONFIG_FILE"
  "${VENV}/bin/kienzlefon-queue-setup" preflight --config "$CONFIG_FILE"
  sep "Verzeichnisse und Rechte"
  prepare_directories
  sep "Whisper-Worker installieren"
  install_systemd_unit
  sep "KI-Admission-Listener installieren"
  install_admission_listener_unit
  sep "Optionale Qwen3-TTS-Installation"
  install_qwen_tts
  sep "Google Cloud TTS vorbereiten"
  install_google_tts
  sep "Kokoro-Thorsten vorbereiten"
  install_kokoro_tts
  sep "Modelle und Ansagen"
  install_models_and_prompts
  sep "Optionale Wartemusik"
  install_hold_music
  sep "Asterisk integrieren"
  if declare -F fon_frei >/dev/null; then fon_frei; fi
  "${VENV}/bin/kienzlefon-middleware" install "${middleware_args[@]}"
  configure_asterisk
  start_and_verify
  sep "Administrations-Webinterface"
  install_or_update_webinterface
  trap - ERR
  sep "Kienzlefon ${VERSION} ist installiert"
  printf 'Konfiguration: %s\n' "$CONFIG_FILE"
  printf 'Ansagen neu erzeugen: sudo kienzlefon-ansagen\n'
  printf 'Status: sudo kienzlefon-status\n'
  "${VENV}/bin/python" - "$CONFIG_FILE" <<'PY'
import sys, tomllib
with open(sys.argv[1], "rb") as handle:
    values = tomllib.load(handle)
if not values["ivr"]["rotes_telefon_aktiv"]:
    print("Rufweg ROT: Die Rufgruppe klingelt sofort.")
print(f'Sonderqueue: {values["sonderqueue"]["name"]}')
PY
  if [[ -r "${CONFIG_DIR}/middleware-secret" ]]; then
    local show_middleware_secret=""
    ask_yes_no show_middleware_secret "AMI-Secret jetzt direkt am Terminal anzeigen?" "n"
    if [[ "$show_middleware_secret" == "y" ]]; then
      "${VENV}/bin/kienzlefon-middleware" show-secret --config "$CONFIG_FILE"
    fi
  fi
  printf 'Internes Ansagen-IVR: 777\n'
  "${VENV}/bin/python" - "$CONFIG_FILE" <<'PY'
import sys, tomllib
with open(sys.argv[1], "rb") as handle:
    music = tomllib.load(handle)["wartemusik"]
if music["installiert"]:
    print(f'Wartemusik: installiert, Queue-Modus {music["modus"]}; interne Hoerprobe 8805')
else:
    print('Wartemusik: nicht installiert; Queue-Modus klingelzeichen')
PY
  "${VENV}/bin/python" - "$CONFIG_FILE" <<'PY'
import sys, tomllib
with open(sys.argv[1], "rb") as handle:
    values = tomllib.load(handle)["ki_integration"]
if not values["aktiv"]:
    print("Kienzlefon AI: nicht angebunden")
else:
    print(
        f'AI Admission-Listener: {values["listener_ip"]}:{values["listener_port"]} '
        f'({values["listener_bindung"]}, ohne Anwendungsauthentifizierung)'
    )
PY
  printf 'Telepraxis-Ausgabe: %s\n' "$(${VENV}/bin/python -c 'import sys,tomllib; print(tomllib.load(open(sys.argv[1],"rb"))["telepraxis"]["ausgabeverzeichnis"])' "$CONFIG_FILE")"
  if [[ "$demo_mode" == "y" ]]; then
    printf 'Telepraxis-Modus: Lokale Ablage in der Praxis (unverschlüsselt).\n'
    "${VENV}/bin/python" - "$CONFIG_FILE" <<'PY'
import sys, tomllib
with open(sys.argv[1], "rb") as handle:
    anonymous = tomllib.load(handle)["telepraxis"].get("anrufernummern_anonymisieren", False)
print("Anrufernummern: anonymisiert" if anonymous else "Anrufernummern: unveraendert")
PY
  else
    printf 'Telepraxis-Modus: Verschlüsselte Ablage zur Abholung in der Praxis.\n'
  fi
  print_sip_accounts
}

if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
  trap - ERR
  case "${1:-}" in
    --help|-h)
      printf 'Kienzlefon %s\n' "$VERSION"
      printf '%s\n' 'Ohne Parameter: eigenständiges Menü' \
        '--status | --pruefen | --update | --konfigurieren' \
        '--installieren | --konfigurieren  --direktapp|--verschluesseler [--mit-t2med] --praxis NAME' \
        '--kombi [--mit-t2med]'
      exit 0 ;;
  esac
  if [[ ! -r "$SCRIPT_DIR/scripts/fon_modul.py" ]]; then
    if [[ $# -eq 0 && ! -f "$SCRIPT_DIR/pyproject.toml" ]]; then
      ask_yes_no bootstrap "Vollständigen Kienzlefon-Installer laden?" n
      [[ "$bootstrap" == y ]] || exit 2
      prepare_source
      [[ -f "$SOURCE_DIR/scripts/fon_modul.py" ]] || die "Bitte vollständiges Modulpaket verwenden."
      exec bash "$SOURCE_DIR/kienzlefon-installer.sh"
    fi
    printf 'Unvollständiges Modulpaket.\n' >&2
    exit 3
  fi
  python3 -IB -c 'import sys; sys.exit(sys.version_info < (3, 11))' || {
    printf 'Python ab Version 3.11 erforderlich.\n' >&2
    exit 3
  }
  exec python3 -IB "$SCRIPT_DIR/scripts/fon_modul.py" "$@"
fi
