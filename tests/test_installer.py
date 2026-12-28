# kienzlefon tests
# Version: 3.2.5
# Changelog:
# - 2.4.0: Integriertes Webinterface und einheitliche Versionsfuehrung getestet.
# - 2.3.2: Patchrelease fuer die sofortige AI-Medienbridge freigegeben.
# - 2.3.1: Patchrelease fuer die DTMF-leere Eingangsphase freigegeben.
# - 2.3: Geschuetzten Result-Speicher und Asterisk-Feature-Reload getestet.
# - 2.2: AI-Admission-Abfragen und Releasekennung getestet.
# - 2.1.2: Patchrelease fuer den Webinterface-Boot-Refresh freigegeben.
# - 2.1.1: Optionale Webinterface-Installation und ihre Erfolgswege getestet.
# - 1.9.3: Installerfreigabe fuer die Leeranrufunterdrueckung aktualisiert.
# - 1.9.2: Demo- und Nicht-Demo-Zweig der Update-Anonymisierungsabfrage ausgefuehrt.
# - 1.9.1: Asterisk-wav16-Pruefung ohne falschnegatives pipefail getestet.
# - 1.9: Demo-Anonymisierung bei Neuinstallation und Updateabfrage getestet.
# - 1.8.3: Installerfreigabe fuer Version 1.8.3 aktualisiert.
# - 1.8.2: Installerfreigabe fuer Version 1.8.2 aktualisiert.
# - 1.8.1: Dynamische Worker-Gruppe, UMask und Installerfreigabe getestet.
# - 1.8: Demo-Warnung, Demo-TOML und Installerfreigabe fuer Version 1.8 getestet.
# - 1.7.1: Installerfreigabe und Rottelefon-Hinweis fuer die Sonderqueue getestet.
# - 1.7: Rottelefonfrage und Auswahl der Sonderqueue-Mitglieder getestet.
# - 1.6.2: Installerfreigabe fuer das AGI-Hangup-Patchrelease aktualisiert.
# - 1.6.1: FFmpeg-Filterpruefung ohne falschnegatives pipefail getestet.
# - 1.6: Modellbereichsauswahl, RAM-Warnung und TOML-Ausgabe getestet.
# - 1.5: Installerfreigabe und Audioziele der Version 1.5 getestet.
# - 1.4: PIN-freien Installer und Versionsfreigabe 1.4 getestet.
# - 1.3: Installerfreigabe und neue 1.3-Konfigurationswerte getestet.
# - 1.2: Zeitkopien, Updateabfrage und ausschliessliches Zeitupdate getestet.
# - 1.1: Neue TTS-, IVR- und Notfallwerte des Installers getestet.
# - 1.0: Shellsyntax und sichere TOML-Erzeugung des Installers getestet.

from __future__ import annotations

import os
import shutil
import subprocess
import tomllib
from pathlib import Path

import pytest


@pytest.mark.parametrize("function", ["install_packages", "install_kokoro_tts"])
@pytest.mark.parametrize("apt_status", [0, 100])
def test_package_install_waits_for_lock_and_stops_on_failure(
    tmp_path: Path, function: str, apt_status: int,
) -> None:
    source = Path("kienzlefon-installer.sh").read_text(encoding="utf-8")
    start = source.index(f"{function}(){{")
    end = source.index("\n}\n", start) + 3
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    apt = bin_dir / "apt-get"
    apt.write_text(
        '#!/bin/sh\nprintf "%s\\n" "$*" >> "$APT_LOG"\n'
        '[ "$1" != update ] || exit 0\n'
        '[ "$1" = -o ] && [ "$2" = DPkg::Lock::Timeout=300 ] '
        '&& [ "$3" = install ] && [ "$4" = -y ] || exit 99\n'
        'exit "$APT_STATUS"\n',
        encoding="utf-8",
    )
    apt.chmod(0o755)
    (bin_dir / "python").symlink_to(os.sys.executable)
    config = tmp_path / "config.toml"
    config.write_text('[tts]\nengine = "kokoro"\n', encoding="utf-8")
    runtime = tmp_path / "scripts" / "kokoro" / "install.py"
    runtime.parent.mkdir(parents=True)
    runtime.write_text(
        'import os\nfrom pathlib import Path\nPath(os.environ["MODEL_STARTED"]).touch()\n',
        encoding="utf-8",
    )
    environment = {
        **os.environ,
        "PATH": str(bin_dir) + os.pathsep + os.environ["PATH"],
        "APT_LOG": str(tmp_path / "apt.log"),
        "APT_STATUS": str(apt_status),
        "MODEL_STARTED": str(tmp_path / "model-started"),
        "VENV": str(tmp_path),
        "SOURCE_TARGET": str(tmp_path),
        "CONFIG_FILE": str(config),
    }
    script = (
        "set -euo pipefail\n"
        "ffmpeg_supports_filter(){ return 0; }\n"
        "python3(){ return 0; }\n"
        + source[start:end] + f"\n{function}\nprintf 'PACKAGES_READY\\n'\n"
    )
    result = subprocess.run(
        ["bash", "-c", script], env=environment, capture_output=True, text=True, check=False,
    )
    assert result.returncode == apt_status
    assert ("PACKAGES_READY" in result.stdout) is (apt_status == 0)
    assert (tmp_path / "model-started").exists() is (
        function == "install_kokoro_tts" and apt_status == 0
    )
    calls = (tmp_path / "apt.log").read_text().splitlines()
    installs = [call for call in calls if call != "update"]
    assert len(installs) == 1
    assert installs[0].startswith("-o DPkg::Lock::Timeout=300 install -y ")


def test_installer_shell_syntax() -> None:
    subprocess.run(["bash", "-n", "kienzlefon-installer.sh"], check=True)


def test_installer_asks_for_ai_extensions_and_exact_listener_binding() -> None:
    installer = Path("kienzlefon-installer.sh").read_text(encoding="utf-8")
    assert "Soll Kienzlefon AI angebunden werden?" in installer
    assert "Anzahl der anzulegenden KI-Nebenstellen" in installer
    assert "Konkrete WireGuard-IP" in installer
    assert "Konkrete LAN-IP" in installer
    assert "Wildcard- und Multicast-Bindungen sind nicht erlaubt" in installer
    assert "kienzlefon-admission-listener.service" in installer
    assert "/var/lib/kienzlefon/ai-call-results" in installer
    assert "UMask=0077" in installer
    assert "ReadWritePaths=/var/lib/kienzlefon/ai-call-results" in installer
    # "features reload" ist in Asterisk 13 und neuer kein eigener Befehl mehr.
    assert 'asterisk -rx "module reload features"' in installer
    assert '"module reload features"' in Path("scripts/fon_betrieb.py").read_text(encoding="utf-8")


