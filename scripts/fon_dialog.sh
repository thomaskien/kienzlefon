#!/usr/bin/env bash
# Fachschritte des Hauptinstallers. Wird nur vom lokalen Modulprozess geladen.
set -Eeuo pipefail
source "$1/kienzlefon-installer.sh"
shift
step="$1"
shift
KZF_ZUSTELLUNG="$1"
KZF_PRAXIS="$2"
MIT_T2MED="$3"
shift 3

fon_frei(){
  python3 -IB -c 'import sys; sys.path.insert(0,sys.argv[1]); from fon_modul import Anlage,Fehler
try:
    Anlage().idle()
except Fehler as problem:
    print(problem, file=sys.stderr)
    sys.exit(problem.code)' "$SCRIPT_DIR/scripts"
}

case "$step" in
  basis) ensure_kienzlefax ;;
  neu)
    # A classical standalone installation has already been confirmed in the menu.
    if [[ "$1" == y ]]; then
      args=(--kombi)
      [[ "$MIT_T2MED" != y ]] || args+=(--mit-t2med)
      main "${args[@]}"
    else
      KZF_BESTAETIGT=y
      main
    fi ;;
  dialog)
    export KZF_MIGRATE_PRESERVE=y
    CONFIG_FILE="$1"
    CONFIG_DIR="$(dirname "$CONFIG_FILE")"
    PUBLIC_KEY_FILE="$CONFIG_DIR/telepraxis-public.pem"
    EXISTING_INSTALL=y
    case "$2" in
      zustellung|rolle)
        if [[ -n "$KZF_ZUSTELLUNG" || "$2" == zustellung ]]; then
          collect_delivery_configuration
          if [[ "$KZF_DELIVERY_PUBLIC_KEY" == "$PUBLIC_KEY_FILE" ]]; then
            export KZF_DELIVERY_PUBLIC_KEY="/etc/kienzlefon/telepraxis-public.pem"
          fi
          update_existing_delivery
        fi ;;
      zeiten) collect_time_configuration; update_existing_times ;;
      spracherkennung) collect_whisper_models; collect_commander_configuration; update_existing_whisper_models ;;
      telefonie) "$VENV/bin/python" -Im kienzlefon.installer_directory --config "$CONFIG_FILE" --env "$KFX_ENV" ;;
      wartemusik) configure_hold_music ;;
      ki) configure_ai_integration ;;
      ansagen)
        GOOGLE_CONFIG="$CONFIG_DIR/google-tts.conf"
        collect_tts_configuration
        update_existing_tts
        if [[ "$KZF_TTS_ENGINE" == google ]]; then write_google_tts_configuration; fi ;;
      gruppen) configure_local_routing ;;
      middleware) "$VENV/bin/kienzlefon-middleware" configure --config "$CONFIG_FILE" ;;
      web) : ;;
      *) exit 3 ;;
    esac
    if [[ "$MIT_T2MED" == y ]]; then
      FULL_PBX_ID="$("$VENV/bin/python" -Im kienzlefon.t2med_counters pbx-id --config "$CONFIG_FILE")"
      collect_statistics_configuration
      "$VENV/bin/kienzlefon-migration" --config "$CONFIG_FILE" --template "$SOURCE_TARGET/config/kienzlefon.toml.example" \
          --statistics-pbx-id "$KZF_STATISTICS_PBX_ID" --preserve
      configure_local_routing
      "$VENV/bin/kienzlefon-middleware" configure --config "$CONFIG_FILE" --kombi
    fi ;;
  aktivieren)
    export KZF_MIGRATE_PRESERVE=y
    KZF_UNIT_ONLY=y
    EXISTING_INSTALL=y
    KOMBI=y
    ensure_kienzlefax
    case "$1" in
      middleware|rolle)
        if [[ "$1" == middleware || "$MIT_T2MED" == y ]]; then
          args=()
          [[ "$MIT_T2MED" != y ]] || args+=(--kombi)
          "$VENV/bin/kienzlefon-middleware" install --config "$CONFIG_FILE" "${args[@]}"
        fi ;;
      wartemusik) install_hold_music ;;
      ki) install_admission_listener_unit ;;
      ansagen)
        KZF_TTS_ENGINE="$("$VENV/bin/python" -c 'import sys,tomllib; print(tomllib.load(open(sys.argv[1],"rb"))["tts"]["engine"])' "$CONFIG_FILE")"
        if [[ "$KZF_TTS_ENGINE" == google ]]; then
          install -m 0755 "$SOURCE_TARGET/scripts/google-tts/kienzlefon-google-tts-generate" "$GOOGLE_GENERATOR"
        elif [[ "$KZF_TTS_ENGINE" == qwen && ! -x "$QWEN_GENERATOR" ]]; then
          KZF_INSTALL_QWEN=y
          install_qwen_tts
        fi
        install_kokoro_tts
        "$VENV/bin/kienzlefon-ansagen" --config "$CONFIG_FILE" ;;
      spracherkennung) "$VENV/bin/kienzlefon-modell-laden" --config "$CONFIG_FILE" ;;
      web) install_or_update_webinterface ;;
    esac
    if "$VENV/bin/python" -Ic 'import sys,tomllib; sys.exit(not tomllib.load(open(sys.argv[1],"rb")).get("control_api",{}).get("enabled"))' "$CONFIG_FILE"; then
      if [[ ! -f /etc/systemd/system/kienzlefon-control.service ]]; then install_control_unit; fi
    fi
    fon_frei
    configure_asterisk ;;
  webdateien)
    source "$SOURCE_TARGET/kienzlefon-webinterface-installer.sh"
    read_paths
    install_web_files
    install_worker_units ;;
  *) exit 3 ;;
esac
