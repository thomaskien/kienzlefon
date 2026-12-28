"""Lokale Aktivierung mit gesichertem Stand, Prozesssperre und Wiederanlauf."""
from __future__ import annotations

import fcntl
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import tomllib
from contextlib import contextmanager
from pathlib import Path

from fon_modul import Fehler, check, files, package, read_json

WORKER = "kienzlefon-worker.service"
CONTROL = "kienzlefon-control.service"
AI = "kienzlefon-admission-listener.service"
WEB = "kienzlefon-webinterface.service"
REFRESH_PATH = "kienzlefon-webinterface-refresh.path"
PATHS = ("kienzlefon-webinterface-worker.path", REFRESH_PATH)
UNITS = (WORKER, AI, CONTROL, WEB, *PATHS)
# The bootstrap runs before the new Python package is installed. Use the same
# selection for the rollback snapshot and the differential generation below.
UPDATE_PROMPTS = (
    "callback_direct", "callback_full", "callback_timeout", "no_selection_closed",
    "menu_open", "menu_closed", "opening_hours_choice", "pharmacy_access",
    "specialist_access", "submenu_five", "medication_choice", "more_concern", "concern_types",
)
DIALOG = {
    "zustellung": "Praxis-App, Verschlüsselung und Audio",
    "telefonie": "Eingangsrufnummern ergänzen",
    "gruppen": "Lokale Rufgruppenverwaltung einrichten",
    "zeiten": "Zeitprofile ändern",
    "spracherkennung": "Sprachmodelle und Commander",
    "ansagen": "Sprachausgabe und Stimme",
    "wartemusik": "Wartemusik",
    "ki": "KI-Telefone und Anbindung",
    "middleware": "Bestehende Middleware-Verbindung bearbeiten",
    "t2med": "T2med Control v2, Netzwerkschnittstelle und Kopplungscode",
    "web": "Webadministration ergänzen",
}