@pytest.mark.parametrize("path", ["neu", "migration"])
def test_installer_asks_again_for_numbers_with_separators(tmp_path: Path, path: str) -> None:
    if path == "neu":
        installer = Path("kienzlefon-installer.sh").read_text(encoding="utf-8")
        start = installer.index("  while true; do\n    ask_value KZF_AREA_CODE ")
        questions = installer[start:installer.index("\n  suggested_red=", start)]
        questions += '\nprintf "%s %s" "$KZF_AREA_CODE" "$KZF_PRACTICE_NUMBER"\n'
        expected = "02331 123456"
    else:
        (tmp_path / "bin").mkdir()
        for name, body in {"python": "exit 1", "kienzlefon-migration": 'printf "%s" "$*"'}.items():
            stub = tmp_path / "bin" / name
            stub.write_text(f"#!/bin/sh\n{body}\n", encoding="utf-8")
            stub.chmod(0o755)
        questions = 'CONFIG_FILE=test; SOURCE_TARGET=test; VENV="$1"\nmigrate_version_1_8\n'
        expected = "--area-code 02331 --practice-number 123456"

    def ask(answers: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            ["bash", "-c", "source ./kienzlefon-installer.sh\n" + questions, "test", tmp_path],
            input=answers, capture_output=True, text=True, timeout=20,
        )

    result = ask("023 31\n02331\n12 34-56\n123456\n")
    assert result.returncode == 0, result.stderr
    assert result.stdout.count("nur mit Ziffern") == 2
    assert result.stdout.endswith(expected)
    # Endet die Eingabe, bricht der Installer ab und fragt nicht endlos weiter.
    assert ask("023 31\n").returncode != 0


def test_ai_config_updater_preserves_existing_passwords(tmp_path: Path) -> None:
    installer = Path("kienzlefon-installer.sh").read_text(encoding="utf-8")
    marker = "# kienzlefon installer AI config updater"
    start = installer.index(marker)
    end = installer.index("\nPY\n", start)
    updater = tmp_path / "ai_updater.py"
    updater.write_text(installer[start:end] + "\n", encoding="utf-8")
    target = tmp_path / "kienzlefon.toml"
    source = Path("config/kienzlefon.toml.example").read_text(encoding="utf-8")
    source = source.replace(
        "sip_passwoerter = []", 'sip_passwoerter = ["aaaaaaaaaaaaaaaaaaaaaaaa"]'
    )
    source = source.replace("anzahl_nebenstellen = 0", "anzahl_nebenstellen = 1")
    target.write_text(source, encoding="utf-8")
    environment = dict(os.environ)
    environment.update(
        {
            "CONFIG_FILE": str(target),
            "KZF_AI_ENABLED": "y",
            "KZF_AI_COUNT": "3",
            "KZF_AI_LISTENER_MODE": "lan",
            "KZF_AI_LISTENER_IP": "192.168.10.20",
            "KZF_AI_LISTENER_PORT": "8190",
        }
    )

    subprocess.run([os.sys.executable, str(updater)], check=True, env=environment)

    with target.open("rb") as handle:
        result = tomllib.load(handle)["ki_integration"]
    assert result["aktiv"] is True
    assert result["anzahl_nebenstellen"] == 3
    assert result["listener_bindung"] == "lan"
    assert result["listener_ip"] == "192.168.10.20"
    assert result["sip_passwoerter"][0] == "a" * 24
    assert len(result["sip_passwoerter"]) == 3
    assert all(len(password) >= 24 for password in result["sip_passwoerter"])


