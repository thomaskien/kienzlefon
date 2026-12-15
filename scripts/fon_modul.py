"""Schnittstelle 1. Bestandsaufnahme und Planprüfung ohne installierte Python-Pakete."""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
MODULE = "kienzlefon"
ROLES = {"direktapp": "direktablage", "verschluesseler": "verschluesselung"}
BINARY = {
    "install-kienzlefon-qwen3-tts-v1.5.sh": "2dd36de682e797f52486352a6ae395559dbeacdb6a47abfa9e82990c8c72dcc3",
    "kienzlefon/asr-sprachprobe.wav": "d32004b9450e5285bfc0bd507946876481efd1b51869aa0425f45b77d6b7fee0",
    "johannes-plachetka-warteschlange.mp3": "4e8bb16536e856fe723ad81adfd91227244cb357d3aa48fc2dc63fde1a6205d2",
    "johannes-plachetka-warteschlange.wav": "c01a71b649029a10bf5e68eedbb4fe4a11ae4ed4e060f0b01b438f20df885ac0",
}


class Fehler(Exception):
    def __init__(self, message, code=3):
        super().__init__(message)
        self.code = code


def check(ok, message, code=3):
    if not ok:
        raise Fehler(message, code)


def read_json(path, limit=65536):
    check(path.is_file() and not path.is_symlink() and path.stat().st_size <= limit,
          f"{path.name} fehlt oder ist keine gültige reguläre Datei.")
    value = json.loads(path.read_bytes())
    check(isinstance(value, dict), f"{path.name} muss ein JSON-Objekt enthalten.")
    return value


def practice(value):
    check(isinstance(value, str) and re.fullmatch("[a-z][a-z0-9-]{0,28}", value)
          and value not in {"root", "www-data", "state"}, "Ungültige oder fehlende Praxiskennung.")
    return value


def version(value):
    match = re.fullmatch(r"(\d+(?:\.\d+){0,3})(?:-([A-Za-z0-9][A-Za-z0-9.-]*))?(?:\+[A-Za-z0-9.-]+)?",
                         value if isinstance(value, str) else "", re.ASCII)
    check(match and len(value) <= 96, "Versionsangabe fehlt oder ist unklar.")
    parts = list(map(int, match[1].split(".")))
    suffix = tuple((1, int(p)) if p.isdigit() else (0, p.lower()) for p in re.findall(r"\d+|\D+", match[2] or ""))
    return tuple(parts + [0] * (4 - len(parts))), not bool(match[2]), suffix


def compatible(name, actual, rule):
    for term in rule.split(","):
        match = re.fullmatch(r"(>=|<=|=|<|>)\s*(\S+)", term.strip())
        check(match, "Ungültige Modulbedingung.")
        a, b = version(actual), version(match[2])
        check({"=": a == b, ">=": a >= b, "<=": a <= b, "<": a < b, ">": a > b}[match[1]],
              f"{name} benötigt Version {rule}.")


def package(base):
    meta = read_json(base / "modul.json")
    check(meta.get("modul") == MODULE and type(meta.get("schnittstelle")) is int and meta["schnittstelle"] == 1
          and meta["installer"] == "kienzlefon-installer.sh"
          and set(meta["funktionen"]) == {"telefonanlage", *ROLES.values(), "webadministration", "t2med"}
          and meta["abhaengigkeiten"] == {"kienzlefax": ">=3.3.19"}
          and meta["kompatibilitaet"] == {"t2med": ">=1.6.0"}, "Ungültiges Fon-Manifest.")
    version(meta["version"])
    return meta


