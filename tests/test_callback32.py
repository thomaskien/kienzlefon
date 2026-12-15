"""Call flow through the recording spool, delivery worker and generated Asterisk configuration."""
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from kienzlefon.agi import AgiHangup
from kienzlefon.asterisk import install_asterisk_config
from kienzlefon.config import CONTACT_FIELDS, ConfigError, load_config
from kienzlefon.ivr import IVR
from kienzlefon.migration import migrate_config
from kienzlefon.models import CallState, RecordingResult, SHORT_CALLBACKS
from kienzlefon.spool import WorkingCall
from kienzlefon.webadmin import _validate_save_request, _render_updated_config, WebAdminError
from kienzlefon.worker import Worker


class Channel:
    def __init__(self, number, outcome):
        self.environment = {"agi_callerid": number}
        self.outcome = outcome
        self.actions = []
        self.values = {}

    def set_variable(self, key, value):
        self.values[key] = value

    def stream_file(self, path, *_):
        self.actions.append(path.name)

    def goto(self, dest):
        self.actions.append(dest)

    def record(self, path, **_):
        self.actions.append(path.name)
        if path.name == "telefon.wav" or self.outcome in ("speech", "hangup_audio"):
            path.write_bytes(b"R" * 100)
        if path.name == "grund.wav" and self.outcome.startswith("hangup"):
            raise AgiHangup()
        return RecordingResult(path, "ERROR" if self.outcome == "error" else "SILENCE", path.exists())


def flow(cfg, number="0233188888", outcome="speech", empty=False, healthy=True):
    cfg = replace(cfg, ivr=replace(cfg.ivr, contact_mode="callback", callback_without_message=empty))
    ivr = IVR(cfg, Channel(number, outcome))
    ivr._worker_healthy = lambda: healthy
    return ivr


def process(ivr, message="Termin", number="02331 99999"):
    ivr.spool.initialize()
    claimed = ivr.spool.claim_next()
    if not claimed:
        return None
    worker = Worker(ivr.config, transcriber=SimpleNamespace(
        transcribe=lambda path, _: number if path.name == "telefon.wav" else message))
    worker.process(WorkingCall(claimed.path, ivr.config.practice.timezone))
    ready = next(iter(ivr.spool.calls(CallState.READY)))
    if (ivr.config.telepraxis.output_directory / (ready.call_id + ".json.enc")).exists():
        return ready.load()
    return None


@pytest.mark.parametrize("digit", ["1", None, "7"])
def test_open_menu_uses_same_short_recording(app_config, monkeypatch, digit):
    ivr = flow(app_config)
    monkeypatch.setattr(type(app_config), "phone_is_open", lambda *_: True)
    attempts = []
    ivr._main_menu = lambda: attempts.append(1)
    ivr.run_menu(digit)
    assert len(attempts) == {"1": 0, "7": 1, None: 2}[digit]
    assert ivr.channel.actions == (["invalid"] if digit == "7" else []) + ["callback_direct", "grund.wav"]
    record = process(ivr)
    assert record["typ"] == "rueckruf_tel_grund" and record["telefon"] == "0233188888"
    assert record["grund"] == "Rückruf – direkt\nTermin"


@pytest.mark.parametrize("reason", ["direct", "full", "timeout"])
def test_unknown_number_and_hangup_preserve_recording(app_config, reason):
    ivr = flow(app_config, "unknown", "hangup_audio")
    ivr.run_callback(reason)
    assert ivr.channel.actions == ["callback_number", "telefon.wav", "callback_" + reason, "grund.wav"]
    record = process(ivr)
    assert record["telefon"] == "02331 99999" and record["grund"] == SHORT_CALLBACKS["callback_" + reason] + "\nTermin"


@pytest.mark.parametrize("enabled", [False, True])
@pytest.mark.parametrize("outcome", ["hangup", "silence", "speech"])
@pytest.mark.parametrize("caller,number", [("201", ""), ("unknown", ""), ("unknown", "02331 444")])
def test_optional_empty_callback_needs_number(app_config, enabled, outcome, caller, number):
    ivr = flow(app_config, caller, outcome, enabled)
    ivr.run_callback("full")
    record = process(ivr, "", number)
    assert bool(record) == (enabled and (caller == "201" or bool(number)))
    if record:
        assert record["grund"] == "Rückruf – Warteschlange voll\nKeine Nachricht hinterlassen."


@pytest.mark.parametrize("healthy", [True, False])
def test_failure_routes_once_without_creating_empty_callback(app_config, healthy):
    ivr = flow(app_config, outcome="error", empty=True, healthy=healthy)
    ivr.run_callback("timeout")
    assert ivr.channel.values["KZF_CALLBACK_BYPASS"] == "1"
    assert ivr.channel.actions[-2:] == ["whisper_failure", app_config.ivr.queue_context]
    assert process(ivr) is None