def test_embedded_config_writer_preserves_secrets_and_schedules(tmp_path: Path) -> None:
    installer = Path("kienzlefon-installer.sh").read_text(encoding="utf-8")
    marker = "# kienzlefon installer config writer"
    start = installer.index(marker)
    end = installer.index("\nPY\n", start)
    writer = tmp_path / "writer.py"
    writer.write_text(installer[start:end] + "\n", encoding="utf-8")
    target = tmp_path / "kienzlefon.toml"
    target.write_text(Path("config/kienzlefon.toml.example").read_text(encoding="utf-8"))
    environment = dict(os.environ)
    environment.update(
        {
            "SOURCE_TARGET": str(Path.cwd()),
            "PYTHONPATH": str(Path.cwd()),
            "CONFIG_FILE": str(target),
            "PUBLIC_KEY_FILE": str(tmp_path / "public.pem"),
            "KZF_PRACTICE_NAME": "Praxis Test",
            "KZF_RED_ENABLED": "y",
            "KZF_RED_EXTENSION": "299",
            "KZF_CPU_THREADS": "4",
            "KZF_MODEL_STANDARD": "large-v3-turbo",
            "KZF_MODEL_NAMES": "large-v3",
            "KZF_MODEL_MEDICATIONS": "large-v3-turbo",
            "KZF_CHANNEL": "dahl",
            "KZF_OUTPUT_DIR": "/srv/telepraxis/dahl/inbox",
            "KZF_DEMO_MODE": "n",
            "KZF_DEMO_ANONYMIZE": "n",
            "KZF_TTS_VOICE": "de_DE-thorsten-high",
            "KZF_TTS_ENGINE": "qwen",
            "KZF_QWEN_VOICE": "serena",
            "KZF_TTS_LENGTH_SCALE": "1.4",
            "KZF_TTS_SENTENCE_SILENCE": "0.9",
            "KZF_ANNOUNCEMENT_PAUSE_MS": "750",
            "KZF_RED_PASSWORD": "a#b;c",
            "KZF_RED_RING_SECONDS": "25",
            "KZF_RED_PRIORITY": "120",
            "KZF_MAIN_ENDPOINT": "kfx-phone-in-endpoint",
            "KZF_MAIN_NUMBER": "4923311234",
            "KZF_OUT_COUNTS": "y",
            "KZF_FIRST_EXTENSION": "201",
            "KZF_EXTENSION_COUNT": "3",
            "KZF_AREA_CODE": "02331",
            "KZF_PRACTICE_NUMBER": "123456",
        }
    )
    for prefix in ("KZF_OPEN", "KZF_PHONE", "KZF_PHARMACY", "KZF_SPECIALIST"):
        for day in (
            "MONTAG",
            "DIENSTAG",
            "MITTWOCH",
            "DONNERSTAG",
            "FREITAG",
            "SAMSTAG",
            "SONNTAG",
        ):
            environment[f"{prefix}_{day}"] = ""
    environment["KZF_OPEN_MONTAG"] = "08:00-12:00,14:00-17:00"
    for prefix in ("KZF_QUEUE_LINE", "KZF_RED_LINE"):
        environment.update(
            {
                f"{prefix}_AKTIV": "n",
                f"{prefix}_DID": "",
                f"{prefix}_USER": "",
                f"{prefix}_PASSWORD": "",
                f"{prefix}_DOMAIN": "",
                f"{prefix}_PROXY": "",
                f"{prefix}_EXPIRATION": "300",
                f"{prefix}_OUTBOUND": "n",
            }
        )
    subprocess.run([os.sys.executable, str(writer)], check=True, env=environment)
    with target.open("rb") as handle:
        result = tomllib.load(handle)
    assert result["praxis"]["name"] == "Praxis Test"
    assert result["oeffnungszeiten"]["montag"] == [
        "08:00-12:00",
        "14:00-17:00",
    ]
    assert result["asterisk"]["rotes_telefon_passwort"] == "a#b;c"
    assert result["tts"]["length_scale"] == 1.4
    assert result["tts"]["engine"] == "qwen"
    assert result["tts"]["qwen_stimme"] == "serena"
    assert result["tts"]["sentence_silence"] == 0.9
    assert result["tts"]["ziel_lautheit_lufs"] == -19.0
    assert result["tts"]["max_true_peak_db"] == -2.0
    assert result["whisper"]["modell_standard"] == "large-v3-turbo"
    assert result["whisper"]["modell_namen"] == "large-v3"
    assert result["whisper"]["modell_medikamente"] == "large-v3-turbo"
    assert result["telepraxis"]["demo"] is False
    assert result["telepraxis"]["anrufernummern_anonymisieren"] is False
    assert result["telepraxis"]["public_key"] == str(tmp_path / "public.pem")
    assert result["ivr"]["ansage_pause_ms"] == 750
    assert result["ivr"]["rotes_telefon_klingeldauer_sekunden"] == 25
    assert result["ivr"]["rotes_telefon_queue_prioritaet"] == 120
    assert result["ivr"]["rotes_telefon_aktiv"] is True
    assert result["sonderqueue"]["gewicht"] == 120
    assert result["wahlregeln"]["ortsvorwahl"] == "02331"
    assert result["wahlregeln"]["praxisrufnummer"] == "123456"
    assert "pin" not in result["ansagen_ivr"]

    environment["KZF_DEMO_MODE"] = "y"
    environment["KZF_DEMO_ANONYMIZE"] = "y"
    environment["KZF_RED_PASSWORD"] = "neuer-zufallswert"
    # Reconfiguration can go through the full installation form.
    # Retain settings owned by the middleware and web installers.
    configured = target.read_text().replace('[middleware]\naktiv = false', '[middleware]\naktiv = true')
    configured = configured.replace('benutzer = "kienzlefon-middleware"', 'benutzer = "praxis-ami"')
    target.write_text(configured + '\n[webinterface]\npasswort = "test-kennwort"\n')
    subprocess.run([os.sys.executable, str(writer)], check=True, env=environment)
    with target.open("rb") as handle:
        demo_result = tomllib.load(handle)
    assert demo_result["telepraxis"]["demo"] is True
    assert demo_result["telepraxis"]["anrufernummern_anonymisieren"] is True
    assert demo_result["telepraxis"]["public_key"] == ""
    assert demo_result["middleware"]["aktiv"] is True
    assert demo_result["middleware"]["benutzer"] == "praxis-ami"
    assert demo_result["webinterface"]["passwort"] == "test-kennwort"
    assert demo_result["asterisk"]["rotes_telefon_passwort"] == "a#b;c"


def test_installer_requires_explicit_start_confirmation() -> None:
    bash = "/bin/bash" if Path("/bin/bash").is_file() else shutil.which("bash")
    assert bash is not None
    result = subprocess.run(
        [bash, "kienzlefon-installer.sh"],
        input="n\n",
        text=True,
        capture_output=True,
        check=False,
    )
    assert result.returncode == 2
    assert "Version: 3.2.5" in result.stdout
    assert "Installation nicht gestartet." in result.stderr


def _run_webinterface_offer(
    tmp_path: Path,
    choice: str,
    installer_status: int = 0,
    *,
    existing: bool = False,
) -> subprocess.CompletedProcess[str]:
    installer_source = Path("kienzlefon-installer.sh").read_text(encoding="utf-8")
    start = installer_source.index("install_or_update_webinterface(){")
    end = installer_source.index("\n}\n", start) + 3
    function = installer_source[start:end]
    existing_marker = tmp_path / "existing-webinterface.json"
    function = function.replace(
        "/etc/kienzlefon/webinterface.json", str(existing_marker)
    )
    if existing:
        existing_marker.write_text("{}", encoding="utf-8")

    source_target = tmp_path / "source"
    (source_target / "webinterface").mkdir(parents=True)
    (source_target / "webinterface" / "admin.php").write_text(
        "<?php declare(strict_types=1);",
        encoding="utf-8",
    )
    web_installer = source_target / "kienzlefon-webinterface-installer.sh"
    web_installer.write_text(
        '#!/usr/bin/env bash\nprintf \'%s\\n\' "$*" > "$CALL_LOG"\n'
        'exit "$WEB_INSTALLER_STATUS"\n',
        encoding="utf-8",
    )
    web_installer.chmod(0o755)

    runner = tmp_path / "run-offer.sh"
    runner.write_text(
        "#!/usr/bin/env bash\n"
        "set -Eeuo pipefail\n"
        + function
        + "\n"
        + 'ask_yes_no(){ printf -v "$1" \'%s\' "$WEB_CHOICE"; }\n'
        + "die(){ printf 'ERROR: %s\\n' \"$*\" >&2; exit 1; }\n"
        + "install_or_update_webinterface\n",
        encoding="utf-8",
    )
    environment = dict(os.environ)
    environment.update(
        {
            "SOURCE_TARGET": str(source_target),
            "CALL_LOG": str(tmp_path / "call.log"),
            "WEB_CHOICE": choice,
            "WEB_INSTALLER_STATUS": str(installer_status),
        }
    )
    return subprocess.run(
        ["bash", str(runner)],
        check=False,
        capture_output=True,
        text=True,
        env=environment,
    )


def test_installer_can_skip_webinterface_update(tmp_path: Path) -> None:
    result = _run_webinterface_offer(tmp_path, "n")

    assert result.returncode == 0, result.stderr
    assert "Aktivierung uebersprungen" in result.stdout
    assert not (tmp_path / "call.log").exists()