def files(base, meta, *, standalone=False):
    listing = base / "scripts/package-files.txt"
    check(listing.is_file() and not listing.is_symlink(), "Paketdateiliste fehlt.")
    names = listing.read_text().splitlines()
    required = {"modul.json", meta["installer"], "pyproject.toml", "kienzlefon/__init__.py",
                "scripts/package-files.txt", "scripts/fon_modul.py", "scripts/fon_betrieb.py",
                "scripts/fon_dialog.sh", "config/kienzlefon.toml.example", "webinterface/admin.php",
                "kienzlefon-webinterface-installer.sh", *BINARY}
    check(len(names) == len(set(names)) and required <= set(names), "Paketdateiliste unvollständig oder doppelt.")
    for name in names:
        item = base / name
        if standalone and name == "install-kienzlefon-qwen3-tts-v1.5.sh" and not item.exists() and not item.is_symlink():
            continue
        check(name and not Path(name).is_absolute() and ".." not in Path(name).parts and item.resolve() == item
              and item.is_file() and (item.stat().st_size or item.name == "__init__.py"),
              f"Fehlender oder unzulässiger Paketbestandteil: {name}")
        if name in BINARY:
            with item.open("rb") as stream:
                check(hashlib.file_digest(stream, "sha256").hexdigest() == BINARY[name],
                      f"SHA-256 stimmt nicht für {name}.")
        if name.endswith(".py"):
            compile(item.read_bytes(), name, "exec")
        if name.endswith(".sh"):
            check(subprocess.run(["bash", "-n", str(item)]).returncode == 0, f"Shell-Syntaxfehler in {name}")
    project = tomllib.loads((base / "pyproject.toml").read_text())["project"]
    check(project["version"] == meta["version"] and project["name"] == MODULE, "Abweichende Projektversion.")
    for name, key in [(meta["installer"], "VERSION"), ("kienzlefon-webinterface-installer.sh", "VERSION"),
                      ("kienzlefon/__init__.py", "__version__")]:
        check(re.search(rf'^{key}\s*=\s*"{re.escape(meta["version"])}"$', (base / name).read_text(), re.M),
              f"Abweichende Versionsangabe in {name}.")
    return names


def arguments(args):
    if not args:
        return {"aktion": "menue"}
    if args in (["--kombi"], ["--kombi", "--mit-t2med"], ["--mit-t2med", "--kombi"]):
        return {"aktion": "kombi", "t2med": "--mit-t2med" in args}
    check(args[0] in ("--status", "--pruefen", "--update", "--installieren", "--konfigurieren"),
          "Unbekannter Aufruf. Siehe --help.")
    result = {"aktion": args[0][2:]}
    rest = args[1:]
    if result["aktion"] in {"installieren", "konfigurieren"} and (rest or result["aktion"] == "installieren"):
        check(len(rest) in {3, 4} and rest[0] in {"--" + role for role in ROLES}
              and rest[-2] == "--praxis" and rest[1:-2] in ([], ["--mit-t2med"]),
              "Zustellung, optional --mit-t2med und --praxis NAME angeben.")
        result.update(zustellung=rest[0][2:], praxis=practice(rest[-1]), t2med=len(rest) == 4)
    else:
        check(not rest, "Dieser Aufruf erlaubt keine weiteren Argumente.")
    return result