def test_config_defaults_admin_and_upgrade(app_config, monkeypatch):
    cfg = app_config
    values = {k: getattr(cfg.ivr, k) for k in CONTACT_FIELDS}
    assert values == dict(contact_mode="queue", callback_limit_enabled=False, callback_limit=3,
                          callback_timeout_enabled=False, callback_timeout=120, callback_without_message=False)
    monkeypatch.setattr("kienzlefon.directory.load_env", lambda: {"KFX_QUEUE_MAX_WAITING": "5"})
    job = dict(config_hash="0" * 64, contact=dict(values, callback_limit_enabled=True, callback_timeout_enabled=True,
               callback_without_message=True, callback_timeout=78))
    new = _render_updated_config(cfg.source.read_text(), _validate_save_request(job, cfg))
    cfg.source.write_text(new)
    fresh = load_config(cfg.source)
    assert {k: getattr(fresh.ivr, k) for k in CONTACT_FIELDS} == job["contact"]
    for change in (dict(callback_limit=5), dict(callback_limit=True), dict(callback_timeout=0),
                   dict(contact_mode="typo"), dict(callback_without_message=1)):
        with pytest.raises(WebAdminError):
            _validate_save_request(dict(job, contact=dict(job["contact"], **change)), cfg)
    prefix = "Ich werde jetzt eine Nachricht für die Praxis aufnehmen. "
    cfg.source.write_text(new.replace(prefix, ""))
    assert migrate_config(cfg.source, Path("config/kienzlefon.toml.example"), preserve=True)
    assert load_config(cfg.source).prompts.values["no_selection_closed"].startswith(prefix)


@pytest.mark.parametrize("mode,limit,timer", [("queue", True, True), ("queue", True, False),
                                               ("queue", False, True), ("callback", True, True)])
def test_generated_kfx_queue_is_reversible(app_config, tmp_path, mode, limit, timer):
    cfg = replace(app_config, ivr=replace(app_config.ivr, contact_mode=mode,
                  callback_limit_enabled=limit, callback_timeout_enabled=timer))
    etc = tmp_path / "etc"
    etc.mkdir()
    for name in ("pjsip.conf", "features.conf", "queues.conf", "extensions.conf"):
        (etc / name).write_text("[general]\n")
    (etc / "queues-kfx.conf").write_text("[praxis]\nmaxlen=5\nmember => PJSIP/201,0\n")
    path = etc / "extensions-kfx-telefonie.conf"
    path.write_text("""[kfx-phone-in]
 same => n(accepted),Goto(kfx-phone-queue,s,1)
[kfx-phone-queue]
exten => s,1,NoOp(KienzleFax Telefoniewarteschlange)
 same => n,Set(KFX_QUEUE_WAITING=${QUEUE_WAITING_COUNT(praxis)})
 same => n,GotoIf($[${KFX_QUEUE_WAITING} >= 5]?full)
 same => n,Answer()
 same => n,Queue(praxis,r)
 same => n,GotoIf($["${QUEUESTATUS}"="FULL"]?full)
 same => n,Hangup()
 same => n(full),Hangup(17)
[kfx-phone-local]
exten => _X.,1,NoOp(KienzleFax Telefonie ausgehend)
 same => n(dial),Set(CALLERID(num)=4923311234)
 same => n,Dial(PJSIP/${EXTEN}@kfx-phone-in-endpoint,120)
""")
    install_asterisk_config(app_config, etc)
    original = path.read_text()
    install_asterisk_config(cfg, etc)
    text = path.read_text()
    assert text.index("KZF_CALLBACK_BYPASS") < text.index("KFX_QUEUE_WAITING")
    assert '"${QUEUE_PRIO}"!=""' in text
    assert ("Goto(kzf-callback,direct,1)" in text) == (mode == "callback")
    assert ("B(kzf-callback-unlock^s^1)" in text) == (mode == "queue" and limit)
    assert ("KZF_LIMIT=3" in text) == (mode == "queue" and limit)
    assert ("KZF_WAIT=120" in text and ",,,${KZF_WAIT})" in text and '"TIMEOUT"' in text) == (mode == "queue" and timer)
    own = (etc / "extensions-kienzlefon.conf").read_text()
    assert "8802,1,Goto(kfx-phone-queue,s,1)" in own and "8803,1,Goto(kienzlefon-pharmacy-queue,s,1)" in own
    assert "[kzf-callback]" in own and "KZF_WAIT" not in own
    install_asterisk_config(cfg, etc)
    assert text == path.read_text()
    with pytest.raises(ConfigError):
        install_asterisk_config(replace(cfg, ivr=replace(cfg.ivr, contact_mode="queue", callback_limit_enabled=True,
                                                        callback_limit=5)), etc)
    assert text == path.read_text()
    install_asterisk_config(app_config, etc)
    assert original == path.read_text()