def test_installer_runs_webinterface_update_after_confirmation(tmp_path: Path) -> None:
    result = _run_webinterface_offer(tmp_path, "y")

    assert result.returncode == 0, result.stderr
    assert (tmp_path / "call.log").read_text(encoding="utf-8").strip() == "--from-main-installer"


def test_installer_updates_existing_webinterface_without_separate_prompt(
    tmp_path: Path,
) -> None:
    result = _run_webinterface_offer(tmp_path, "n", existing=True)

    assert result.returncode == 0, result.stderr
    assert "mit der Hauptversion aktualisiert" in result.stdout
    assert (tmp_path / "call.log").read_text(encoding="utf-8").strip() == "--from-main-installer"


def test_main_installer_always_reaches_webinterface_offer() -> None:
    installer = Path("kienzlefon-installer.sh").read_text(encoding="utf-8")
    main = installer[installer.index("main(){") :]

    assert 'sep "Administrations-Webinterface"' in main
    assert "install_or_update_webinterface" in main
    assert main.index("install_or_update_webinterface") < main.rindex("trap - ERR")


def test_installer_reports_failed_webinterface_update(tmp_path: Path) -> None:
    result = _run_webinterface_offer(tmp_path, "y", installer_status=17)

    assert result.returncode != 0
    assert "Webinterface-Installation oder -Aktualisierung ist fehlgeschlagen" in result.stderr


def test_installer_pins_the_tested_qwen_v15_bootstrap() -> None:
    installer = Path("kienzlefon-installer.sh").read_text(encoding="utf-8")

    assert (
        'QWEN_INSTALLER_URL="https://raw.githubusercontent.com/thomaskien/'
        'kienzlefon-ai/refs/heads/main/install-kienzlefon-qwen3-tts-v1.5.sh"'
    ) in installer
    assert (
        'QWEN_INSTALLER_SHA256="2dd36de682e797f52486352a6ae395559dbeacdb6a47abfa9e82990c8c72dcc3"'
    ) in installer
    assert '"$installer" --offline-only' in installer
    assert 'prompt_arguments+=(--all)' in installer


def test_installer_offers_local_and_remote_delivery_separately_from_audio() -> None:
    installer = Path("kienzlefon-installer.sh").read_text(encoding="utf-8")
    assert "Lokale Ablage in der Praxis (unverschlüsselt)" in installer
    assert "Verschlüsselte Ablage zur Abholung" in installer
    assert "In der Praxis muss ein lokaler Abholer eingerichtet werden." in installer
    assert "Audio beilegen? Bei Nein wird nur JSON ausgegeben." in installer
    assert "Anrufernummern in der lokalen JSON-Ablage anonymisieren?" in installer
    assert "configure_demo_anonymization" in installer


def test_demo_anonymization_update_skips_non_demo_with_success(tmp_path: Path) -> None:
    installer = Path("kienzlefon-installer.sh").read_text(encoding="utf-8")
    start = installer.index("configure_demo_anonymization(){")
    end = installer.index("\n}\n", start) + 3
    function = installer[start:end]
    binary_directory = tmp_path / "bin"
    binary_directory.mkdir()
    python = binary_directory / "python"
    python.write_text("#!/bin/sh\nprintf 'n\\n'\n", encoding="utf-8")
    python.chmod(0o755)
    migration = binary_directory / "kienzlefon-migration"
    migration.write_text("#!/bin/sh\nexit 99\n", encoding="utf-8")
    migration.chmod(0o755)
    script = f"""set -Eeuo pipefail
VENV={str(tmp_path)!r}
CONFIG_FILE={str(tmp_path / 'kienzlefon.toml')!r}
{function}
configure_demo_anonymization
"""

    result = subprocess.run(["bash", "-c", script], check=False)

    assert result.returncode == 0


def test_demo_anonymization_update_runs_for_demo(tmp_path: Path) -> None:
    installer = Path("kienzlefon-installer.sh").read_text(encoding="utf-8")
    start = installer.index("configure_demo_anonymization(){")
    end = installer.index("\n}\n", start) + 3
    function = installer[start:end]
    binary_directory = tmp_path / "bin"
    binary_directory.mkdir()
    python = binary_directory / "python"
    python.write_text("#!/bin/sh\nprintf 'y\\n'\n", encoding="utf-8")
    python.chmod(0o755)
    arguments = tmp_path / "migration-arguments"
    migration = binary_directory / "kienzlefon-migration"
    migration.write_text(
        f"#!/bin/sh\nprintf '%s\\n' \"$@\" > {str(arguments)!r}\n",
        encoding="utf-8",
    )
    migration.chmod(0o755)
    script = f"""set -Eeuo pipefail
VENV={str(tmp_path)!r}
CONFIG_FILE={str(tmp_path / 'kienzlefon.toml')!r}
SOURCE_TARGET={str(tmp_path)!r}
ask_yes_no() {{ printf -v "$1" 'y'; }}
{function}
configure_demo_anonymization
"""

    result = subprocess.run(["bash", "-c", script], check=False)

    assert result.returncode == 0
    assert "--demo-anonymize\ntrue\n" in arguments.read_text(encoding="utf-8")


def test_worker_uses_output_directory_group_and_restrictive_umask() -> None:
    installer = Path("kienzlefon-installer.sh").read_text(encoding="utf-8")
    assert "output_gid=\"$(stat -c '%g' -- \"$output\")\"" in installer
    assert "Group=${output_group}" in installer
    assert "UMask=0007" in installer


@pytest.mark.parametrize("asterisk_user", ["root", "asterisk"])
def test_prepare_directories_probes_inbox_for_worker_and_asterisk(tmp_path, asterisk_user):
    inbox = tmp_path / "Praxis Inbox"
    inbox.mkdir()
    existing = inbox / "vorhanden.json.enc"
    existing.write_bytes(b"Bestand")
    config = tmp_path / "kienzlefon.toml"
    config.write_text(Path("config/kienzlefon.toml.example").read_text().replace(
        "/srv/telepraxis/dahl/inbox", str(inbox)))
    (tmp_path / "bin").mkdir()
    (tmp_path / "bin/python").symlink_to(os.sys.executable)
    script = r'''
source "$1"
VENV="$2"
CONFIG_FILE="$2/kienzlefon.toml"
ps(){ printf '%s asterisk\n' "$AST_USER"; }
getent(){ [[ "$1" != group ]] || echo 'tp-dahl:x:1234:'; }
stat(){ printf '1234\n'; }
id(){ printf '%s\n' "$AST_USER"; }
install(){ :; }
setfacl(){ :; }
runuser(){
    [[ "$1" == -u ]] || exit 90
    local user="$2" group=''
    shift 2
    if [[ "$1" == -g ]]; then group="$2"; shift 2; fi
    [[ "$1" == -- ]] || exit 91
    shift
    printf '%s:%s\n' "$user" "$group"
    # Reproduce the false negative of the external test -w on Ubuntu.
    if [[ "$1" == test && "$2" == -w ]]; then return 1; fi
    "$@"
}
prepare_directories
'''
    result = subprocess.run(
        ["bash", "-c", script, "test", Path("kienzlefon-installer.sh").resolve(), tmp_path],
        env={**os.environ, "AST_USER": asterisk_user}, capture_output=True, text=True, timeout=15,
    )
    assert result.returncode == 0, result.stderr
    expected = ["root:tp-dahl"]
    if asterisk_user != "root":
        expected.append("asterisk:")
    assert result.stdout.splitlines() == expected
    assert list(inbox.iterdir()) == [existing] and existing.read_bytes() == b"Bestand"