class Anlage:
    def __init__(self, root=Path("/"), base=BASE):
        self.root, self.base = root, base.resolve()
        self.opt = root / "opt/kienzlefon"
        self.cfg = root / "etc/kienzlefon/kienzlefon.toml"
        self.etc = root / "etc/asterisk"
        self.env = root / "etc/kienzlefax-installer.env"
        self.registry = root / "var/lib/kienzle"
        self.registration = self.registry / "kienzlefon.json"
        self.pending = self.registry / ".kienzlefon-wechsel"
        self.web = root / "usr/share/kienzlefon-webinterface"
        self.units = root / "etc/systemd/system"

    def config(self):
        return tomllib.loads(self.cfg.read_text())

    def installed_version(self):
        # The installed distribution takes precedence over leftover installer sources.
        site = self.opt / "venv/lib"
        versions = set()
        for path in site.glob("python*/site-packages/kienzlefon-*.dist-info/METADATA"):
            match = re.search(r"^Version: (\S+)", path.read_text(), re.M)
            check(match, "Installierte Paketversion nicht lesbar.")
            versions.add(match[1])
        for path in site.glob("python*/site-packages/kienzlefon/__init__.py"):
            match = re.search(r"""^__version__\s*=\s*["']([^"']+)""", path.read_text(), re.M)
            if match:
                versions.add(match[1])
        if not versions:
            src = self.opt / "src"
            if (src / "pyproject.toml").is_file():
                versions.add(tomllib.loads((src / "pyproject.toml").read_text())["project"]["version"])
            for name, key in [("kienzlefon/__init__.py", "__version__"), ("kienzlefon-installer.sh", "VERSION")]:
                if (src / name).is_file():
                    match = re.search(rf"""^{key}\s*=\s*["']([^"']+)""", (src / name).read_text(), re.M)
                    if match:
                        versions.add(match[1])
        check(len(versions) == 1, "Installierte Fon-Version fehlt oder ist widersprüchlich.")
        result = versions.pop()
        version(result)
        return result

    def status(self, *, internal=False):
        if not internal:
            check(not self.pending.exists(), "Offener Modulwechsel. Eigenständigen Installer für Wiederherstellung starten.", 4)
        if not self.cfg.exists():
            traces = [self.cfg, self.opt / "venv", self.opt / "src", self.web / "admin.php",
                      self.cfg.parent / "webinterface.json", self.cfg.parent / "middleware-secret",
                      self.registration, self.units / "kienzlefon-worker.service", self.etc / "extensions-kienzlefon.conf"]
            check(not any(p.exists() or p.is_symlink() for p in traces), "Unvollständige Fon-Installation ohne Konfiguration.")
            return {"modul": MODULE, "version": None, "funktionen": {}}
        check(self.cfg.is_file() and not self.cfg.is_symlink() and (self.opt / "venv/bin/kienzlefon-worker").is_file(),
              "Installation oder Worker unvollständig. Bitte den vorhandenen Bestand prüfen.")
        actual = self.installed_version()
        data = self.config()
        delivery = data["telepraxis"]
        direct = delivery.get("demo", False)
        middleware = data.get("middleware", {}).get("aktiv", False)
        check(type(direct) is bool and type(middleware) is bool, "Unklarer Funktionsstand.")
        middleware = middleware or (self.cfg.parent / "control-link.json").is_file()
        features = dict(telefonanlage=True, direktablage=direct, verschluesselung=not direct,
                        webadministration=(self.web / "admin.php").is_file(), t2med=middleware)
        result = dict(modul=MODULE, version=actual, praxis=practice(delivery["kanal"]), funktionen=features)
        installed = self.opt / "src/modul.json"
        rules = {}
        if installed.exists():
            rules = read_json(installed)
            check(rules["modul"] == MODULE and rules["version"] == actual, "Manifest und installierte Software weichen ab.")
        elif self.registration.is_file():
            known = read_json(self.registration)
            if known.get("version") == actual and known.get("modul") == MODULE:
                rules = known
        for field in ("abhaengigkeiten", "kompatibilitaet"):
            entries = rules.get(field, {})
            check(isinstance(entries, dict) and set(entries) <= {"kienzlefax", "t2med", "kienzlefon-app"},
                  "Ungültige Bestandsregeln.")
            for rule in entries.values():
                for term in rule.split(","):
                    check(re.fullmatch(r"(>=|<=|=|<|>)\s*[0-9][0-9a-zA-Z.+-]{0,95}", term.strip()),
                          "Ungültige Versionsgrenze.")
            result[field] = entries
        return result

    def public_key(self, data):
        if data.get("demo", False):
            return
        key = Path(data["public_key"])
        path = self.root / key.relative_to("/") if key.is_absolute() else self.cfg.parent / key
        check(path.is_file() and os.access(path, os.R_OK), "Öffentlicher Praxisschlüssel ist nicht lesbar.")
        result = subprocess.run(["openssl", "rsa", "-pubin", "-in", str(path), "-text", "-noout"],
                                stdin=subprocess.DEVNULL, capture_output=True, timeout=15)
        bits = re.search(rb"\((\d+) bit\)", result.stdout)
        check(result.returncode == 0 and bits and int(bits[1]) >= 2048,
              "Öffentlicher RSA-Praxisschlüssel ist ungültig oder kürzer als 2048 Bit.")

    def binding(self, data):
        """Check PBX identity only. Control v2 credentials are managed by the service."""
        if not data.get("middleware", {}).get("aktiv"):
            return
        target = self.root / "etc/kienzlefon-t2med"
        config = target / "config.toml"
        if config.is_file():
            mw = tomllib.loads(config.read_text())
        else:
            config = target / "config.json"
            mw = read_json(config) if config.is_file() else {}
        ctrl = data.get("control_api", {})
        remote = mw.get("telephony_control", {})
        ids = {x.get("pbx_id") for x in (ctrl, data.get("anrufstatistik", {}),
                                         remote, mw.get("call_statistics", {})) if x.get("pbx_id")}
        check(len(ids) <= 1, "Anlagenkennung von Fon, Statistik und T2med stimmt nicht überein.")

    def fax_enabled(self):
        from shlex import split
        if not self.env.is_file():
            return False
        flags = [split(line.partition("=")[2], comments=True) for line in self.env.read_text().splitlines()
                 if re.match(r"^(?:export\s+)?KFX_PHONE_QUEUE_ENABLED=", line)]
        return bool(flags and flags[-1] == ["y"])

    def fax(self):
        check(self.env.is_file(), "Kienzlefax-Grundinstallation fehlt.")
        check(self.fax_enabled(), "Kienzlefax-Telefoniebasis ist nicht aktiv.")
        for name in ["extensions.conf", "features.conf", "pjsip.conf", "queues.conf",
                     "pjsip-kfx-telefonie.conf", "queues-kfx.conf", "extensions-kfx-telefonie.conf"]:
            check((self.etc / name).is_file(), f"Asterisk-Datei {name} fehlt.")
        dial = (self.etc / "extensions-kfx-telefonie.conf").read_text()
        pjsip = (self.etc / "pjsip-kfx-telefonie.conf").read_text().splitlines()
        check(("[transport-kfx-phone]" in pjsip or "[kfx-phone-in-endpoint]" in pjsip) and
              all(f"[{name}]" in dial.splitlines() for name in ("kfx-phone-in", "kfx-phone-queue"))
              and "[praxis]" in (self.etc / "queues-kfx.conf").read_text().splitlines()
              and "[kfx_external_capacity]" in (dial + "\n" + (self.etc / "extensions.conf").read_text()).splitlines(),
              "Kienzlefax-Praxisqueue, PJSIP oder gemeinsamer Kapazitätsschutz fehlt.")

    def idle(self):
        # This includes calls and fax channels even if the Fon worker is paused.
        try:
            result = subprocess.run(["asterisk", "-rx", "core show channels count"], capture_output=True,
                                    text=True, timeout=15)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise Fehler("Asterisk-Kanalstatus nicht verlässlich ermittelbar.", 4) from exc
        lines = re.findall(r"^\s*(\d+) active channels?\b", result.stdout, re.M | re.I)
        check(result.returncode == 0 and len(lines) == 1, "Asterisk-Kanalstatus nicht verlässlich ermittelbar.", 4)
        check(int(lines[0]) == 0 and not re.search(r"^\s*[1-9]\d* active calls?\b", result.stdout, re.M | re.I),
              "Aktive Asterisk-Kanäle für Telefonie oder Fax. Bitte später erneut versuchen.", 4)

    def plan(self, request, before, meta, path):
        check(path.is_absolute(), "KIENZLE_PLAN muss absolut sein.")
        doc = read_json(path, 2**20)
        compatible("Universalinstaller", doc["installer"], ">=1.13")
        check(doc["standort"] in (None, "praxis", "internet") and isinstance(doc["bestand"], dict)
              and isinstance(doc["registriert"], list) and isinstance(doc["schritte"], list),
              "Unvollständiger Installationsplan.")
        steps = {}
        for step in doc["schritte"]:
            name = step["modul"]
            check(name in {MODULE, "kienzlefax", "t2med", "kienzlefon-app"} and name not in steps
                  and step["aktion"] in ("update", "installieren", "konfigurieren")
                  and re.fullmatch("[0-9a-f]{64}", step["sha256"])
                  and all(isinstance(step[k], str) and step[k] for k in ("archiv", "quelle")),
                  "Ungültiger oder doppelter Planschritt.")
            version(step["version"])
            steps[name] = step
        step = steps[MODULE]
        check(step["version"] == meta["version"] and doc["bestand"].get(MODULE) ==
              (before if before["version"] else None), "Fon-Bestand oder Paketversion weicht vom Plan ab.")
        action = {k: v for k, v in step.items() if k not in {"modul", "version", "archiv", "quelle", "sha256"}}
        if "zustellung" in action:
            practice(action["praxis"])
            check(action["zustellung"] in ROLES and type(action["t2med"]) is bool
                  and set(action) == {"aktion", "zustellung", "praxis", "t2med"}
                  and action["aktion"] in ("installieren", "konfigurieren"), "Unzulässige Rollenangaben.")
        else:
            check(set(action) == {"aktion"} and action["aktion"] != "installieren", "Ungültiger Fon-Rollenplan.")
        check(request["aktion"] == "pruefen" or action == request, "Aufruf widerspricht dem bestätigten Plan.")
        prior = list(steps)[:list(steps).index(MODULE)]
        expected = dict(doc["bestand"])
        for name in prior:
            expected[name] = steps[name]
        for name in ("kienzlefax", "t2med"):
            if name in expected:
                compatible(name, expected[name]["version"], {**meta["abhaengigkeiten"], **meta["kompatibilitaet"]}[name])
        if "t2med" in steps:
            compatible("t2med", steps["t2med"]["version"], meta["kompatibilitaet"]["t2med"])
            if action.get("t2med") and steps["t2med"]["aktion"] == "installieren":
                compatible("t2med", steps["t2med"]["version"], ">=1.8")
        if "kienzlefax" in steps and steps["kienzlefax"]["aktion"] == "installieren":
            check("kienzlefax" in prior, "Telefoniebasis muss vor Fon installiert werden.")
        if "kienzlefax" in prior and "rollenplan" in steps["kienzlefax"]:
            check("fon" in steps["kienzlefax"]["rollenplan"].split("-"), "Kienzlefax-Plan ohne Telefoniebasis.")
        app = steps.get("kienzlefon-app", {})
        if "zustellung" in action and app.get("rollenplan"):
            valid = {"app", "app-abholer"} if action["zustellung"] == "direktapp" else {"kanal", "formular"}
            check(app["rollenplan"] in valid and "kienzlefon-app" in prior, "Unpassende App-Rolle oder Reihenfolge.")
        if "kienzlefon-app" in steps and "praxis" in steps["kienzlefon-app"]:
            check(steps["kienzlefon-app"]["praxis"] == action.get("praxis", before.get("praxis")),
                  "Abweichende Praxiskennung der App.")
        return action, prior

    def prerequisites(self, action, prior, planning, meta):
        for name, rule in {**meta["abhaengigkeiten"], **meta["kompatibilitaet"]}.items():
            if planning and name in prior:
                continue
            path = self.registry / (name + ".json")
            installed = None
            if name == "t2med":
                source = self.root / "opt/kienzlefon-t2med/src/Version.php"
                if source.is_file():
                    values = re.findall(r"^\s*public const CURRENT = '([^']+)';\s*$", source.read_text(), re.M)
                    check(len(values) == 1, "Lokale T2med-Version nicht eindeutig.")
                    installed = values[0]
            else:
                manifest = self.root / "usr/local/lib/kienzlefax-installer/release/modul.json"
                if manifest.exists():
                    local = read_json(manifest)
                    check(local["modul"] == name, "Falsches Manifest der Telefoniebasis.")
                    installed = local["version"]
            if installed:
                compatible(name, installed, rule)
            if path.exists() or path.is_symlink():
                status = read_json(path)
                check(status.get("modul") == name and (not installed or installed == status["version"]),
                      "Modulstatus und lokale Version stimmen nicht überein.")
                compatible(name, status["version"], rule)
                if name == "kienzlefax":
                    check(status["funktionen"].get("telefoniebasis") is True, "Telefoniebasis nicht aktiv.")
            elif name in prior:
                raise Fehler(f"Vorgelagerter Schritt {name} wurde nicht bestätigt.")
        if "zustellung" in action and (not planning or "kienzlefon-app" not in prior):
            path = self.registry / "kienzlefon-app.json"
            if path.exists():
                app = read_json(path)
                role = "app" if action["zustellung"] == "direktapp" else "abrufkanal"
                check(app["modul"] == "kienzlefon-app" and app.get("praxis") == action["praxis"]
                      and app["funktionen"].get(role) is True, "App-Zustellung oder Praxiskennung passt nicht.")
            inbox = self.root / "srv/telepraxis" / action["praxis"] / "inbox"
            check(inbox.is_dir(), "App-Posteingang bzw. Abrufkanal für diese Praxis fehlt.")
        if not planning or "kienzlefax" not in prior:
            self.fax()
            check(shutil.which("asterisk"), "Asterisk-Programm fehlt.")
            self.idle()
        elif self.fax_enabled() and shutil.which("asterisk"):
            self.idle()

    def preflight(self, request, path=None):
        meta = package(self.base)
        files(self.base, meta, standalone=request.get("klassisch") and not request.get("kombi"))
        before = self.status()
        planning = request["aktion"] == "pruefen"
        action, prior = self.plan(request, before, meta, path) if path else (request.copy(), [])
        if action["aktion"] == "pruefen":
            action["aktion"] = "installieren" if not before["version"] else (
                "konfigurieren" if before["version"] == meta["version"] else "update")
        if action["aktion"] == "installieren":
            check(not before["version"], "Kienzlefon ist bereits installiert. Update oder Konfiguration wählen.")
        else:
            check(before["version"], "Keine bestehende Kienzlefon-Installation gefunden.")
            if action["aktion"] == "update":
                check(version(before["version"]) < version(meta["version"]), "Update benötigt eine neuere Version.")
                check({k for k, v in before["funktionen"].items() if v} <= set(meta["funktionen"]),
                      "Das Update würde eine bestehende Funktion entfernen.")
            else:
                check(before["version"] == meta["version"], "Konfiguration benötigt dieselbe installierte Version.")
                check(action.get("praxis", before["praxis"]) == before["praxis"], "Andere Praxiskennung im Bestand.")
            config = self.config()
            self.public_key(config["telepraxis"])
            self.binding(config)
            if before["funktionen"]["webadministration"]:
                check(shutil.which("php"), "PHP für die Webadministration fehlt.")
                read_json(self.cfg.parent / "webinterface.json")
        check(sys.platform.startswith("linux") and sys.version_info >= (3, 11),
              "Linux und Python ab 3.11 erforderlich.")
        for tool in ["systemctl", "bash", "cp", "openssl", "apt-get" if action["aktion"] == "installieren" else "python3"]:
            check(shutil.which(tool), f"{tool} fehlt.")
        self.prerequisites(action, prior, planning, meta)
        if path and not planning:
            for step in read_json(path, 2**20)["schritte"]:
                if step["modul"] in prior:
                    registered = read_json(self.registry / (step["modul"] + ".json"))
                    check(registered["modul"] == step["modul"] and registered["version"] == step["version"],
                          "Vorgelagerte Modulversion weicht vom bestätigten Plan ab.")
        return action, before


