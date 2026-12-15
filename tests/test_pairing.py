"""Upgrade checks. A phone is never bound to a workstation, including on old installations."""
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest

from kienzlefon import control_transition as transition, directory, directory_admin, middleware
from kienzlefon.config import load_config
from kienzlefon.control_link import sha
from kienzlefon.webadmin import _set_toml_value
from tests.test_control31 import cfg, server, service, headers, pair, send


def test_removed_routes_and_old_bearer_are_inert(server):
    base = server.config.source.parent
    middleware.private_write(base / "call-identities.json", json.dumps({"schema_version": 1, "identities": [
        {"id": "t2med-phone", "token_sha256": sha("c" * 64), "allowed_clients": ["laptop"]},
        {"id": "t2med-directory", "token_sha256": sha("d" * 64), "allowed_clients": []}]}))
    middleware.private_write(base / "t2med-pairing.json", json.dumps({
        "pbx_id": "praxis", "state": "committed",
        "clients": {"laptop": {"extension": "300", "permissions": ["read", "dial"]}}}))
    middleware.private_write(base / ".t2med-probe.json", "{}")
    pair(server, [])
    for name in ("directory", "state?client_id=laptop", "directory?pairing_id=" + str(uuid4())):
        for token in ("c"*64, "d"*64):
            assert send(server, name, token=token)[0] == 401
    assert send(server, "state?client_id=laptop")[0] == 400
    assert send(server, "state?extension=300", extra_headers=headers(server, "300"))[0] == 200
    assert "laptop" not in str(server.links.overview(server.config))


def test_device_states_are_independent_from_mobile_target(server):
    pair(server)
    revision = send(server, "directory")[1]["revision"]
    for raw, expected in [("UNAVAILABLE", "offline"), ("RINGING", "ringing"), ("INUSE", "busy"),
                          ("NOT_INUSE", "idle"), ("UNKNOWN", "unknown")]:
        for ext in ("201", "300"):
            server.calls.event({"event": "DeviceStateChange", "device": "PJSIP/" + ext, "state": raw})
        data = send(server, "directory")[1]
        assert data["revision"] == revision
        states = {e["extension"]: e["state"] for e in data["extensions"]}
        assert states["201"] == expected and states["300"] == "idle"
    server.calls.calls["x"] = {"phase": "calling_employee", "source_extension": "300", "legs": {}}
    assert server.calls.state("300") == "dialing"
    rows = send(server, "directory")[1]["extensions"]
    assert [row["state"] for row in rows if row["extension"] == "300"] == ["busy"]


def test_repeated_legacy_ids_do_not_bind_phones_or_enter_admin(cfg, tmp_path):
    text = cfg.source.read_text().replace("[[telefonie.phones]]", '[[telefonie.phones]]\nclient_ids = ["laptop"]')
    cfg.source.write_text(text)
    updated = load_config(cfg.source)
    assert updated.directory == cfg.directory
    target = tmp_path / "telefonie.json"
    directory_admin.export(updated, target, True)
    assert "laptop" not in target.read_text() and "client_ids" not in target.read_text()
    assert "client_ids" not in directory.render(text, updated.directory, updated.routing_policy)
    row = dict(create=False, extension="300", kind="external", label="Hausbesuch", mobile="01716543210",
               reset_password=False, caller_id="main")
    for stale in (dict(phone=dict(row, client_ids=["laptop"])), dict(phone=row, enable_calls=True)):
        with pytest.raises(ValueError):
            directory.change(updated.directory, "save_phone", stale)