@pytest.mark.parametrize(("kind", "error"), [
    pytest.param("read-only-permissions", 13, marks=pytest.mark.skipif(
        os.geteuid() == 0, reason="root kann lokale Modusbits übergehen")),
    ("not-directory", 20),
])
def test_inbox_probe_reports_real_filesystem_error(tmp_path, kind, error):
    inbox = tmp_path / "inbox"
    if kind == "not-directory":
        inbox.write_text("Bestand")
    else:
        inbox.mkdir(mode=0o500)
    script = r'''
source "$1"
runuser(){ shift 5; "$@"; }
check_inbox_write "$2" root tp-dahl
'''
    try:
        result = subprocess.run(
            ["bash", "-c", script, "test", Path("kienzlefon-installer.sh").resolve(), inbox],
            capture_output=True, text=True, timeout=10,
        )
    finally:
        if inbox.is_dir():
            inbox.chmod(0o700)
    assert result.returncode != 0
    assert f"Errno {error}" in result.stderr and str(inbox) in result.stderr
    assert "root:tp-dahl" in result.stderr
    if inbox.is_dir():
        assert list(inbox.iterdir()) == []
    else:
        assert inbox.read_text() == "Bestand"


@pytest.mark.parametrize("copy_specialist", [False, True])
def test_update_writer_changes_only_schedules(tmp_path: Path, copy_specialist: bool) -> None:
    target = tmp_path / "Konfiguration mit Leerzeichen.toml"
    template = Path("config/kienzlefon.toml.example").read_text(encoding="utf-8")
    # These existing weekend hours must be cleared by the empty answers.
    target.write_text(template.replace('samstag = []', 'samstag = ["10:00-12:00"]'))
    expected = tomllib.loads(target.read_text())
    opening = ["08:00-12:00", "14:00-17:00"]
    for day in expected["oeffnungszeiten"]:
        weekday = day not in ("samstag", "sonntag")
        expected["oeffnungszeiten"][day] = opening if weekday else []
        expected["telefonzeiten"][day] = ["08:00-10:00"] if weekday else []
        expected["apothekenzeiten"][day] = expected["oeffnungszeiten"][day]
        expected["fachstellenzeiten"][day] = ["09:00-11:00"] if day == "montag" else []
    if copy_specialist:
        expected["fachstellenzeiten"] = expected["oeffnungszeiten"].copy()

    answers = ["n", "08:", "25:00-26:00", "12:00-08:00", *([",".join(opening)] * 5),
               "", "", "j", "08:00-10:00", "", "", "j"]
    answers += ["j"] if copy_specialist else ["n", "09:00-11:00", *([""] * 6)]
    (tmp_path / "bin").mkdir()
    (tmp_path / "bin/python").symlink_to(os.sys.executable)
    script = r"""
unset CONFIG_FILE
source "$1"
VENV="$2"
CONFIG_FILE="$3"
collect_time_configuration
update_existing_times
"""
    result = subprocess.run(
        ["bash", "-c", script, "test", Path("kienzlefon-installer.sh").resolve(), tmp_path, target],
        input="\n".join(answers) + "\n", text=True, capture_output=True, timeout=15,
    )
    assert result.returncode == 0, result.stderr
    assert "08:" in result.stderr and "25:00-26:00" in result.stderr and "12:00-08:00" in result.stderr
    assert tomllib.loads(target.read_text()) == expected


def test_overlapping_afternoon_repeats_only_that_question(tmp_path):
    (tmp_path / "bin").mkdir()
    (tmp_path / "bin/python").symlink_to(os.sys.executable)
    script = 'source "$1"; VENV="$2"; collect_opening_schedule; echo "$KZF_OPEN_MONTAG|$KZF_OPEN_DIENSTAG"'
    answers = ["j", "", "08:00-12:00", "11:00-13:00", "14:00-17:00", *([""] * 6)]
    result = subprocess.run(
        ["bash", "-c", script, "test", Path("kienzlefon-installer.sh").resolve(), tmp_path],
        input="\n".join(answers) + "\n", text=True, capture_output=True, timeout=15,
    )
    assert result.returncode == 0, result.stderr
    assert "Ueberlappende Zeitraeume" in result.stderr
    assert "08:00-12:00,14:00-17:00|08:00-12:00" in result.stdout


def test_interrupted_repair_preserves_configuration(tmp_path):
    target = tmp_path / "zeiten.toml"
    original = Path("config/kienzlefon.toml.example").read_text().replace('montag = []', 'montag = ["08:"]')
    target.write_text(original)
    result = subprocess.run(
        [os.sys.executable, "-m", "kienzlefon.installer_times", "repair", target],
        input="08:00-12:00\n", text=True, capture_output=True, timeout=10,
    )
    assert result.returncode != 0
    assert target.read_text() == original


def test_queue_number_dialog_after_repair_of_saved_monday(app_config, tmp_path):
    target = app_config.source
    target.write_text(target.read_text().replace('[oeffnungszeiten]\nmontag = []',
                                                 '[oeffnungszeiten]\nmontag = ["08:"]'))
    (tmp_path / "bin").mkdir()
    (tmp_path / "bin/python").symlink_to(os.sys.executable)
    script = r"""
source "$1"
VENV="$2"
CONFIG_FILE="$3"
update_existing_times repair
collect_direct_numbers
update_existing_direct_numbers
"""
    answers = ["08:00-12:00", "j", "49233190001", "test-queue", "test-secret-queue",
               "sip.example.test", "", "", "", "n"]
    result = subprocess.run(
        ["bash", "-c", script, "test", Path("kienzlefon-installer.sh").resolve(), tmp_path, target],
        input="\n".join(answers) + "\n", text=True, capture_output=True, timeout=15,
    )
    assert result.returncode == 0, result.stderr
    data = tomllib.loads(target.read_text())
    assert data["oeffnungszeiten"]["montag"] == ["08:00-12:00"]
    queue = data["sip_direkte_queue"]
    assert queue["aktiv"] and queue["rufnummer"] == "49233190001"
    assert queue["expiration"] == 300 and queue["outbound_proxy"] == ""
    assert not queue["ausgehend_verwenden"] and not data["sip_rotes_telefon"]["aktiv"]