def menu(system, legacy=False, t2med=False):
    before = system.status()
    meta = package(system.base)
    print(f"Kienzlefon Installer\nVersion: {meta['version']}")
    if not before["version"]:
        if not legacy and input("Kienzlefon jetzt installieren? [j/N] ").strip().lower() not in ("j", "ja", "y", "yes"):
            raise Fehler("Installation nicht gestartet.", 2)
        return {"aktion": "installieren", "klassisch": True, "kombi": legacy, "t2med": t2med}
    if before["version"] == meta["version"]:
        command = "konfigurieren"
    else:
        command = "update"
    print(f"Installiert ist {before['version']}.")
    if not legacy and input(f"Kienzlefon jetzt {command}? [j/N] ").strip().lower() not in {"j", "ja", "y", "yes"}:
        raise Fehler("Vorgang abgebrochen.", 2)
    if t2med and command == "konfigurieren":
        return {"aktion": command, "t2med": True}
    return {"aktion": command}


def run(system, args):
    request = arguments(args)
    if request["aktion"] == "status":
        print(json.dumps(system.status(), separators=(",", ":"), ensure_ascii=False))
        return
    path = Path(os.environ["KIENZLE_PLAN"]) if "KIENZLE_PLAN" in os.environ else None
    if request["aktion"] == "pruefen":
        system.preflight(request, path)
        print("Paket, Bestand und Voraussetzungen geprüft.")
        return
    if request["aktion"] in ("menue", "kombi"):
        check(path is None, "Plan erfordert einen expliziten Modulaufruf.")
        if not system.pending.exists():
            request = menu(system, request["aktion"] == "kombi", request.get("t2med", False))
    check(os.geteuid() == 0 and sys.platform.startswith("linux"), "Für Änderungen als root unter Linux starten.")
    from fon_betrieb import Wechsel
    Wechsel(system).execute(request, path)


def main():
    try:
        run(Anlage(), sys.argv[1:])
    except Fehler as problem:
        print(str(problem), file=sys.stderr)
        return problem.code
    except (KeyboardInterrupt, EOFError):
        print("Vorgang abgebrochen.", file=sys.stderr)
        return 2
    except (ValueError, KeyError, TypeError, AttributeError, OSError, SyntaxError, subprocess.SubprocessError):
        print("Paket, Systemvoraussetzungen oder Installationsbestand unvollständig. Bitte prüfen.", file=sys.stderr)
        return 3
    return 0


if __name__ == "__main__":
    sys.path.insert(0, str(BASE / "scripts"))
    sys.modules["fon_modul"] = sys.modules[__name__]
    sys.exit(main())
