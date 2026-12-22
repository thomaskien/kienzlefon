"""Vertragstests mit isolierter Anlagenwurzel, ohne Paketbau und ohne Systemänderungen."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tomllib

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import fon_modul as fon
from fon_betrieb import AI, CONTROL, REFRESH_PATH, UPDATE_PROMPTS, WORKER, Wechsel, atomic, changes, confirm, locked
sys.path.pop(0)


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def run_cli(directory, *args):
    return subprocess.run(["bash", ROOT / "kienzlefon-installer.sh", *args], cwd=directory, input="",
                          text=True, capture_output=True, timeout=15)


def test_cli_readonly_and_paths(tmp_path):
    result = run_cli(tmp_path, "--status")
    assert result.returncode == 0 and not result.stderr
    assert len(result.stdout.splitlines()) == 1
    assert json.loads(result.stdout)["modul"] == "kienzlefon"
    for arguments in [("--update", "--direktapp"), ("--update", "--mit-t2med"), ("--status", "--praxis", "test"),
                      ("--installieren",), ("--installieren", "--direktapp", "--praxis", "root")]:
        result = run_cli(tmp_path, *arguments)
        assert result.returncode == 3 and not result.stdout
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("role", list(fon.ROLES))
@pytest.mark.parametrize("t2med", [True, False])
def test_roles(role, t2med):
    extra = ["--mit-t2med"] if t2med else []
    for action in ["installieren", "konfigurieren"]:
        args = ["--" + action, "--" + role, *extra, "--praxis", "praxis-1"]
        assert fon.arguments(args) == dict(aktion=action, zustellung=role, t2med=t2med, praxis="praxis-1")


@pytest.mark.parametrize("name", ["1desk", "../etc", "a" * 30, "www-data", "root", "state", "Müller", "x y"])
def test_practice_name(name):
    with pytest.raises(fon.Fehler):
        fon.practice(name)


def test_inventory_and_integrity(tmp_path):
    meta = fon.package(ROOT)
    assert meta["version"] == "3.2.5"
    files = fon.files(ROOT, meta)
    assert all(not n.endswith((".token", ".key", ".pem", ".env")) for n in files)
    tree = tmp_path / "Arbeitsbaum ohne Git" / "kienzlefon"
    for item in files:
        dest = tree / item
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / item, dest)
    assert fon.files(tree, fon.package(tree)) == files
    assert subprocess.run(["bash", tree / "scripts/pack.sh", "--pruefen"], cwd=tmp_path).returncode == 0
    assert subprocess.run(["bash", tree / meta["installer"], "--status"], cwd=tmp_path).returncode == 0
    assert not list(tree.rglob("__pycache__"))
    (tree / "kienzlefon/asr-sprachprobe.wav").write_bytes(b"corrupt")
    with pytest.raises(fon.Fehler, match="SHA-256"):
        fon.files(tree, meta)
    (tree / "webinterface/admin.php").unlink()
    with pytest.raises(fon.Fehler):
        fon.files(tree, meta)


@pytest.fixture
def system(tmp_path, monkeypatch):
    s = fon.Anlage(tmp_path)
    write(s.env, 'KFX_PHONE_QUEUE_ENABLED="y"\n')
    for key, text in {
        "extensions.conf": "[kfx_external_capacity]\n", "features.conf": "", "queues.conf": "", "pjsip.conf": "",
        "extensions-kfx-telefonie.conf": "[kfx-phone-in]\n[kfx-phone-queue]\n",
        "queues-kfx.conf": "[praxis]\n", "pjsip-kfx-telefonie.conf": "[transport-kfx-phone]\n",
    }.items():
        write(s.etc / key, text)
    folder = tmp_path / "bin"
    for name in ("asterisk", "systemctl", "apt-get"):
        binary = folder / name
        write(binary, '#!/bin/sh\nprintf "0 active channels\\n0 active calls\\n"\n')
        binary.chmod(0o755)
    monkeypatch.setenv("PATH", str(folder) + os.pathsep + os.environ["PATH"])
    monkeypatch.setattr(sys, "platform", "linux")
    return s


def installed(s, version="3.0", direct=True):
    write(s.opt / "src/pyproject.toml", f'[project]\nname="kienzlefon"\nversion="{version}"\n')
    write(s.opt / "venv/bin/kienzlefon-worker", version)
    write(s.cfg, '[telepraxis]\nkanal="praxis-1"\n' + f'demo={str(direct).lower()}\n'
          'public_key="keys/public.pem"\nausgabeverzeichnis="/custom/inbox"\n'
          '[middleware]\naktiv=false\n[whisper]\nmodell_standard="large-v3"\n'
          '[asterisk]\nsip_passwort="confidential"\n[ki_integration]\naktiv=false\n')
    s.cfg.chmod(0o640)
    write(s.cfg.parent / "commander-token-192.0.2.1", "protected")
    if version == "3.2.5":
        shutil.copy2(ROOT / "modul.json", s.opt / "src/modul.json")


def test_uninstalled_and_legacy_no_leak(system):
    assert system.status() == {"modul": "kienzlefon", "version": None, "funktionen": {}}
    installed(system)
    state = system.status()
    assert state["version"] == "3.0" and state["praxis"] == "praxis-1"
    assert state["funktionen"]["direktablage"] and not state["funktionen"]["verschluesselung"]
    assert not any(word in json.dumps(state) for word in ("keys", "confidential", "custom", "protected", "192.0.2.1"))
    assert not system.registration.exists()
    (system.opt / "src/pyproject.toml").unlink()
    with pytest.raises(fon.Fehler) as caught:
        system.status()
    assert caught.value.code == 3


def test_status_uses_installed_distribution(system):
    installed(system)
    actual = system.opt / "venv/lib/python3.13/site-packages/kienzlefon-2.7.dist-info/METADATA"
    write(actual, "Name: kienzlefon\nVersion: 2.7\n")
    assert system.status()["version"] == "2.7"
    write(actual.parent.parent / "kienzlefon/__init__.py", '__version__ = "3.0"\n')
    with pytest.raises(fon.Fehler):
        system.status()


def test_legacy_relative_key(system, app_config):
    installed(system, direct=False)
    key = system.cfg.parent / "keys/public.pem"
    key.parent.mkdir()
    shutil.copyfile(app_config.telepraxis.public_key, key)
    system.public_key(system.config()["telepraxis"])
    assert system.status()["funktionen"]["verschluesselung"]
    key.write_text("invalid")
    with pytest.raises(fon.Fehler, match="RSA"):
        system.public_key(system.config()["telepraxis"])


def test_only_add_missing_keys(app_config):
    from kienzlefon.migration import migrate_config
    path = app_config.source
    current = path.read_text().replace(str(app_config.telepraxis.public_key), "keys/relative.pem")
    current = current.replace('audio_beilegen = false\n', "")
    path.write_text(current)
    before = tomllib.loads(current)
    migrate_config(path, ROOT / "config/kienzlefon.toml.example", preserve=True)
    result = tomllib.loads(path.read_text())
    for name, entries in before.items():
        assert all(result[name][key] == value for key, value in entries.items())
    assert result["telepraxis"]["public_key"] == "keys/relative.pem"


def step(name, version, **kwargs):
    return dict(modul=name, version=version, archiv=name + ".tar.gz", quelle="lokal", sha256="d" * 64, **kwargs)


def plan_file(system, steps, current=None):
    path = system.root / "plan.json"
    path.write_text(json.dumps(dict(installer="1.13", standort="praxis", registriert=[], bestand=current or {},
                                    schritte=steps)))
    return path


def test_plan_prior_dependencies_then_recheck(system):
    action = dict(aktion="installieren", zustellung="direktapp", t2med=True, praxis="praxis-1")
    steps = [step("kienzlefax", "5.3.4", aktion="installieren", rollenplan="kim-fon"),
             step("kienzlefon-app", "3.9.2", aktion="installieren", praxis="praxis-1", rollenplan="app"),
             step("kienzlefon", "3.2.5", **action), step("t2med", "1.8", aktion="installieren")]
    path = plan_file(system, steps)
    system.env.unlink()
    old = {item: item.stat().st_mtime_ns for item in system.root.rglob("*")}
    assert system.preflight({"aktion": "pruefen"}, path)[0] == action
    assert old == {item: item.stat().st_mtime_ns for item in system.root.rglob("*")}
    with pytest.raises(fon.Fehler, match="Vorgelagerter"):
        system.preflight(action, path)
    system.registry.mkdir(parents=True)
    for name, ver, feature in [("kienzlefax", "5.3.4", "telefoniebasis"), ("kienzlefon-app", "3.9.2", "app")]:
        atomic(system.registry / (name + ".json"),
               dict(modul=name, version=ver, praxis="praxis-1", funktionen={feature: True}))
    (system.root / "srv/telepraxis/praxis-1/inbox").mkdir(parents=True)
    with pytest.raises(fon.Fehler, match="Grundinstallation"):
        system.preflight(action, path)
    write(system.env, "KFX_PHONE_QUEUE_ENABLED=y\n")
    assert system.preflight(action, path)[0] == action
    with pytest.raises(fon.Fehler, match="widerspricht"):
        system.preflight(dict(action, t2med=False), path)
    steps[-1]["version"] = "1.7"
    with pytest.raises(fon.Fehler, match=r"t2med benötigt Version >=1\.8"):
        system.preflight({"aktion": "pruefen"}, plan_file(system, steps))
    steps[-2]["t2med"] = False
    assert system.preflight({"aktion": "pruefen"}, plan_file(system, steps))[0] == dict(action, t2med=False)
    steps[-1]["version"] = "1.5.8"
    with pytest.raises(fon.Fehler, match="t2med"):
        system.preflight({"aktion": "pruefen"}, plan_file(system, steps))


def test_reject_overwrite_wrong_version_or_role(system):
    installed(system)
    for args in (["--installieren", "--direktapp", "--praxis", "praxis-1"], ["--konfigurieren"]):
        with pytest.raises(fon.Fehler):
            system.preflight(fon.arguments(args))
    plan = plan_file(system, [step("kienzlefon", "3.2.5", aktion="update", praxis="praxis-1")],
                     {"kienzlefon": system.status()})
    with pytest.raises(fon.Fehler, match="Rollenplan"):
        system.preflight({"aktion": "update"}, plan)


@pytest.mark.parametrize("count", ["1 active channel\n0 active calls", "2 active channels", "unknown", "0 active channels\n1 active call"])
def test_busy_even_when_paused(system, count):
    installed(system)
    write(system.root / "bin/asterisk", "#!/bin/sh\nprintf '%s\\n' '" + count + "'\n")
    with pytest.raises(fon.Fehler) as error:
        system.preflight({"aktion": "update"})
    assert error.value.code == 4


@pytest.mark.parametrize("reply", ["", "nein", "n"])
def test_shutdown_guard(reply, monkeypatch):
    previous = {"middleware": {"aktiv": True}, "telepraxis": {"demo": False}}
    after = {"middleware": {"aktiv": False}, "telepraxis": {"demo": True}}
    messages = []
    monkeypatch.setattr("builtins.input", lambda prompt: messages.append(prompt) or reply)
    effects = changes(previous, after)
    assert len(effects) == 2
    with pytest.raises(fon.Fehler) as result:
        confirm(effects)
    assert result.value.code == 2 and "AMI" in messages[0]



class Interrupted(BaseException):
    """Simulated power loss after switching both executable trees."""


class Lab(Wechsel):
    def __init__(self, system):
        super().__init__(system)
        self.units = {WORKER: [False, "disabled"], CONTROL: [True, "enabled"], AI: [False, "enabled"]}
        self.trace = []
        self.failure = None

    def states(self):
        return {name: list(value) for name, value in self.units.items()}

    def command(self, *args, quiet=False):
        self.trace.append(args)
        if args[0] == "systemctl" and args[1] in {"start", "stop"}:
            if args[-1] != "kienzlefon-webinterface-refresh.service":  # oneshot
                self.units[args[-1]][0] = args[1] == "start"

    def prepare_program(self, work):
        write(work / "venv/bin/kienzlefon-worker", "new")
        write(work / "src/pyproject.toml", '[project]\nname="kienzlefon"\nversion="3.2.5"\n')
        shutil.copy(ROOT / "modul.json", work / "src/modul.json")
        return work / "venv/bin"

    def shell(self, command, *args):
        self.trace.append((command, *args))
        if command == "neu":
            installed(self.s, "3.2.5", self.action.get("zustellung", "direktapp") == "direktapp")
            self.units[WORKER] = [True, "enabled"]
        if command == "dialog":
            path = args[0]
            path.write_text(path.read_text().replace("demo=true", "demo=false"))
        if command == "aktivieren":
            write(self.s.etc / "pjsip.conf", "new")
            if self.failure:
                write(self.s.cfg, "[bad]\n")
                write(self.s.cfg.parent / "commander-token-192.0.2.1", "broken")
                raise self.failure

    def verify(self, states, before=None):
        self.trace.append(("verify", before))
        if before is not None:
            assert self.s.status(internal=True) == before
        return self.s.status(internal=True)


def test_update_does_not_initiate_old_socket_pairing(system):
    installed(system, "3.0.2")
    system.cfg.write_text(system.cfg.read_text().replace("[middleware]\naktiv=false", "[middleware]\naktiv=true"))
    lab = Lab(system)
    lab.execute(dict(aktion="update"), None)
    assert system.status()["funktionen"]["t2med"]
    assert not any("pair" in row or "--auto" in row for row in lab.trace)


def test_update_checks_key_prompts_and_refreshes_once_after_watch_restarts(system):
    from kienzlefon.config import CALLBACK_PROMPTS
    from kienzlefon.ivr_keys import GENERATED_PROMPTS

    installed(system)
    lab = Lab(system)
    lab.units[REFRESH_PATH] = [True, "enabled"]
    lab.execute(dict(aktion="update"), None)
    assert set(UPDATE_PROMPTS) == CALLBACK_PROMPTS.keys() | GENERATED_PROMPTS | {"no_selection_closed"}
    generate = next(row for row in lab.trace if "specialist_access" in row)
    assert generate[-len(UPDATE_PROMPTS):] == UPDATE_PROMPTS
    refresh = ("systemctl", "start", "kienzlefon-webinterface-refresh.service")
    assert lab.trace.count(refresh) == 1
    assert lab.trace.index(("systemctl", "stop", REFRESH_PATH)) < lab.trace.index(generate)
    assert lab.trace.index(generate) < lab.trace.index(("systemctl", "start", REFRESH_PATH)) < lab.trace.index(refresh)


def test_failed_update_restores_menu_recording_and_manifest(system, monkeypatch):
    installed(system)
    system.cfg.write_text(system.cfg.read_text() + '\n[pfade]\nansagen_master="/masters"\nansagen="/sounds"\n')
    master = system.root / "masters/specialist_access.wav"
    manifest = master.parent / "manifest.json"
    phone = system.root / "sounds/specialist_access.sln16"
    write(master, "original")
    write(manifest, "{}")
    lab = Lab(system)
    command = lab.command

    def generate(*args, **kwargs):
        if "specialist_access" in args:
            for path in (master, manifest, phone):
                write(path, "changed")
        command(*args, **kwargs)

    monkeypatch.setattr(lab, "command", generate)
    lab.failure = RuntimeError("activation failed")
    with pytest.raises(fon.Fehler) as error:
        lab.execute(dict(aktion="update"), None)
    assert error.value.code == 5
    assert any("specialist_access" in row for row in lab.trace)
    assert master.read_text() == "original" and manifest.read_text() == "{}"
    assert not phone.exists()


def test_update_preserves_paused_and_existing_settings(system):
    installed(system)
    lab = Lab(system)
    original = system.cfg.read_bytes()
    state = lab.states()
    action = dict(aktion="update")
    plan = plan_file(system, [step("kienzlefon", "3.2.5", **action)], {"kienzlefon": system.status()})
    lab.execute(action, plan)
    assert system.cfg.read_bytes() == original
    assert (system.cfg.parent / "commander-token-192.0.2.1").read_text() == "protected"
    assert system.status() == json.loads(system.registration.read_bytes())
    assert system.status()["version"] == "3.2.5"
    assert system.registration.stat().st_mode & 0o777 == 0o600
    assert lab.states() == state
    assert ("systemctl", "start", CONTROL) in lab.trace
    assert not any(row[-1] in {WORKER, AI} for row in lab.trace if row[0] == "systemctl")
    assert not any(row[0] == "dialog" for row in lab.trace)
    assert not system.pending.exists()
    assert (system.opt / "venv/bin/kienzlefon-worker").read_text() == "new"


@pytest.mark.parametrize("interrupt", [False, True])
def test_failure_recovery_and_next_start(system, interrupt):
    installed(system)
    lab = Lab(system)
    lab.failure = Interrupted() if interrupt else RuntimeError("Service could not start")
    previous = system.status()
    original, states = system.cfg.read_bytes(), lab.states()
    system.registry.mkdir(parents=True)
    atomic(system.registration, previous)
    if interrupt:
        with pytest.raises(Interrupted):
            lab.execute(dict(aktion="update"), None)
        assert lab.journal.is_file()
        with pytest.raises(fon.Fehler) as blocked:
            system.status()
        assert blocked.value.code == 4
        lab = Lab(system)
    with pytest.raises(fon.Fehler) as outcome:
        lab.execute(dict(aktion="update"), None)
    assert outcome.value.code == 5
    assert lab.states() == states
    assert system.status() == previous == json.loads(system.registration.read_bytes())
    assert system.cfg.read_bytes() == original and system.cfg.stat().st_mode & 0o777 == 0o640
    assert (system.cfg.parent / "commander-token-192.0.2.1").read_text() == "protected"
    assert (system.etc / "pjsip.conf").read_text() == ""
    assert (system.opt / "venv/bin/kienzlefon-worker").read_text() == "3.0"
    assert not system.pending.exists()


def test_manual_recovery_code_and_process_lock(system):
    installed(system)
    write(system.pending / "stand.json", "bad data")
    with pytest.raises(fon.Fehler) as result:
        Lab(system).execute(dict(aktion="update"), None)
    assert result.value.code == 6 and system.pending.exists()
    with locked(system), pytest.raises(fon.Fehler) as code:
        with locked(system):
            pytest.fail("duplicate lock")
    assert code.value.code == 4


@pytest.mark.parametrize("role", list(fon.ROLES))
def test_first_install_and_registry(system, role):
    (system.root / "srv/telepraxis/praxis-1/inbox").mkdir(parents=True)
    lab = Lab(system)
    action = fon.arguments(["--installieren", "--" + role, "--praxis", "praxis-1"])
    lab.execute(action, None)
    assert system.status() == json.loads(system.registration.read_text())
    assert system.status()["funktionen"][fon.ROLES[role]]
    assert lab.trace[0] == ("neu", "y")
    assert lab.trace[-1][0] == "verify"


def test_identical_status_standalone(system, monkeypatch):
    monkeypatch.setattr("builtins.input", lambda label: "j")
    lab = Lab(system)
    lab.execute(fon.menu(system), None)
    assert lab.trace[0] == ("neu", "n")
    assert system.status() == json.loads(system.registration.read_text())


def test_no_configuration_side_effects_on_refusal(system, monkeypatch):
    installed(system, "3.2.5")
    original = system.cfg.read_text()
    lab = Lab(system)
    answers = iter(["1", ""])
    monkeypatch.setattr("builtins.input", lambda label: next(answers))
    with pytest.raises(fon.Fehler) as code:
        lab.execute({"aktion": "konfigurieren"}, None)
    assert code.value.code == 2 and system.cfg.read_text() == original
    assert not system.registration.exists() and not system.pending.exists()
    assert all(row[0] not in {"aktivieren", "systemctl"} for row in lab.trace)



def test_v2_requires_matching_pbx_without_phone_bindings(system):
    installed(system)
    data = system.config()
    data["middleware"]["aktiv"] = True
    data["control_api"] = {"enabled": True, "pbx_id": "pbx-one"}
    data["telefonie"] = {"phones": [{"kind": "external", "client_ids": ["hausbesuch"]}]}
    system.binding(data)
    target = system.root / "etc/kienzlefon-t2med"
    write(target / "config.toml", '[telephony_control]\npbx_id="andere"\n')
    with pytest.raises(fon.Fehler, match="Anlagenkennung"):
        system.binding(data)


def test_update_legacy_directory_without_questions(system, app_config):
    from kienzlefon.config import load_config
    from kienzlefon.installer_directory import configure

    write(system.env, "KFX_PHONE_LOCAL_CIDR=192.0.2.0/24\nKFX_PHONE_ENDPOINT_201_PASSWORD=preserved\n"
                      "KFX_PHONE_IN_SIP_DOMAIN=sip.example.org\n"
                      "KFX_PHONE_IN_SIP_PASSWORD=first\nKFX_PHONE_IN_SIP_USER=first\n")
    original = tomllib.loads(app_config.source.read_text())
    configure(app_config.source, system.env, migrate_only=True)
    cfg = load_config(app_config.source)
    assert cfg.directory.phones["201"].password == "preserved"
    assert cfg.directory.cidr == "192.0.2.0/24"
    updated = tomllib.loads(app_config.source.read_text())
    assert {k: v for k, v in updated.items() if k != "telefonie"} == original
    current = app_config.source.read_bytes()
    configure(app_config.source, system.env, migrate_only=True)
    assert app_config.source.read_bytes() == current


@pytest.mark.parametrize(("role", "demo", "filename"), [("direktapp", "y", ""), ("verschluesseler", "n", "keys/public.pem")])
def test_delivery_shell_with_relative_key(system, app_config, role, demo, filename):
    installed(system, direct=False)
    key = system.cfg.parent / "keys/public.pem"
    key.parent.mkdir()
    shutil.copyfile(app_config.telepraxis.public_key, key)
    bash = shutil.which("bash")
    if subprocess.check_output([bash, "-c", "echo ${BASH_VERSINFO[0]}"], text=True).strip() == "3":
        pytest.skip("Bash 4+ required")
    result = subprocess.run([bash, "-c", r'''
source "$1"
CONFIG_FILE="$2"
CONFIG_DIR="${2%/*}"
VENV="$3"
KZF_ZUSTELLUNG="$4"
ask_yes_no(){ printf -v "$1" n; }
ask_value(){ exit 92; }
collect_delivery_public_key(){ exit 93; }
collect_delivery_configuration
echo "$KZF_DEMO_MODE|$KZF_DELIVERY_PUBLIC_KEY"
''', "_", ROOT / "kienzlefon-installer.sh", system.cfg, sys.prefix, role],
                            cwd=system.root, env=dict(os.environ, PYTHONPATH=str(ROOT)),
                            capture_output=True, text=True, timeout=20)
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines()[-1] == f"{demo}|{filename}"


def test_rejected_new_install_no_local_side_effects(system):
    installed(system)
    with pytest.raises(fon.Fehler) as caught:
        Lab(system).execute(fon.arguments(["--installieren", "--direktapp", "--praxis", "praxis-1"]), None)
    assert caught.value.code == 3 and not system.registry.exists()


def test_real_service_state_and_postchecks(system):
    installed(system, "3.2.5")
    write(system.root / "bin/systemctl", '''#!/bin/sh
if [ "$2" = kienzlefon-worker.service ]; then
    echo LoadState=loaded
    echo ActiveState=inactive
    echo UnitFileState=enabled
else
    echo LoadState=not-found
fi
''')
    write(system.root / "bin/asterisk", '#!/bin/sh\necho "praxis has 0 calls"\n')
    stage = Wechsel(system)
    for name in ("config", "transfer-setup", "queue-setup"):
        tool = stage.live / ("kienzlefon-" + name)
        write(tool, '#!/bin/sh\nexit 0\n')
        tool.chmod(0o755)
    states = stage.states()
    assert states == {WORKER: [False, "enabled"]}
    assert stage.verify(states) == system.status()
    write(stage.live / "kienzlefon-queue-setup", '#!/bin/sh\nexit 1\n')
    with pytest.raises(fon.Fehler) as caught:
        stage.verify(states)
    assert caught.value.code == 1 and not system.registration.exists()


def test_reference_universalinstaller(system):
    """Run the joint installation plan through the local Universalinstaller."""
    reference = ROOT.parent / "kombi-installer-fon-fax/kienzlefon-installieren.sh"
    sources = {"kienzlefax": "kienzlefax", "kienzlefon-app": "ionos", "kienzlefon": "kienzlefon", "t2med": "T2med-asterisk"}
    if not reference.is_file() or not all((ROOT.parent / path / "modul.json").is_file() for path in sources.values()):
        pytest.skip("Sibling projects not available")
    installer_version = next(line.removeprefix("VERSION=") for line in reference.read_text().splitlines()
                             if line.startswith("VERSION="))
    if fon.version(installer_version) < fon.version("1.13"):
        pytest.skip("Contract test requires Universalinstaller 1.13 or newer")
    installed(system)
    original = system.status()
    Lab(system).execute({"aktion": "update"}, None)
    plan = system.root / "plan.json"
    code = '''
from pathlib import Path
import sys
script = Path(sys.argv[1])
body = script.read_text().split("3<<'PYTHON_TOOL'\\n", 1)[1].split('if __name__ == "__main__":', 1)[0]
exec(compile(body, str(script), "exec"), globals())
REGISTRY = Path(sys.argv[4])
projects = json.loads(sys.argv[5])
packages = {}
for name, path in projects.items():
    meta = manifest_data(name, (BASE.parent / path / "modul.json").read_bytes())
    packages[name] = Package(Path(name + ".tar.gz"), "d" * 64, meta)
module_call(BASE.parent, packages[FON].meta, ["--status"])
before = status_data(FON, sys.argv[6])
actual = status_data(FON, (REGISTRY / "kienzlefon.json").read_bytes())
verify_result({"modul": FON, "aktion": "update", "version": packages[FON].version}, before, actual)
requests = {FAX: {"aktion": "installieren", "rollenplan": "kim-fon"},
            APP: {"aktion": "installieren", "rollenplan": "app", "praxis": "praxis-1"},
            FON: {"aktion": "installieren", "praxis": "praxis-1", "zustellung": "direktapp", "t2med": True},
            T2: {"aktion": "installieren"}}
REGISTRY = REGISTRY.parent / "empty"
plan = make_plan(requests, {}, packages, "praxis")
Path(sys.argv[7]).write_text(json.dumps(plan))
print(json.dumps(arguments(FON, requests[FON])))
'''
    args = subprocess.check_output([sys.executable, "-IBc", code, reference, installer_version, "--info",
                                    system.registry, json.dumps(sources), json.dumps(original), plan],
                                   cwd=system.root, text=True, timeout=30)
    empty = fon.Anlage(system.root / "neu")
    expected = fon.arguments(json.loads(args))
    parsed = json.loads(plan.read_text())
    middleware = next(item for item in parsed["schritte"] if item["modul"] == "t2med")
    if fon.version(middleware["version"]) < fon.version("1.8"):
        with pytest.raises(fon.Fehler, match=r">=1\.8"):
            empty.preflight({"aktion": "pruefen"}, plan)
        middleware["version"] = "1.8"
        plan.write_text(json.dumps(parsed))
    assert empty.preflight({"aktion": "pruefen"}, plan)[0] == expected



@pytest.mark.parametrize("event", ["new-call", "worker-paused", "config-changed", "failed-validation"])
def test_changes_during_preparation_are_not_overwritten(system, event):
    installed(system)
    original = system.cfg.read_bytes()

    class Concurrent(Lab):
        def prepare(self, work, cfg, before):
            if event == "failed-validation":
                raise fon.Fehler("Modell fehlt.", 1)
            effects = super().prepare(work, cfg, before)
            if event == "config-changed":
                system.cfg.write_bytes(original + b"\n# Admin\n")
            return effects

        def snapshot(self, work, before):
            record = super().snapshot(work, before)
            if event == "new-call":
                write(system.root / "bin/asterisk", "#!/bin/sh\necho '1 active channel'\n")
            if event == "worker-paused":
                self.units[CONTROL][0] = False
            return record

    lab = Concurrent(system)
    with pytest.raises(fon.Fehler) as result:
        lab.execute({"aktion": "update"}, None)
    assert result.value.code == (1 if event == "failed-validation" else 4)
    assert system.cfg.read_bytes() == original + (b"\n# Admin\n" if event == "config-changed" else b"")
    assert not system.pending.exists() and not system.registration.exists()
    assert not any(args[0] in ("aktivieren", "systemctl") for args in lab.trace)
    assert not list(system.opt.glob("wechsel-*"))
    assert system.status()["version"] == "3.0"


def test_recovery_waits_for_fax(system):
    installed(system)
    lab = Lab(system)
    lab.failure = Interrupted()
    with pytest.raises(Interrupted):
        lab.execute({"aktion": "update"}, None)
    write(system.root / "bin/asterisk", "#!/bin/sh\necho '2 active channels'\n")
    with pytest.raises(fon.Fehler) as held:
        Lab(system).execute({"aktion": "update"}, None)
    assert held.value.code == 4 and lab.journal.exists()
    write(system.root / "bin/asterisk", "#!/bin/sh\necho '0 active channels'\n")
    with pytest.raises(fon.Fehler) as recovered:
        Lab(system).execute({"aktion": "update"}, None)
    assert recovered.value.code == 5 and not lab.journal.exists()


def test_dependency_versions_and_legacy_env(system):
    write(system.env, "export KFX_PHONE_QUEUE_ENABLED='y' # Praxis\n")
    system.fax()
    action = {"aktion": "installieren"}
    manifest = fon.package(ROOT)
    legacy = system.root / "opt/kienzlefon-t2med/src/Version.php"
    write(legacy, "    public const CURRENT = '1.5.9';\n")
    with pytest.raises(fon.Fehler, match="1.6.0"):
        system.prerequisites(action, [], False, manifest)
    write(legacy, "    public const CURRENT = '1.6.0';\n")
    system.prerequisites(action, [], False, manifest)
    write(system.root / "usr/local/lib/kienzlefax-installer/release/modul.json",
          '{"modul":"kienzlefax","version":"3.3.18"}')
    with pytest.raises(fon.Fehler, match="3.3.19"):
        system.prerequisites(action, [], False, manifest)



def test_legacy_distribution_without_source_restored(system):
    installed(system)
    shutil.rmtree(system.opt / "src")
    metadata = system.opt / "venv/lib/python3.11/site-packages/kienzlefon-3.0.dist-info/METADATA"
    write(metadata, "Name: kienzlefon\nVersion: 3.0\n")
    lab = Lab(system)
    lab.failure = RuntimeError("failed activation")
    with pytest.raises(fon.Fehler) as caught:
        lab.execute({"aktion": "update"}, None)
    assert caught.value.code == 5
    assert not (system.opt / "src").exists()
    assert metadata.is_file() and system.status()["version"] == "3.0"


def test_failed_new_install_does_not_claim_success(system):
    (system.root / "srv/telepraxis/praxis-1/inbox").mkdir(parents=True)

    class FailedInstall(Lab):
        def verify(self, states, before=None):
            raise fon.Fehler("Praxisqueue fehlt.", 1)

    new = FailedInstall(system)
    new.units.clear()
    with pytest.raises(fon.Fehler) as caught:
        new.execute(fon.arguments(["--installieren", "--direktapp", "--praxis", "praxis-1"]), None)
    assert caught.value.code == 5, caught.value.__cause__
    assert not system.status()["version"] and not system.registration.exists()
    assert not system.pending.exists()