def test_installer_checks_wav16_and_loudnorm_support() -> None:
    installer = Path("kienzlefon-installer.sh").read_text(encoding="utf-8")
    assert "ffmpeg_supports_filter loudnorm" in installer
    assert "ffmpeg -hide_banner -filters 2>/dev/null | grep -q" not in installer
    assert "core show file formats" in installer
    assert "Aufnahmeformat wav16" in installer


def test_prompt_workers_can_update_private_queue_digit_directory() -> None:
    installer = Path("kienzlefon-installer.sh").read_text(encoding="utf-8")
    web_installer = Path("kienzlefon-webinterface-installer.sh").read_text(
        encoding="utf-8"
    )
    assert 'queue_digits="${prompts%/*}/de_kienzlefon/digits"' in installer
    assert 'QUEUE_DIGITS_DIR="${PROMPTS_DIR%/*}/de_kienzlefon/digits"' in web_installer
    assert "${QUEUE_DIGITS_DIR}" in web_installer.split("ReadWritePaths=", 1)[1]


def test_asterisk_format_check_is_safe_with_pipefail() -> None:
    installer = Path("kienzlefon-installer.sh").read_text(encoding="utf-8")
    start = installer.index("asterisk_supports_format(){")
    end = installer.index("\n}\n", start) + 3
    function = installer[start:end]
    script = f"""set -o pipefail
asterisk() {{
  printf '%s\\n' \\
    'Format     Name       Extensions' \\
    '------     ----       ----------' \\
    'slin16     wav16      wav16'
}}
{function}
asterisk_supports_format wav16
"""
    result = subprocess.run(["bash", "-c", script], check=False)
    assert result.returncode == 0


def test_music_on_hold_check_accepts_real_syntax_and_rejects_missing_module() -> None:
    installer = Path("kienzlefon-installer.sh").read_text(encoding="utf-8")
    start = installer.index("asterisk_supports_music_on_hold(){")
    end = installer.index("\n}\n", start) + 3
    function = installer[start:end]

    success = subprocess.run(
        [
            "bash", "-c",
            f"""asterisk() {{ printf '%s\\n' '[Syntax]' 'MusicOnHold(class)'; }}
{function}
asterisk_supports_music_on_hold
""",
        ],
        check=False,
    )
    missing = subprocess.run(
        [
            "bash", "-c",
            f"""asterisk() {{ printf '%s\\n' 'No application MusicOnHold registered.'; }}
{function}
asterisk_supports_music_on_hold
""",
        ],
        check=False,
    )

    assert success.returncode == 0
    assert missing.returncode != 0


def test_ffmpeg_filter_check_is_safe_with_pipefail() -> None:
    installer = Path("kienzlefon-installer.sh").read_text(encoding="utf-8")
    start = installer.index("ffmpeg_supports_filter(){")
    end = installer.index("\n}\n", start) + 3
    function = installer[start:end]
    script = f"""set -o pipefail
ffmpeg() {{
  printf '%s\\n' 'Filters:' ' ... loudnorm          A->A       EBU R128'
}}
{function}
ffmpeg_supports_filter loudnorm
"""
    result = subprocess.run(["bash", "-c", script], check=False)
    assert result.returncode == 0


def test_installer_explains_model_choices_and_ram_warning() -> None:
    installer = Path("kienzlefon-installer.sh").read_text(encoding="utf-8")
    assert "etwa dreimal so schnell wie large-v3" in installer
    assert "Mit 8 GB ist die Verwendung beider Modelle moeglich, aber nicht empfohlen" in installer
    assert "Beide Modelle trotzdem verwenden?" in installer
    assert "Whisper-Modell fuer Vor- und Nachnamen" in installer
    assert "Whisper-Modell fuer Medikamente und Wirkstoffe" in installer
    assert "Whisper-Modell fuer alle uebrigen Aufnahmen" in installer


def test_installer_asks_for_red_phone_and_explains_special_queue() -> None:
    installer = Path("kienzlefon-installer.sh").read_text(encoding="utf-8")
    assert "Wird ein rotes Telefon verwendet?" in installer
    assert "Ohne rotes Telefon klingelt die Rufgruppe ROT sofort" in installer
    assert "besetzt, nicht erreichbar oder nicht angenommen" in installer
    assert "gelten die ROT-Mitgliedschaften aus der Administration" in installer
    assert "Sollen zusaetzliche Nebenstellen in der Sonderqueue mitklingeln?" in installer


def test_special_queue_updater_validates_known_additional_extensions(tmp_path: Path) -> None:
    installer = Path("kienzlefon-installer.sh").read_text(encoding="utf-8")
    marker = "# kienzlefon installer special queue updater"
    start = installer.index(marker)
    end = installer.index("\nPY\n", start)
    updater = tmp_path / "special_queue_updater.py"
    updater.write_text(installer[start:end] + "\n", encoding="utf-8")

    source = Path("config/kienzlefon.toml.example").read_text(encoding="utf-8")
    source = source.replace("nebenstellen = []", 'nebenstellen = ["300", "301"]', 1)
    source = source.replace("passwoerter = []", 'passwoerter = ["secret-300", "secret-301"]', 1)
    target = tmp_path / "kienzlefon.toml"
    target.write_text(source, encoding="utf-8")
    environment = dict(os.environ)
    environment.update(
        {
            "CONFIG_FILE": str(target),
            "KZF_RED_ENABLED": "n",
            "KZF_SPECIAL_MEMBERS": "300,301",
        }
    )
    subprocess.run([os.sys.executable, str(updater)], check=True, env=environment)
    with target.open("rb") as handle:
        result = tomllib.load(handle)
    assert result["ivr"]["rotes_telefon_aktiv"] is False
    assert result["sonderqueue"]["zusaetzliche_nebenstellen"] == ["300", "301"]