def sync_dir(directory):
    fd = os.open(directory, os.O_DIRECTORY | os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def atomic(path, value):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as out:
        temp = Path(out.name)
        try:
            out.write((json.dumps(value, sort_keys=True, ensure_ascii=False) + "\n").encode())
            out.flush()
            os.fsync(out.fileno())
            os.replace(temp, path)
            sync_dir(path.parent)
        finally:
            temp.unlink(missing_ok=True)


def private_directory(path):
    path.mkdir(parents=True, mode=0o700, exist_ok=True)
    check(not path.is_symlink() and path.is_dir() and path.stat().st_uid == os.geteuid()
          and not path.stat().st_mode & 0o022, "Unsicheres Verwaltungsverzeichnis.", 6)


def copy_file(source, dest):
    """Preserve owners, ACLs and modes on Linux, also for keys and symlinks."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
        target = Path(tmp) / "copy"
        subprocess.run(["cp", "-a", "--", str(source), str(target)], check=True)
        os.replace(target, dest)
    sync_dir(dest.parent)


def changes(old, new):
    effects = []
    def flag(data, section, key):
        return data.get(section, {}).get(key, False)
    for section, key, warning in [
        ("middleware", "aktiv", "Die Middleware verliert ihre AMI-Verbindung zur Telefonanlage."),
        ("middleware", "namensaufloesung", "Die Middleware liefert vor dem Klingeln keine Anrufernamen mehr."),
        ("middleware", "click_to_dial", "Wahlaufträge über die bisherige Middleware entfallen."),
        ("ki_integration", "aktiv", "KI-Anrufe und die KI-Nebenstellen stehen nicht mehr zur Verfügung."),
        ("wartemusik", "installiert", "Wartemusik und interne Hörprobe entfallen."),
        ("telepraxis", "audio_beilegen", "Neue Vorgänge enthalten keine Gesprächsaufnahme mehr."),
        ("telepraxis", "anrufernummern_anonymisieren", "Anrufernummern werden nicht mehr anonymisiert."),
        ("control_api", "enabled", "Die externe Telefonie- und Rufgruppensteuerung entfällt."),
    ]:
        if flag(old, section, key) and not flag(new, section, key):
            effects.append(warning)
    if (flag(old, "middleware", "aktiv") and old.get("middleware", {}).get("quell_ip")
            and flag(old, "middleware", "quell_ip") != flag(new, "middleware", "quell_ip")):
        effects.append("Der bisherige Middleware-Rechner kann seinen AMI-Zugriff verlieren.")
    if flag(old, "telepraxis", "demo") != flag(new, "telepraxis", "demo"):
        effects.append("Die Verschlüsselung entfällt. Neue Vorgänge liegen im lokalen Posteingang im Klartext."
                       if flag(new, "telepraxis", "demo") else
                       "Die Direktablage entfällt. Neue Vorgänge benötigen Abholung und Entschlüsselung.")
    if flag(old, "wartemusik", "modus") == "musik" and flag(new, "wartemusik", "modus") != "musik":
        effects.append("Wartende hören künftig Klingelzeichen statt Musik.")
    def commander(cfg):
        return cfg.get("whisper", {}).get("commander_aktiv", True) and flag(cfg, "whisper", "commander_ip")
    if commander(old) and not commander(new):
        effects.append("Der Commander wird deaktiviert. Spracherkennung läuft lokal.")
    if set(flag(old, "middleware", "nebenstellen") or []) - set(flag(new, "middleware", "nebenstellen") or []):
        effects.append("Bisher freigegebene Nebenstellen verlieren ihre Middleware-Schaltrechte.")
    if (flag(old, "ki_integration", "anzahl_nebenstellen") or 0) > (flag(new, "ki_integration", "anzahl_nebenstellen") or 0):
        effects.append("Entfernte KI-Nebenstellen können keine weiteren Gespräche annehmen.")
    return effects


def confirm(effects):
    for text in effects:
        answer = input(text + " Diese Abschaltung ausdrücklich bestätigen? [j/N] ")
        check(answer.strip().casefold() in {"ja", "j", "yes", "y"}, "Änderung abgebrochen.", 2)


def choice(before):
    print("Kienzlefon konfigurieren")
    entries = [name for name in DIALOG if name != "web" or not before["funktionen"]["webadministration"]]
    for i, key in enumerate(entries, 1):
        print(f"  {i}  {DIALOG[key]}")
    value = input("Auswahl (Enter zum Abbrechen): ").strip()
    check(value in {str(n) for n in range(1, len(entries) + 1)}, "Konfiguration abgebrochen.", 2)
    return entries[int(value) - 1]


@contextmanager
def locked(system):
    private_directory(system.registry)
    fd = os.open(system.registry / ".kienzlefon.lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise Fehler("Ein weiterer Fon-Lauf ist aktiv.", 4) from None
        yield
    finally:
        os.close(fd)


class Wechsel:
    def __init__(self, system):
        self.s = system
        self.journal = system.pending / "stand.json"
        self.live = system.opt / "venv/bin"
        self.action = {}
        self.topic = ""
        self.env = {k: v for k, v in os.environ.items()
                    if not k.startswith(("KZF_", "PYTHON")) and k not in {"KIENZLE_PLAN", "BASH_ENV", "ENV"}}
        self.env.update(PYTHONDONTWRITEBYTECODE="1", LC_ALL="C.UTF-8")

    def command(self, *args, quiet=False):
        result = subprocess.run(list(map(str, args)), env=self.env, cwd=self.s.root,
                                stdout=subprocess.DEVNULL if quiet else None)
        if result.returncode:
            code = result.returncode if result.returncode in (2, 4) and str(args[0]) == "bash" else 1
            raise Fehler(f"Schritt {Path(args[0]).name} fehlgeschlagen.", code)

    def shell(self, step, *args):
        self.command("bash", self.s.base / "scripts/fon_dialog.sh", self.s.base, step,
                     self.action.get("zustellung", ""), self.action.get("praxis", ""),
                     "y" if self.action.get("t2med") else "n", *args)

    def states(self):
        states = {}
        for unit in UNITS:
            result = subprocess.run(["systemctl", "show", unit, "-p", "LoadState", "-p", "ActiveState",
                                     "-p", "UnitFileState"], text=True, capture_output=True, timeout=15)
            data = dict(row.split("=", 1) for row in result.stdout.splitlines() if "=" in row)
            if data.get("LoadState") == "not-found":
                continue
            check(not result.returncode and data.get("LoadState") in {"loaded", "masked"}
                  and data.get("ActiveState") in {"active", "inactive", "failed"},
                  f"Dienstzustand von {unit} ist nicht stabil.", 4)
            states[unit] = [data["ActiveState"] == "active", data["UnitFileState"]]
        for task in ("worker", "refresh"):
            result = subprocess.run(["systemctl", "is-active", f"kienzlefon-webinterface-{task}.service"],
                                    capture_output=True, text=True, timeout=15)
            check(result.stdout.strip() not in {"active", "activating", "deactivating"},
                  "Webadministration verarbeitet noch einen Auftrag.", 4)
        return states

    def protected(self):
        s = self.s
        paths = {s.registration, s.web / "admin.php", s.web / "kienzlefon-defaults.toml",
                 s.root / "usr/local/bin/kienzlefon-google-tts-generate",
                 s.root / "usr/lib/tmpfiles.d/kienzlefon-webinterface.conf",
                 s.root / "etc/apache2/sites-available/kienzlefon-webinterface.conf",
                 s.root / "etc/apache2/sites-enabled/kienzlefon-webinterface.conf",
                 s.root / "etc/nginx/sites-available/kienzlefon-webinterface",
                 s.root / "etc/nginx/sites-enabled/kienzlefon-webinterface"}
        for service in (*UNITS, "kienzlefon-webinterface-worker.service", "kienzlefon-webinterface-refresh.service"):
            paths.add(s.units / service)
        for name in ("ansagen", "config", "status", "asterisk", "fehler", "migration"):
            paths.add(s.root / "usr/local/sbin" / ("kienzlefon-" + name))
        paths.update(s.etc / name for name in ("manager.conf", "modules.conf", "musiconhold.conf",
                                              "queuerules.conf", "rtp.conf"))
        paths.update(s.etc.glob("*.conf"))
        paths.update(p for p in s.cfg.parent.glob("*") if p.is_file() or p.is_symlink())
        return paths

    def snapshot(self, work, before):
        paths = self.protected()
        if self.topic == "update":
            # Cover exactly the audio files generated by this update, including
            # absent files which need to disappear on rollback.
            audio = self.s.config().get("pfade", {})
            for key, suffixes in (("ansagen_master", ("wav",)), ("ansagen", ("sln16", "g722", "alaw", "ulaw"))):
                if key not in audio:
                    continue
                directory = Path(audio[key])
                check(".." not in directory.parts, "Ungültiger Ansagenpfad.")
                base = self.s.root / directory.relative_to("/") if directory.is_absolute() else self.s.cfg.parent / directory
                if key == "ansagen_master":
                    paths.add(base / "manifest.json")
                for prompt in UPDATE_PROMPTS:
                    paths.update(base / f"{prompt}.{suffix}" for suffix in suffixes)
        backup = work / "sicherung"
        backup.mkdir(mode=0o700)
        for path in paths:
            if path.exists() or path.is_symlink():
                dest = backup / path.relative_to(self.s.root)
                copy_file(path, dest)
        return dict(version=1, phase="aktivierung", vorher=before, dienste=self.states(),
                    programm=self.action["aktion"] != "konfigurieren",
                    vorhanden=[name for name in ("src", "venv") if os.path.lexists(self.s.opt / name)],
                    work=work.name, dateien=[str(p.relative_to(self.s.root)) for p in sorted(paths)])

    def publish(self, configuration):
        candidate = configuration / self.s.cfg.name
        # The dialog runs on copies. Only write the exact files owned by that dialog.
        owned = {
            "rolle": {"telepraxis-public.pem", ".middleware-rotate"},
            "zustellung": {"telepraxis-public.pem"},
            "middleware": {".middleware-rotate"},
            "ansagen": {"google-tts.conf"},
        }.get(self.topic, set())
        if self.topic in {"rolle", "middleware"}:
            owned.update({"control-link.json", "control-invite.json"})
            owned.update(path.name for path in configuration.glob("control-tls-*.pem"))
        for path in configuration.iterdir():
            if path.name in owned or (self.topic == "spracherkennung" and path.name.startswith("commander-token-")):
                dest = self.s.cfg.parent / path.name
                if not dest.exists() or dest.read_bytes() != path.read_bytes():
                    check(not path.is_symlink() and not dest.is_symlink(), "Unsicherer Zielpfad.")
                    copy_file(path, dest)
        if self.topic == "middleware" and not (configuration / ".middleware-rotate").exists():
            (self.s.cfg.parent / ".middleware-rotate").unlink(missing_ok=True)
        if self.topic == "spracherkennung":
            for path in self.s.cfg.parent.glob("commander-token-*"):
                if not (configuration / path.name).exists():
                    path.unlink()
        if self.s.cfg.read_bytes() != candidate.read_bytes():
            info = self.s.cfg.stat()
            os.chown(candidate, info.st_uid, info.st_gid)
            candidate.chmod(info.st_mode & 0o777)
            copy_file(candidate, self.s.cfg)

    def prepare_program(self, work):
        source, venv = work / "src", work / "venv"
        source.mkdir(mode=0o755)
        for name in files(self.s.base, package(self.s.base)):
            path = source / name
            path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(self.s.base / name, path)
        self.command("python3", "-Im", "venv", venv)
        python = venv / "bin/python"
        self.command(python, "-Im", "pip", "install", "--disable-pip-version-check", source)
        self.command(python, "-Im", "pip", "check")
        self.command(python, "-IBc", "import av, faster_whisper, piper, kienzlefon; import sys; "
                     "assert kienzlefon.__version__ == sys.argv[1]", package(self.s.base)["version"])
        for entry in tomllib.loads((source / "pyproject.toml").read_text())["project"]["scripts"]:
            check(os.access(venv / "bin" / entry, os.X_OK), f"Programmeinstieg {entry} fehlt.")
        return venv / "bin"

    def stage_configuration(self, config, commands):
        s = self.s
        original = s.config()
        candidate = config / s.cfg.name
        if self.topic == "update":
            # Use the new runtime to validate the old configuration at its original
            # relative depth. The public key and all opt-in services stay in place.
            self.command(commands / "python", "-IBc",
                         "from pathlib import Path; import sys; from kienzlefon.migration import migrate_config; "
                         "from kienzlefon.installer_directory import configure; "
                         "c,t,e=map(Path,sys.argv[1:]); migrate_config(c,t,preserve=True); configure(c,e,migrate_only=True)",
                         candidate, s.base / "config/kienzlefon.toml.example", s.env)
        else:
            self.shell("dialog", candidate, self.topic)
        if tomllib.loads(candidate.read_text()).get("middleware", {}).get("aktiv"):
            self.command(commands / "python", "-IBc",
                         "from pathlib import Path; import sys; from kienzlefon.control_transition import prepare_control; "
                         "prepare_control(Path(sys.argv[1]))", candidate)
        updated = tomllib.loads(candidate.read_text())
        self.s.binding(updated)
        staged_key = config / "telepraxis-public.pem"
        raw = candidate.read_bytes()
        try:
            if (self.topic in {"zustellung", "rolle"} and staged_key.exists()
                    and updated["telepraxis"].get("public_key") == "/etc/kienzlefon/telepraxis-public.pem"):
                self.command(commands / "python", "-IBc",
                             "from pathlib import Path; import sys; from kienzlefon.migration import set_string; "
                             "set_string(Path(sys.argv[1]),'telepraxis','public_key',sys.argv[2])", candidate, staged_key)
            self.command(commands / "kienzlefon-config", "--config", candidate, quiet=True)
        finally:
            if candidate.read_bytes() != raw:
                candidate.write_bytes(raw)
        self.command(commands / "kienzlefon-transfer-setup", "preflight", "--config", candidate)
        self.command(commands / "kienzlefon-queue-setup", "preflight", "--config", candidate)
        effects = changes(original, updated)
        if self.topic == "update":
            for section, entries in original.items():
                if isinstance(entries, dict):
                    def preserved(key, value):
                        if updated[section].get(key) == value:
                            return key in updated[section]
                        if (section, key) == ("telefonie", "phones"):
                            return updated[section].get(key) == [
                                {k: v for k, v in row.items() if k != "client_ids"} for row in value]
                        if section == "routing_policy" and key in {"workplace_mode", "workplace_ids", "routing_allowlist"}:
                            return key not in updated[section]
                        if (section, key) == ("ansagen", "no_selection_closed"):
                            default = tomllib.loads((s.base / "config/kienzlefon.toml.example").read_text())[section][key]
                            return (updated[section].get(key) == default and
                                    "Ich werde jetzt eine Nachricht für die Praxis aufnehmen. " + value == default)
                        return (updated.get("middleware", {}).get("aktiv") and not value
                                and (section, key) in {("control_api", "enabled"), ("control_api", "pbx_id"),
                                                      ("anrufstatistik", "pbx_id")})
                    check(all(preserved(key, value) for key, value in entries.items()),
                          "Migration würde vorhandene Einstellungen überschreiben.")
                else:
                    check(updated.get(section) == entries, "Migration würde vorhandene Einstellungen überschreiben.")
            check(not effects, "Migration würde eine vorhandene Funktion deaktivieren.")
        if self.topic == "middleware" and (config / ".middleware-rotate").exists():
            effects.append("Das bisherige AMI-Secret wird ungültig. Die Middleware muss neu verbunden werden.")
        if self.topic == "spracherkennung" and any(not (config / p.name).exists()
                                                  for p in s.cfg.parent.glob("commander-token-*")):
            effects.append("Der gespeicherte Commander-Zugang wird entfernt.")
        return effects

    def switch(self, work):
        # Both release directories are on the same filesystem. The venv is never
        # moved, so generated console scripts retain their correct interpreter.
        for name in ("src", "venv"):
            current = self.s.opt / name
            saved = work / "sicherung" / name
            if current.exists() or current.is_symlink():
                os.replace(current, saved)
            current.symlink_to(work / name, target_is_directory=True)
            sync_dir(self.s.opt)

    def stop(self, states):
        for unit in (*PATHS, CONTROL, AI, WORKER):
            if states.get(unit, [False])[0]:
                self.command("systemctl", "stop", unit)

    def services(self, previous, *, restore=False):
        self.command("systemctl", "daemon-reload")
        current = self.states()
        desired = dict(previous)
        if not restore:
            cfg = self.s.config()
            for unit, section, field in [(CONTROL, "control_api", "enabled"), (AI, "ki_integration", "aktiv")]:
                if (cfg.get(section, {}).get(field) and (unit not in previous or
                        (unit == CONTROL and (self.s.cfg.parent / "control-link.json").is_file()
                         and self.topic in {"rolle", "middleware"}))):
                    desired[unit] = [True, "enabled"]
                if self.topic == "ki" and unit == AI and not cfg[section][field] and unit in previous:
                    desired[unit] = [False, "disabled"]
        for unit, (running, enabled) in desired.items():
            check(unit in current, f"Systemdienst {unit} fehlt.")
            active, state = current[unit]
            if enabled in {"enabled", "disabled", "enabled-runtime"} and enabled != state:
                self.command("systemctl", "disable" if enabled == "disabled" else "enable",
                             *(["--runtime"] if enabled == "enabled-runtime" else []), unit)
            if running and not active:
                self.command("systemctl", "start", unit)
            elif not running and active:
                self.command("systemctl", "stop", unit)
        # A stopped path unit misses changes to the manifest during an update.
        if (self.topic == "update" or restore) and desired.get(REFRESH_PATH, [False])[0]:
            self.command("systemctl", "start", "kienzlefon-webinterface-refresh.service")
        observed = self.states()
        for unit, expected in desired.items():
            check(observed.get(unit) == expected, f"Dienstzustand von {unit} ist nicht bestätigt.")
        return observed

    def verify(self, states, before=None):
        s = self.s
        self.command(self.live / "kienzlefon-config", "--config", s.cfg, quiet=True)
        s.fax()
        check(WORKER in states, "Spracherkennungsdienst fehlt.")
        if states[WORKER][0]:
            deadline = time.monotonic() + 300
            while True:
                result = subprocess.run([self.live / "kienzlefon-status", "--config", s.cfg],
                                        env=self.env, cwd=s.root, capture_output=True, timeout=20)
                if result.returncode == 0:
                    break
                check(time.monotonic() < deadline, "Spracherkennung nicht betriebsbereit.", 1)
                time.sleep(3)
        queue = subprocess.run(["asterisk", "-rx", "queue show praxis"], capture_output=True,
                               text=True, timeout=15)
        check(queue.returncode == 0 and queue.stdout.lstrip().startswith("praxis "),
              "Aktive Praxisqueue fehlt.", 1)
        if before is not None:
            check(s.status(internal=True) == before, "Zurückgespielter Stand stimmt nicht.", 6)
            return before
        actual = s.status(internal=True)
        meta = package(s.base)
        check(actual["version"] == meta["version"] and all(actual[k] == meta[k]
              for k in ("abhaengigkeiten", "kompatibilitaet")), "Zielversion nicht aktiv.", 1)
        config = s.config()
        if self.action.get("zustellung"):
            check(actual["praxis"] == self.action["praxis"] and
                  actual["funktionen"]["direktablage"] == (self.action["zustellung"] == "direktapp"),
                  "Übernommene Rolle oder Praxiskennung weicht vom Auftrag ab.", 1)
        if self.action.get("t2med"):
            check(actual["funktionen"]["t2med"] and config["control_api"]["enabled"] and
                  config["control_api"]["pbx_id"] == config["anrufstatistik"]["pbx_id"] != "",
                  "T2med-Anlagenkennung oder Anbindung nicht bestätigt.", 1)
        if config.get("middleware", {}).get("aktiv"):
            s.binding(config)
            handoff = s.cfg.parent / "middleware-connection.toml"
            check(handoff.is_file() and not handoff.is_symlink() and not handoff.stat().st_mode & 0o077,
                  "Geschützte Middleware-Übergabe fehlt.", 1)
            connection = tomllib.loads(handoff.read_text())
            secret = s.cfg.parent / "middleware-secret"
            check(connection["enabled"] and connection["ami"]["secret"] and connection["ami"]["events"] == "on"
                  and secret.is_file() and not secret.is_symlink() and not secret.stat().st_mode & 0o077
                  and connection["ami"]["secret"] == secret.read_text().strip(),
                  "AMI-Übergabe oder bestehender Zugang unvollständig.", 1)
            if "call_control" in connection:
                check(connection.get("call_control") == {"schema_version": 2, "path": "/control/v2",
                      "pbx_id": config["control_api"]["pbx_id"]}, "Gesprächsübergabe v2 unvollständig.", 1)
            self.command(self.live / "python", "-IBc",
                         "import sys; from kienzlefon.config import load_config; "
                         "from kienzlefon.middleware_setup import verify_listener; "
                         "verify_listener(load_config(sys.argv[1]).middleware)", s.cfg, quiet=True)
        if actual["funktionen"]["webadministration"]:
            self.command("php", "-l", s.web / "admin.php", quiet=True)
            read_json(s.cfg.parent / "webinterface.json")
        if config.get("control_api", {}).get("enabled"):
            check(CONTROL in states, "Steuerungsdienst fehlt.", 1)
            self.command(self.live / "kienzlefon-control-setup", "--config", s.cfg, "preflight")
        if config.get("ki_integration", {}).get("aktiv"):
            check(AI in states, "KI-Listener fehlt.", 1)
        self.command(self.live / "kienzlefon-queue-setup", "verify", "--config", s.cfg, quiet=True)
        self.command(self.live / "kienzlefon-transfer-setup", "verify", "--config", s.cfg)
        return actual

    def finish(self):
        # Removing the marker is the commit point. If interrupted before this
        # rename, recovery can still use the same idempotent backup.
        done = self.s.pending.with_name(".abgeschlossen-" + self.s.pending.name + "-" + os.urandom(6).hex())
        os.replace(self.s.pending, done)
        sync_dir(done.parent)
        shutil.rmtree(done, ignore_errors=True)

    def rollback(self):
        s = self.s
        try:
            private_directory(s.pending)
            state = read_json(self.journal, 2**20)
            check(state["version"] == 1 and state["phase"] == "aktivierung"
                  and state["work"].startswith("wechsel-") and Path(state["work"]).name == state["work"],
                  "Ungültiges Wiederherstellungsprotokoll.", 6)
            work = s.opt / state["work"]
            backup = work / "sicherung"
            check(work.is_dir() and not work.is_symlink() and backup.is_dir() and not backup.is_symlink(),
                  "Sicherung fehlt.", 6)
            private_directory(work)
            private_directory(backup)
            s.idle()
            now = self.states()
            self.stop(now)
            for unit in now.keys() - state["dienste"].keys():
                self.command("systemctl", "disable", "--now", unit)
            if state["programm"]:
                for name in ("src", "venv"):
                    live, saved = s.opt / name, backup / name
                    if saved.exists() or saved.is_symlink() or name not in state["vorhanden"]:
                        if live.exists() or live.is_symlink():
                            os.replace(live, work / ("abgebrochen-" + name))
                        if saved.exists() or saved.is_symlink():
                            os.replace(saved, live)
                        sync_dir(s.opt)
            paths = set()
            for item in state["dateien"]:
                check(not Path(item).is_absolute() and ".." not in Path(item).parts, "Ungültiger Sicherungspfad.", 6)
                paths.add(s.root / item)
            for path in self.protected() | paths:
                saved = backup / path.relative_to(s.root)
                if saved.exists() or saved.is_symlink():
                    if not path.is_symlink() and not saved.is_symlink() and path.is_file():
                        old, now = saved.stat(), path.stat()
                        if ((old.st_mode, old.st_uid, old.st_gid) == (now.st_mode, now.st_uid, now.st_gid)
                                and path.read_bytes() == saved.read_bytes()):
                            continue
                    copy_file(saved, path)
                elif path in paths or (path.parent == s.etc and "kienzlefon" in path.name) or (
                        path.parent == s.cfg.parent and path.name.startswith(
                            ("kienzlefon", "middleware-", "control-", "call-identities", "t2med-pairing", "commander-token-", "telepraxis-", "webinterface"))):
                    path.unlink(missing_ok=True)
            s.idle()
            for cmd in ("manager reload", "pjsip reload", "dialplan reload", "module reload features", "moh reload",
                        "module reload app_queue.so"):
                result = subprocess.run(["asterisk", "-rx", cmd], capture_output=True, text=True, timeout=25)
                check(result.returncode == 0 and not any(x in (result.stdout + result.stderr).lower()
                      for x in ("no such command", "unable to connect", "failed to reload")), "Reload gescheitert.", 6)
            states = self.services(state["dienste"], restore=True)
            if state["vorher"]["version"]:
                self.verify(states, state["vorher"])
            else:
                check(not s.status(internal=True)["version"], "Neuinstallation nicht vollständig zurückgenommen.", 6)
            self.finish()
        except (Exception, KeyboardInterrupt) as exc:
            if isinstance(exc, Fehler) and exc.code == 4:
                raise Fehler("Wiederherstellung vorgemerkt. Nach Ende der laufenden Vorgänge erneut starten.", 4) from exc
            raise Fehler("Wiederherstellung unvollständig. Sicherung und Protokoll bleiben für die manuelle Prüfung erhalten.", 6) from exc
        raise Fehler("Aktivierung abgebrochen. Bisheriger Programmstand und Dienstzustände wiederhergestellt.", 5)

    def activate(self, work, cfg, record):
        s = self.s
        old = record["vorher"]
        if not old["version"]:
            self.shell("neu", "y" if self.action.get("kombi", True) else "n")
            states = self.states()
            check(states.get(WORKER, [False])[0], "Neuer Worker ist nicht aktiv.", 1)
        else:
            self.stop(record["dienste"])
            s.idle()
            if record["programm"]:
                self.switch(work)
            self.publish(cfg)
            if self.topic == "update":
                self.command(self.live / "python", "-IBc",
                             "from pathlib import Path; import sys; "
                             "from kienzlefon.config import load_config; "
                             "from kienzlefon.prompts import PromptGenerator; "
                             "PromptGenerator(load_config(Path(sys.argv[1]))).generate(only=set(sys.argv[2:]))",
                             s.cfg, *UPDATE_PROMPTS)
            if self.topic == "update" and old["funktionen"]["t2med"]:
                # Convert the 2.5.0 handoff only if there is no newer TOML yet.
                directory = s.cfg.parent
                if (directory / "middleware-connection.json").exists() and not (directory / "middleware-connection.toml").exists():
                    self.command(self.live / "python", "-IBc",
                                 "import sys; from pathlib import Path; from kienzlefon.middleware import read_connection,write_connection; "
                                 "d=Path(sys.argv[1]); write_connection(d,read_connection(d))", directory)
            if self.topic == "update" and old["funktionen"]["webadministration"]:
                self.shell("webdateien")
            self.shell("aktivieren", self.topic)
            states = self.services(record["dienste"])
        actual = self.verify(states)
        if self.topic == "update":
            check(all(actual[k] == old[k] for k in ("praxis", "funktionen")), "Funktionen oder Praxis geändert.", 1)
        atomic(s.registration, actual)
        check(read_json(s.registration) == s.status(internal=True), "Status nicht bestätigt.", 1)
        if (s.cfg.parent / "control-link.json").is_file():
            self.command(self.live / "python", "-IBc",
                         "import sys; from kienzlefon.control_listener import confirm; "
                         "from kienzlefon.control_api import STATE_DIR; from kienzlefon.config import load_config; "
                         "confirm(load_config(sys.argv[1]),STATE_DIR)", s.cfg)
        # Never trigger the old socket handshake or reduce AMI permissions on a software update.
        self.finish()

    def prepare(self, work, cfg, before):
        if not before["version"]:
            return []
        commands = self.prepare_program(work) if self.topic == "update" else self.live
        # Keep the same depth as /etc/kienzlefon so even ../keys remains relative.
        for item in self.s.cfg.parent.iterdir():
            if item.is_file() or item.is_symlink():
                copy_file(item, cfg / item.name)
            elif item.is_dir():
                (cfg / item.name).symlink_to(item, target_is_directory=True)
        return self.stage_configuration(cfg, commands)

    def execute(self, action, plan):
        s = self.s
        if action["aktion"] == "installieren" and not s.pending.exists():
            check(not s.status()["version"], "Kienzlefon ist bereits installiert. Update oder Konfiguration wählen.")
        with locked(s):
            if s.pending.exists():
                print("Unterbrochene Aktivierung erkannt. Prüfe Wiederherstellung.")
                self.rollback()
            if action.get("klassisch") and not action["kombi"] and not s.fax_enabled():
                self.shell("basis")
            self.action, before = s.preflight(action, plan)
            self.topic = self.action["aktion"]
            if self.topic == "konfigurieren":
                self.topic = "rolle" if self.action.get("zustellung") or self.action.get("t2med") else choice(before)
                if self.topic == "t2med":
                    self.topic = "rolle"
                    self.action["t2med"] = True
            s.opt.mkdir(parents=True, mode=0o755, exist_ok=True)
            private_directory(s.opt)
            work = Path(tempfile.mkdtemp(prefix="wechsel-", dir=s.opt))
            original = s.cfg.read_bytes() if before["version"] else None
            started = False
            try:
                with tempfile.TemporaryDirectory(dir=s.cfg.parent.parent, prefix=".fon-pruefung-") as directory:
                    cfg = Path(directory)
                    effects = self.prepare(work, cfg, before)
                    check((s.cfg.read_bytes() if s.cfg.exists() else None) == original,
                          "Konfiguration inzwischen geändert. Bitte neu starten.", 4)
                    record = self.snapshot(work, before)
                    confirm(effects)
                    if plan:
                        _, current = s.preflight(action, plan)
                    else:
                        s.prerequisites(self.action, [], False, package(s.base))
                        current = s.status()
                    check(current == before and self.states() == record["dienste"],
                          "Bestand oder Dienstzustand inzwischen geändert. Bitte neu starten.", 4)
                    s.idle()
                    check((s.cfg.read_bytes() if s.cfg.exists() else None) == original,
                          "Konfiguration inzwischen geändert. Bitte neu starten.", 4)
                    work.chmod(0o755)
                    with tempfile.TemporaryDirectory(dir=s.pending.parent, prefix=".fon-journal-") as tmp:
                        atomic(Path(tmp) / "stand.json", record)
                        os.rename(tmp, s.pending)
                    started = True
                    sync_dir(s.pending.parent)
                    try:
                        self.activate(work, cfg, record)
                    except (Exception, KeyboardInterrupt) as problem:
                        print("Aktivierung wurde unterbrochen. Prüfe Rücknahme.", file=sys.stderr)
                        if s.pending.exists():
                            self.rollback()
                        raise problem
            finally:
                if not started and not s.pending.exists():
                    shutil.rmtree(work, ignore_errors=True)
        print(f"Kienzlefon {package(s.base)['version']} erfolgreich geprüft und registriert.")