def test_admin_add_and_remove_300_while_retaining_other_stations(server, tmp_path, monkeypatch):
    cfg = server.config
    source = cfg.source
    etc = tmp_path / "asterisk"
    etc.mkdir()
    pair(server)
    before = headers(server)
    start = cfg.directory.phones["201"]
    # Simulate residual files. Their contents must never be used for selecting a phone.
    middleware.private_write(source.parent / "t2med-pairing.json", "{}")
    env = tmp_path / "kfx.env"
    env.write_text("")
    def temporary(text):
        path = tmp_path / "change.toml"
        path.write_text(text)
        return path
    worker = SimpleNamespace(config_path=source, _temporary_config=temporary,
                             _replace_config=lambda temp: temp.replace(source))
    monkeypatch.setattr("kienzlefon.control_api.STATE_DIR", tmp_path / "journal")
    monkeypatch.setattr("kienzlefon.control_api.read_ami", lambda path: None)
    monkeypatch.setattr("kienzlefon.telephony_ami.AsteriskPlant",
                        lambda _: SimpleNamespace(connect=lambda: None, channels=lambda: {}, connection=None))
    monkeypatch.setattr(directory_admin, "_cli", lambda _: None)
    monkeypatch.setattr("kienzlefon.asterisk.install_asterisk_config", lambda *args: None)
    monkeypatch.setattr(directory_admin, "idle", lambda: None)
    # All forms were opened together, before either TOML or the fax environment changed.
    snapshot = dict(revision=directory_admin.revision(load_config(source), env),
                    config_hash=hashlib.sha256(source.read_bytes()).hexdigest())
    env.write_text("# independent update\n")
    def change(**values):
        job = dict(values, **snapshot)
        directory_admin.apply(worker, job, etc, env)
        server._current_config()
        assert server.config.directory.phones["201"] == start
        assert send(server, "state?extension=201", extra_headers=before)[0] == 200
        assert send(server, "routing/access")[1]["granted"]

    change(action="save_phone", phone=dict(create=False, extension="300", label="Hausbesuch Süd"))
    change(action="save_phone", phone=dict(create=False, extension="300", mobile="01716543211"))
    assert server.config.directory.phones["300"].label == "Hausbesuch Süd"
    assert server.config.directory.phones["300"].mobile == "01716543211"
    old = headers(server, "300")
    change(action="delete_phone", extension="300")
    assert send(server, "state?extension=300", extra_headers=old)[0] == 403
    change(action="save_phone", phone=dict(create=True, extension="300", kind="external", label="Hausbesuch",
                                           mobile="01716543210", reset_password=False, caller_id="main"))
    assert send(server, "state?extension=300", extra_headers=old)[0] == 409
    assert send(server, "state?extension=300", extra_headers=headers(server, "300"))[0] == 200


def test_admin_has_no_phone_bindings():
    php = Path("webinterface/admin.php").read_text()
    for obsolete in ("Arbeitspl", "workplace", "t2med-pairing", "repair_t2med", "enable_calls", "client_id"):
        assert obsolete not in php
    assert "data-routing-grant" not in php and "directory_allowed" in php


@pytest.mark.parametrize("reply", ["", "1 active channel\n0 active calls", "0 active channels\n1 active call"])
def test_idle_guard_fails_closed(monkeypatch, reply):
    monkeypatch.setattr(transition, "_cli", lambda _: reply)
    with pytest.raises(ValueError):
        transition.idle()


def test_activate_existing_control_uses_previous_id(app_config, tmp_path):
    text = _set_toml_value(app_config.source.read_text(), "middleware", "aktiv", True)
    app_config.source.write_text(_set_toml_value(text, "anrufstatistik", "pbx_id", "existing-id"))
    transition.prepare_control(app_config.source, tmp_path)
    config = load_config(app_config.source)
    assert config.control_api.enabled and config.control_api.pbx_id == "existing-id"
    before = app_config.source.read_bytes()
    transition.prepare_control(app_config.source, tmp_path)
    assert app_config.source.read_bytes() == before
    (tmp_path / "config.toml").write_text('[telephony_control]\npbx_id="different-machine"\n')
    with pytest.raises(ValueError):
        transition.prepare_control(app_config.source, tmp_path)
    assert app_config.source.read_bytes() == before


def test_removed_extension_never_enables_a_suspended_routing_grant(server):
    info = pair(server, [], ["directory", "read"])
    with server.links.transaction(server.config) as raw:
        entry = raw["entries"][info["installation_id"]]
        mixed = {"previous": {"extension": "444", "permissions": ["read", "routing"]}}
        entry.update(requested=mixed, approved=mixed, checks={"state/previous": 1})
    current = send(server, "connection")[1]
    assert not current["clients"] and not current["pending"]
    assert not send(server, "routing/access")[1]["granted"]
    assert send(server, "state?extension=300", extra_headers=headers(server, "300"))[0] == 200