def test_additional_extension_updater_preserves_following_toml_sections(tmp_path: Path) -> None:
    installer = Path("kienzlefon-installer.sh").read_text(encoding="utf-8")
    marker = "# kienzlefon installer extension updater"
    start = installer.index(marker)
    end = installer.index("\nPY\n", start)
    updater = tmp_path / "extension_updater.py"
    updater.write_text(installer[start:end] + "\n", encoding="utf-8")
    target = tmp_path / "kienzlefon.toml"
    target.write_text(Path("config/kienzlefon.toml.example").read_text(encoding="utf-8"))
    environment = dict(os.environ)
    environment.update({"CONFIG_FILE": str(target), "KZF_EXTRA_COUNT": "2"})

    subprocess.run([os.sys.executable, str(updater)], check=True, env=environment)
    with target.open("rb") as handle:
        result = tomllib.load(handle)
    assert result["zusaetzliche_nebenstellen"]["nebenstellen"] == ["300", "301"]
    assert len(result["zusaetzliche_nebenstellen"]["passwoerter"]) == 2
    assert result["sonderqueue"]["name"] == "kienzlefon-sonder"
    assert result["wahlregeln"]["landesvorwahl"] == "49"


@pytest.mark.parametrize('installed,mode,expected_prompts', [
    (True, 'musik', ['install:j', 'mode:2']),
    (True, 'klingelzeichen', ['install:j', 'mode:1']),
    (False, 'klingelzeichen', ['install:n']),
])
def test_music_installer_defaults_and_existing_choices(tmp_path, installed, mode, expected_prompts):
    source = Path('kienzlefon-installer.sh').read_text()
    start = source.index('configure_hold_music(){')
    end = source.index('\ninstall_hold_music(){', start)
    bin_dir = tmp_path / 'bin'
    bin_dir.mkdir()
    (bin_dir / 'python').symlink_to(os.sys.executable)
    config = tmp_path / 'config.toml'
    config.write_text('[wartemusik]\ninstalliert = ' + str(installed).lower() + '\nmodus = "' + mode + '"\n')
    script = ('set -euo pipefail\n'
              'ask_yes_no(){ printf "install:%s\\n" "$3"; if [[ "$3" == j ]]; then printf -v "$1" y; else printf -v "$1" n; fi; }\n'
              'ask_value(){ printf "mode:%s\\n" "$3"; printf -v "$1" "%s" "$3"; }\n'
              + source[start:end] + '\nconfigure_hold_music\n')
    env = {**os.environ, 'VENV': str(tmp_path), 'CONFIG_FILE': str(config)}
    for _ in range(2):
        result = subprocess.run(['bash', '-c', script], env=env, capture_output=True, text=True)
        assert result.returncode == 0, result.stderr
        prompts = [line for line in result.stdout.splitlines() if line.startswith(('install:', 'mode:'))]
        assert prompts == expected_prompts
        assert tomllib.loads(config.read_text())['wartemusik'] == {'installiert': installed, 'modus': mode}


@pytest.mark.parametrize("mode", ["neu", "update", "update-defekte-zeit", "neukonfiguration"])
def test_configuration_dialog_always_offers_direct_lines_commander_and_audio(app_config, tmp_path, mode):
    import shlex

    root = Path.cwd()
    cfg = app_config.source
    token_file = cfg.parent / "commander-token-192.0.2.42"
    previous_token = "test-token-vor-update"
    new_token = "test-token-neu.42"
    if mode == "neu":
        cfg.unlink()
    else:
        token_file.write_text(previous_token + "\n")
        token_file.chmod(0o600)
        text = cfg.read_text().replace('audio_beilegen = false', 'audio_beilegen = true')
        # Use a working, existing second registration.
        text = text.replace('[sip_rotes_telefon]\naktiv = false\nrufnummer = ""\nbenutzer = ""\npasswort = ""\ndomain = ""',
                            '[sip_rotes_telefon]\naktiv = true\nrufnummer = "491234"\nbenutzer = "test"\npasswort = "old-rot"\ndomain = "sip.example.test"')
        if mode == "update-defekte-zeit":
            text = text.replace('[oeffnungszeiten]\nmontag = []', '[oeffnungszeiten]\nmontag = ["08:"]')
            assert tomllib.loads(text)["oeffnungszeiten"]["montag"] == ["08:"]
        cfg.write_text(text)
        assert tomllib.loads(text)["sip_rotes_telefon"]["passwort"] == "old-rot"
    binary = tmp_path / "bin"
    binary.mkdir()
    python = shlex.quote(os.sys.executable)
    for name, cmd in {"python": python, "kienzlefon-migration": python + " -c 'from kienzlefon.cli import migrate_main; migrate_main()'"}.items():
        wrapper = binary / name
        wrapper.write_text(f'#!/bin/sh\nexec {cmd} "$@"\n')
        wrapper.chmod(0o755)
    script = r"""
source "$1"
CONFIG_DIR="$2"; CONFIG_FILE="$3"; VENV="$2"; SOURCE_TARGET="$4"; MODE="$5"; PUBLIC_KEY_FILE="$6"
KFX_PHONE_IN_SIP_NUMBER=4912345
KFX_ENV="$2/basis.env"
cat > "$KFX_ENV" <<'ENV'
KFX_PHONE_IN_SIP_NUMBER=4912345
KFX_PHONE_IN_SIP_DOMAIN=sip.example.org
KFX_PHONE_IN_SIP_USER=foo
KFX_PHONE_IN_SIP_PASSWORD=bar
KFX_PHONE_ENDPOINT_201_PASSWORD=test201
KFX_PHONE_ENDPOINT_202_PASSWORD=test202
KFX_PHONE_ENDPOINT_203_PASSWORD=test203
ENV
chown(){ :; }
ask_yes_no(){
  printf 'Frage %s | %s\n' "$2" "$3"
  local answer=n
  case "$2" in
    Vorhandene*Kienzlefon-Konfiguration*) [[ "$MODE" != update* ]] || answer=y ;;
    Gespeicherten*Kienzledoku-Commander-Token*) [[ "$MODE" != update ]] || answer=y ;;
    Zeitprofile\ jetzt*) [[ "$MODE" == update-defekte-zeit ]] || answer=y ;;
    Audio\ beilegen*) [[ "$MODE" != neu ]] || answer=y ;;
    Der\ lokale\ Praxis-Abholer*|Beide\ Modelle*) answer=y ;;
    *) [[ "$3" != j ]] || answer=y ;;
  esac
  printf -v "$1" '%s' "$answer"
}
ask_value(){
  printf 'Frage %s | %s\n' "$2" "${3-}"
  local answer="${3-}"
  case "$2" in
    "Auswahl (1 oder 2)") [[ "$MODE" == neu ]] || answer=1 ;;
    IP-Adresse*Commanders*) answer=192.0.2.42 ;;
    Ortsvorwahl*) answer=02331 ;;
    Lokale\ Praxisrufnummer*) answer=123456 ;;
    Gemeinsame\ Vormittagsoeffnungszeit*) answer=08:00-12:00 ;;
  esac
  printf -v "$1" '%s' "$answer"
}
collect_configuration
"""
    answers = {
        "neu": new_token + "\n",
        "update": "",
        "neukonfiguration": new_token + "\n",
        "update-defekte-zeit": "\n08:\n08:00-12:00\n",
    }
    result = subprocess.run(
        ["bash", "-c", script, "dialog", root / "kienzlefon-installer.sh", tmp_path, cfg,
         root, mode, app_config.telepraxis.public_key],
        env={**os.environ, "PYTHONPATH": str(root)}, capture_output=True, text=True, timeout=40,
        input=answers[mode] + "n\n",
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.count("Weitere Eingangsrufnummer einrichten?") == 1
    lines = tomllib.loads(cfg.read_text())["telefonie"]["lines"]
    assert {line["id"] for line in lines} == ({"main"} if mode == "neu" else {"main", "direct-red"})
    assert result.stdout.count("Frage IP-Adresse des kienzledoku-Commanders") == 1
    assert f"Audio beilegen? Bei Nein wird nur JSON ausgegeben. | {'n' if mode == 'neu' else 'j'}" in result.stdout
    data = tomllib.loads(cfg.read_text())
    if mode == "update-defekte-zeit":
        assert result.stdout.count("[oeffnungszeiten].montag korrigieren") == 2
        assert data["oeffnungszeiten"]["montag"] == ["08:00-12:00"]
    assert data["whisper"]["commander_ip"] == "192.0.2.42"
    for token in (new_token, previous_token):
        assert token not in result.stdout + result.stderr + cfg.read_text()
    if mode == "update-defekte-zeit":
        assert not token_file.exists()
    else:
        assert token_file.read_text().strip() == (previous_token if mode == "update" else new_token)
        assert token_file.stat().st_mode & 0o777 == 0o600
    assert data["telepraxis"]["demo"] is (mode != "neu")
    assert data["telepraxis"]["audio_beilegen"] is (mode == "neu")
    assert ("Frage Der lokale Praxis-Abholer" in result.stdout) is (mode == "neu")
    if mode != "neu":
        assert data["sip_rotes_telefon"]["passwort"] == "old-rot"


def test_installer_keeps_web_disabled_commander_and_ip_on_enter(app_config, tmp_path):
    cfg = app_config.source
    address = "192.0.2.42"
    text = cfg.read_text().replace('commander_ip = ""', f'commander_ip = "{address}"')
    cfg.write_text(text.replace("commander_aktiv = true", "commander_aktiv = false"))
    (tmp_path / "bin").mkdir()
    (tmp_path / "bin/python").symlink_to(os.sys.executable)
    script = '''
source "$1"
CONFIG_FILE="$2"
VENV="$3"
collect_commander_configuration
printf '%s %s' "$KZF_COMMANDER_ENABLED" "$KZF_COMMANDER_IP"
'''
    result = subprocess.run(["bash", "-c", script, "test", "./kienzlefon-installer.sh", cfg, tmp_path],
                            input="\n", capture_output=True, text=True, check=True)
    assert result.stdout == "false " + address


def test_endpoint_credentials_are_separate_from_provider_configuration(app_config, capsys, tmp_path, monkeypatch):
    from kienzlefon.installer_sip import print_accounts
    path = tmp_path / "pjsip.conf"
    path.write_text("[201-auth]\nusername=201\npassword=alpha\\;beta; Kommentar\n"
                    "[provider-auth]\nusername=trunk\npassword=trunk-secret\n")
    monkeypatch.setenv("KFX_PHONE_COUNT", "2")
    monkeypatch.setenv("KFX_PHONE_ENDPOINT_202_PASSWORD", "local-secret")
    print_accounts(app_config.source, path)
    output = capsys.readouterr().out
    assert all(value in output for value in ("201", "alpha;beta", "202", "local-secret", "test-red-secret"))
    assert "trunk-secret" not in output and "Kommentar" not in output


def test_number_dialog_reprompts_when_basis_number_uses_another_format(app_config, tmp_path):
    script = r'''
source "$1"
VENV="$2"
CONFIG_FILE="$3"
KZF_AREA_CODE=02331
KFX_PHONE_IN_SIP_NUMBER=49233190008
KFX_FAX_DID=49233190000
collect_direct_numbers
update_existing_direct_numbers
'''
    (tmp_path / "bin").mkdir()
    (tmp_path / "bin/python").symlink_to(os.sys.executable)
    answers = ["j", "0233190008", "90000", "49233190009", "", "queue-secret", "sip.1und1.de", "", "", "",
               "j", "0049233190009", "49233190010", "", "red-secret", "sip.1und1.de", "", "", ""]
    result = subprocess.run(["bash", "-c", script, "test", Path("kienzlefon-installer.sh").resolve(),
                             tmp_path, app_config.source], input="\n".join(answers) + "\n",
                            capture_output=True, text=True, timeout=15)
    assert result.returncode == 0, result.stderr
    assert result.stderr.count("bereits belegt") == 3
    data = tomllib.loads(app_config.source.read_text())
    assert data["sip_direkte_queue"]["rufnummer"] == "49233190009"
    assert data["sip_rotes_telefon"]["rufnummer"] == "49233190010"


def test_installer_activates_local_routing_and_reuses_an_existing_setup(app_config, tmp_path):
    from kienzlefon.config import load_config
    binary = tmp_path / "bin"
    binary.mkdir()
    (binary / "python").symlink_to(os.sys.executable)
    setup = binary / "kienzlefon-control-setup"
    setup.write_text('#!/bin/sh\nexec "$(dirname "$0")/python" -m kienzlefon.control_setup "$@"\n')
    setup.chmod(0o755)
    script = r'''
source "$1"
VENV="$2"
CONFIG_FILE="$3"
collect_statistics_configuration
configure_local_routing
'''
    command = ["bash", "-c", script, "test", Path("kienzlefon-installer.sh").resolve(), tmp_path, app_config.source]
    for answers, enabled in (("praxis.test\nn\n", False), ("praxis.test\nj\npraxis-test\n", True), ("", True)):
        result = subprocess.run(command, input=answers, text=True, capture_output=True, timeout=10)
        assert result.returncode == 0, result.stderr
        loaded = load_config(app_config.source)
        assert loaded.control_api.enabled is enabled
        if enabled:
            assert loaded.control_api.pbx_id == "praxis-test"
            assert loaded.control_api.bind == "127.0.0.1"
