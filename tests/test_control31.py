from dataclasses import replace
from datetime import datetime
import hashlib
import http.client
import json
import socket
import ssl
import threading
import time
from types import SimpleNamespace
from uuid import uuid4

import pytest

from kienzlefon import control_listener as listener, directory, directory_admin, middleware
from kienzlefon.config import load_config
from kienzlefon.control_api import ControlService, ControlServer, encode_credentials
from kienzlefon.control_link import RIGHTS, LINK, sha
from kienzlefon.control_statistics import Statistics, ZONE
from kienzlefon.telephony_control import ControlError, Journal
from kienzlefon.webadmin import _set_toml_value


def desk(key="desk", ext="201", permissions=("read", "dial", "transfer", "routing")):
    return {"client_id": key, "extension": ext, "permissions": list(permissions)}


def unused():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@pytest.fixture
def cfg(app_config, tmp_path):
    env = {"KFX_PHONE_ENDPOINT_201_PASSWORD": "original", "KFX_PHONE_IN_SIP_DOMAIN": "sip.example.org",
           "KFX_PHONE_IN_SIP_USER": "incoming", "KFX_PHONE_IN_SIP_PASSWORD": "provider-secret"}
    book = directory.initial(app_config, env)
    book.phones["300"] = directory.Phone("300", "Hausbesuch", "external", mobile="01716543210", caller_id="main")
    policy = replace(directory_admin.updated_policy(app_config, book), remote_enabled=True)
    text = directory.render(app_config.source.read_text(), book, policy)
    text = text.replace("port = 8767", f"port = {unused()}")
    for k, v in dict(enabled=True, pbx_id="praxis", credentials_file=str(tmp_path / "v1.json")).items():
        text = _set_toml_value(text, "control_api", k, v)
    app_config.source.write_text(_set_toml_value(text, "anrufstatistik", "pbx_id", "praxis"))
    cfg = load_config(app_config.source)
    middleware.private_write(cfg.control_api.credentials_file,
                             encode_credentials({"t2med-counters": (sha("b" * 64), set())}))
    return cfg


@pytest.fixture
def service(cfg, tmp_path):
    plant = SimpleNamespace(connected=True, sessions=1, channels=lambda: {}, variable=lambda *_: "",
                            _action=lambda *a, **k: [], topology_generation=0, routing_generation=0)
    service = ControlService(cfg, Journal(tmp_path / "journal"), plant)
    service.epoch = service.calls.epoch = str(uuid4())
    service.calls.synced = time.monotonic()
    service.calls.session = 1
    service.statistics.capture([], 1)
    return service


@pytest.fixture
def server(service):
    with ControlServer(service) as httpd, listener.Listeners(service) as watch:
        cfg = service.config
        listener.configure(cfg, "127.0.0.1", "127.0.0.1", cfg.control_api.port, False)
        watch.check()
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        try:
            yield service
        finally:
            httpd.shutdown()
            thread.join(3)


def send(service, path, body=None, token="a" * 64, prefix="/control/v2/", extra_headers=None):
    conn = http.client.HTTPConnection("127.0.0.1", service.control_settings.port, timeout=4)
    try:
        headers = {"Content-Type": "application/json"}
        headers.update(extra_headers or {})
        if token:
            headers["Authorization"] = "Bearer " + token
        conn.request("GET" if body is None else "POST", prefix + path,
                     None if body is None else json.dumps(body), headers)
        response = conn.getresponse()
        text = response.read().decode()
        assert "01716543210" not in text and "provider-secret" not in text
        return response.status, json.loads(text)
    finally:
        conn.close()


def routing(key="desk"):
    return desk(key, "", ("routing",))


def headers(service, ext="201"):
    book = send(service, "directory")[1]
    row, = [r for r in book["extensions"] if r["extension"] == ext]
    return {"X-Kienzlefon-Session": str(uuid4()), "X-Kienzlefon-Instance": row["instance_id"],
            "X-Kienzlefon-Revision": book["revision"]}


def pair(service, clients=None, scopes=RIGHTS):
    calls = {"directory", "read"} <= set(scopes)
    code = service.links.issue(service.config, list(scopes), directory_allowed=calls)
    body = dict(code=code, token_sha256=sha("a" * 64), clients=[routing()] if clients is None else clients)
    if calls:
        body["phone_access"] = {"mode": "directory"}
    status, data = send(service, "pair", body, "")
    assert status == 200 and data["available"] and code not in str(data)
    assert send(service, "pair", body, "")[0] == 401
    assert code not in service.links.path.read_text() and "a" * 64 not in service.links.path.read_text()
    assert service.links.path.stat().st_mode & 0o777 == 0o600
    return data


@pytest.mark.parametrize("target, dialed", [
    ("01716543210", "01716543210"),
    ("+491716543210", "00491716543210"),
    ("00491716543210", "00491716543210"),
    ("491716543210", "491716543210"),
])
def test_direct_dial_to_mobile_behind_extension(server, target, dialed):
    pair(server)
    actions = []
    server.plant._action = lambda action, **fields: actions.append((action, fields))
    auth = headers(server)
    body = dict(pbx_id="praxis", request_id=str(uuid4()), extension="201", target_type="external", target=target)
    status, data = send(server, "calls", body, extra_headers=auth)
    assert status == 202 and data["request"]["state"] == "accepted"
    assert send(server, "calls", body, extra_headers=auth) == (status, data)
    assert len(actions) == 1
    action, fields = actions[0]
    assert action == "Originate" and fields["Channel"] == "PJSIP/201"
    assert "__KF3_TYPE=external" in fields["Variable"]
    assert "__KF3_TARGET=" + dialed in fields["Variable"]
    assert send(server, "state?extension=201", extra_headers=auth)[1]["calls"][0]["peer_number"] == ""
    call_id = data["request"]["call_id"]
    assert send(server, f"calls/{call_id}?extension=201", extra_headers=auth)[1]["call"]["peer_number"] == ""
    assert target not in str(send(server, "directory")[1])


def test_direct_dial_keeps_external_target_guards(server):
    pair(server)
    for target in ("300", "09001234567", server.config.directory.lines["main"].did):
        auth = headers(server)
        body = dict(pbx_id="praxis", request_id=str(uuid4()), extension="201", target_type="external", target=target)
        status, data = send(server, "calls", body, extra_headers=auth)
        assert status == 400 and data["error"]["code"] == "invalid_target"


def test_one_key_full_service_and_legacy_coexistence(server):
    connected = pair(server)
    assert send(server, "connection") == (200, connected)
    assert send(server, "connection", token="e" * 64)[0] == 401
    assert send(server, "state", token="b" * 64, prefix="/control/v1/")[0] == 200
    assert send(server, "state", prefix="/control/v1/")[0] == 401
    for route in ("plant/capabilities", "plant/state", "routing/workplaces"):
        code, result = send(server, route)
        assert code == 200 and result["schema_version"] == 1
    assert send(server, "routing/workplaces")[1]["client_ids"] == ["desk"]
    assert send(server, "directory")[1]["revision"] == connected["revision"]
    assert send(server, "state?extension=201", extra_headers=headers(server))[1]["revision"] == connected["revision"]
    assert send(server, "state?client_id=anonymous")[0] == 400
    assert send(server, "statistics")[1]["call_statistics"]["today"]["incoming_calls"] == 0
    assert send(server, "occupancy")[1]["busy"] is False
    server.plant.channels = lambda: {"fax": {"channel": "fax"}}
    assert send(server, "occupancy")[1]["active_channels"] == 1
    assert send(server, "occupancy")[1]["busy"] is True
    server.plant.connected = False
    assert send(server, "occupancy")[0] == 503
    assert not send(server, "connection")[1]["available"]


def test_revocation_and_no_implicit_expansion(server):
    base = pair(server, [])
    key = base["installation_id"]
    request = dict(revision=base["revision"], clients=[routing(), routing("home")])
    code, result = send(server, "connection", request)
    assert code == 200 and result["pending"] == ["desk", "home"] and not result["clients"]
    assert send(server, "connection", request)[0] == 409
    assert send(server, "state?extension=300", extra_headers=headers(server, "300"))[0] == 200
    server.links.administer(server.config, "approve", key, result["revision"], list(RIGHTS), [routing("home")])
    data = send(server, "connection")[1]
    assert data["pending"] == ["desk"] and data["clients"] == [routing("home")]
    code, data = send(server, "connection", dict(revision=data["revision"], clients=[]))
    assert code == 200 and not data["clients"]
    assert send(server, "routing/workplaces")[1]["client_ids"] == []
    assert send(server, "state?extension=300", extra_headers=headers(server, "300"))[0] == 200
    for action, expected in (("block", 401), ("unblock", 200), ("revoke", 401)):
        server.links.administer(server.config, action, key, data["revision"])
        assert send(server, "directory")[0] == expected


def test_directory_only_and_invalid_grants(server):
    pair(server, [], ["directory"])
    assert send(server, "directory")[0] == 200
    for path in ("plant/state", "statistics", "state?client_id=desk", "routing/workplaces"):
        assert send(server, path)[0] == 403
    code = server.links.issue(server.config, ["read"])
    for clients in ([desk("*")], [desk(), desk()], [desk(permissions=["all"])]):
        assert send(server, "pair", dict(code=code, token_sha256=sha("c" * 64), clients=clients), "")[0] == 400
    assert send(server, "pair", dict(code=code, token_sha256=sha("b" * 64), clients=[]), "")[0] == 403
    with server.links.transaction(server.config) as state:
        state["invite"]["expires"] = 0
    assert send(server, "pair", dict(code=code, token_sha256=sha("c" * 64), clients=[]), "")[0] == 401


def test_private_tls_binding_and_stable_fingerprint(service):
    port = unused()
    cfg = service.config
    with pytest.raises(ValueError):
        listener.configure(cfg, "127.0.0.1", "127.0.0.1", cfg.control_api.port, True)
    options = listener.configure(cfg, "127.0.0.1", "127.0.0.1", port, True)
    assert listener.configure(cfg, "127.0.0.1", "127.0.0.1", port, True) == options
    with listener.Listeners(service) as watch:
        watch.check()
        listener.wait_ready(service.journal.directory, options)
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx.load_verify_locations(cafile=str(next(cfg.source.parent.glob("control-tls-*.pem"))))
        conn = http.client.HTTPSConnection("127.0.0.1", port, context=ctx, timeout=5)
        conn.connect()
        assert hashlib.sha256(conn.sock.getpeercert(binary_form=True)).hexdigest() == options["fingerprint"]
        conn.request("GET", "/control/v1/state")
        assert conn.getresponse().status == 404
        conn.close()


@pytest.mark.parametrize("bind,source,tls", [("0.0.0.0", "127.0.0.1", True), ("8.8.8.8", "10.1.1.1", True),
                      ("192.168.10.1", "192.168.10.5", False), ("127.0.0.1", "10.1.1.3", True),
                      ("192.168.10.1", "0.0.0.0", True), ("10.0.0.1", "fd00::2", True)])
def test_bad_network(cfg, bind, source, tls):
    with pytest.raises(ValueError):
        listener.validate(cfg, dict(bind=bind, source=source, port=8767, tls=tls))


def test_statistics_persistence_dedup_and_gap(service, monkeypatch):
    stamp = datetime(2026, 10, 25, 16, tzinfo=ZONE).timestamp()
    monkeypatch.setattr(time, "time", lambda: stamp)
    uid = str(uuid4())
    item = dict(event="UserEvent", userevent="KienzlefonCallEntered", schemaversion="1",
                pbxid="praxis", callid=uid, enteredat=str(int(stamp)))
    stats = Statistics(service.journal, "praxis")
    event = dict(item, userevent="KienzlefonCallRoute", route="queue")
    stats.capture([item, item, event, event, dict(item, callid=str(uuid4()), pbxid="other")], 1)
    data = stats.today(True)
    assert data["period_start"].endswith("+02:00") and data["period_end"].endswith("+01:00")
    assert data["incoming_calls"] == 1 and len(data["routes"]) == 11 and data["unclassified_calls"] == 0
    assert [row["id"] for row in data["routes"] if row["incoming_calls"]] == ["queue"]
    again = Statistics(service.journal, "praxis")
    assert again.today(True) == data
    again.capture([], 2, gap=True)
    assert again.today(True)["reason_code"] == "capture_gap"


def test_staged_migration(server, monkeypatch, tmp_path):
    path = server.config.source
    text = path.read_text()
    for name, value in (("aktiv", True), ("nebenstellen", ["201"]), ("click_to_dial", True)):
        text = _set_toml_value(text, "middleware", name, value)
    path.write_text(text)
    server.config = load_config(path)
    server.calls.config_bytes = path.read_bytes()
    etc = tmp_path / "asterisk"
    etc.mkdir()
    middleware.provision(server.config, etc)
    disconnected = []
    monkeypatch.setattr("kienzlefon.control_transition.idle", lambda: None)
    monkeypatch.setattr("kienzlefon.transfer_setup._cli", lambda command: None)
    monkeypatch.setattr("kienzlefon.middleware_setup.disconnect_previous", lambda old, etc: disconnected.append(old))
    pair(server)
    conn = send(server, "connection")[1]
    args = server.config, server.journal.directory, conn["installation_id"], conn["revision"], etc
    with pytest.raises(ValueError, match="fünf Minuten"):
        listener.retire(*args)
    assert middleware.read_connection(path.parent)["enabled"]
    assert send(server, "state?extension=201", extra_headers=headers(server))[0] == 200
    for route in ("directory", "plant/state", "statistics", "occupancy"):
        assert send(server, route)[0] == 200
    assert send(server, "state", token="b" * 64, prefix="/control/v1/")[0] == 200
    listener.retire(*args)
    server.config = load_config(path)
    server.calls.config_bytes = path.read_bytes()
    assert not server.config.middleware.enabled and disconnected[0]["enabled"]
    assert not middleware.read_connection(path.parent)["enabled"]
    assert send(server, "state", token="b" * 64, prefix="/control/v1/")[0] == 403
    assert send(server, "directory")[0] == 200


def test_installer_and_admin(service, monkeypatch, tmp_path):
    cfg = service.config
    base = cfg.source.parent
    journal = service.journal.directory
    monkeypatch.setattr("kienzlefon.middleware_setup.ask",
                        lambda q, default: str(cfg.control_api.port) if "Port" in q else default)
    monkeypatch.setattr("kienzlefon.middleware_setup.yes", lambda q, default: default)
    listener.dialog(cfg.source, True)
    options = json.loads((base / LINK).read_text())
    assert options["bind"] == options["source"] == "127.0.0.1" and not options["tls"]
    assert not (base / "middleware-secret").exists() and not load_config(cfg.source).middleware.enabled
    terminal = tmp_path / "terminal"
    real_open = open
    monkeypatch.setattr("builtins.open", lambda path, *a, **k: real_open(terminal if path == "/dev/tty" else path, *a, **k))
    with listener.Listeners(service) as watch:
        watch.check()
        listener.confirm(cfg, journal)
        assert not (base / "control-invite.json").exists()
        original_code = terminal.read_text().split()[-1]
        assert len(original_code) == 32 and original_code not in service.links.path.read_text()
        listener.dialog(cfg.source, True)
        assert not (base / "control-invite.json").exists()
        state = listener.overview(cfg, journal)
        assert state["ready"]
        job = dict(operation="issue", code_sha256=sha("d" * 32),
                   network_revision=state["network_revision"], permissions=["directory"])
        listener.admin(cfg, journal, job, tmp_path)
        assert original_code not in str(listener.overview(cfg, journal))
        key, entry = service.links.pair(cfg, dict(code="d" * 32, token_sha256=sha("a" * 64), clients=[]))
        assert entry["permissions"] == ["directory"]
        assert listener.overview(cfg, journal)["entries"][0]["installation_id"] == key


def test_old_phone_grants_refused_in_pair_sync_and_admin(server):
    code = server.links.issue(server.config, list(RIGHTS), directory_allowed=True)
    for extra in ({}, {"phone_access": {"mode": "directory"}}):
        body = dict(code=code, token_sha256=sha("a" * 64), clients=[desk("laptop", "300")], **extra)
        assert send(server, "pair", body, "")[0] == 400
    info = pair(server)
    assert send(server, "connection", dict(revision=info["revision"], clients=[desk()]))[0] == 400
    with pytest.raises(ControlError):
        server.links.administer(server.config, "approve", info["installation_id"], info["revision"],
                                list(RIGHTS), [desk()])
    assert send(server, "connection")[1] == info


def test_rebinding_invalidates_outstanding_code(server):
    cfg = server.config
    old = server.links.issue(cfg, list(RIGHTS))
    listener.configure(cfg, "127.0.0.1", "127.0.0.1", unused(), True)
    with pytest.raises(ControlError, match="Anmeldung"):
        server.links.pair(cfg, dict(code=old, token_sha256=sha("a" * 64), clients=[]))


def test_webadmin_authorization_and_refresh(service, tmp_path, monkeypatch):
    from pathlib import Path
    from kienzlefon.webadmin import WebAdminWorker
    import shutil
    php = shutil.which("php")
    if not php:
        pytest.skip("PHP CLI fehlt")
    cfg = service.config
    monkeypatch.setattr("kienzlefon.control_api.STATE_DIR", service.journal.directory)
    cfg.source.write_text(_set_toml_value(cfg.source.read_text(), "webinterface", "passwort", "protected-test"))
    web = tmp_path / "webinterface.json"
    admin = WebAdminWorker(config_path=cfg.source, defaults_path=Path("config/kienzlefon.toml.example"),
                           web_config_path=web, runtime_path=tmp_path / "web-runtime", php_binary=php)

    def state(passwordless):
        web.write_text(json.dumps(dict(listen="127.0.0.1", port=8088, server="standalone", tls=False,
                                       passwordless=passwordless)))
        return admin.export()

    def queue(data, job_id, op, **extra):
        job = dict(action="control_link", id=job_id, operation=op, config_hash=data["config_hash"],
                   network_revision=(data["control_link"] or {}).get("network_revision", ""), **extra)
        admin.inbox.mkdir(parents=True, exist_ok=True)
        (admin.inbox / ("job-" + job_id + ".json")).write_text(json.dumps(job))
        assert admin.run_once()
        return json.loads((admin.status_directory / (job_id + ".json")).read_text())["code"]

    listener.configure(cfg, "127.0.0.1", "127.0.0.1", cfg.control_api.port, False)
    with listener.Listeners(service) as watch:
        watch.check()
        data = state(True)
        assert data["control_link"]["ready"] and not admin.auth_hash_path.read_text()
        assert queue(data, "1" * 32, "issue", permissions=["directory"], code_sha256=sha("e" * 32)) == "einstellungen_aktuell"
        assert queue(dict(data, config_hash="0" * 64), "4" * 32, "refresh") == "einstellungen_aktuell"
        assert "original" not in admin.state_path.read_text()
        assert "original" in (admin.state_path.parent / "telefonie.json").read_text()
        data = state(False)
        assert data["control_link"]["ready"]
        assert queue(data, "2" * 32, "issue", permissions=["directory"], code_sha256=sha("e" * 32)) == "einstellungen_aktuell"
        key, _ = service.links.pair(cfg, dict(code="e" * 32, token_sha256=sha("a" * 64), clients=[]))
        assert queue(data, "3" * 32, "refresh") == "einstellungen_aktuell"
        current = admin.state_path.read_text()
        assert sha("a" * 64) not in current and sha("e" * 32) not in current
        assert json.loads(current)["control_link"]["entries"][0]["installation_id"] == key


def test_admin_only_exposes_independent_group_rights(server, tmp_path):
    cfg = server.config
    info = pair(server, [routing("team")])
    journal = server.journal.directory
    snapshot = listener.overview(cfg, journal)
    account, = snapshot["entries"]
    assert "client_id" not in json.dumps(account)
    assert account["routing_requested"] == account["routing_approved"] == ["team"]
    job = dict(operation="approve", installation_id=info["installation_id"], revision=info["revision"],
               network_revision=snapshot["network_revision"], permissions=list(RIGHTS), directory_allowed=True)
    with pytest.raises(ValueError):
        listener.admin(cfg, journal, dict(job, clients=[desk()]), tmp_path)
    listener.admin(cfg, journal, dict(job, routing_ids=[]), tmp_path)
    assert send(server, "connection")[1]["clients"] == []
    assert send(server, "state?extension=300", extra_headers=headers(server, "300"))[0] == 200


def test_web_grants_merge_under_lock_without_overwriting_other_rights(server, tmp_path):
    cfg = server.config
    info = pair(server, [routing("team"), routing("dienst")])
    journal = server.journal.directory
    def approve(**changes):
        listener.admin(cfg, journal, dict(operation="approve", installation_id=info["installation_id"],
                                          changes=changes, network_revision="old"), tmp_path)
    approve(routing_ids={"team": False})
    approve(permissions={"statistics": False})
    approve(directory_allowed=False)
    entry, = listener.overview(cfg, journal)["entries"]
    assert entry["routing_approved"] == ["dienst"] and not entry["directory_allowed"]
    assert "statistics" not in entry["permissions"] and "routing" in entry["permissions"]
    for fields in ({"routing_ids": {"unknown": True}}, {"permissions": {"*": True}},
                   {"directory_allowed": "true"}, {"permissions": {"routing": 1}}):
        with pytest.raises(ControlError):
            approve(**fields)
    assert listener.overview(cfg, journal)["entries"] == [entry]


def test_web_network_edits_use_current_settings_and_require_tls(service, tmp_path, monkeypatch):
    cfg = service.config
    journal = service.journal.directory
    monkeypatch.setattr("kienzlefon.control_transition.idle", lambda: None)
    monkeypatch.setattr(listener, "wait_ready", lambda *args: None)
    listener.configure(cfg, "127.0.0.1", "127.0.0.1", cfg.control_api.port, False)
    first = listener.overview(cfg, journal)
    port = unused()
    for delta in ({"port": port}, {"source": "127.0.0.2"}):
        listener.admin(cfg, journal, dict(operation="network", network_revision=first["network_revision"],
                                           **delta), tmp_path)
    saved = listener.overview(cfg, journal)["options"]
    assert saved == {**first["options"], "source": "127.0.0.2", "port": port}
    monkeypatch.setattr(listener, "interfaces", lambda: {"10.2.3.4": "eth0"})
    with pytest.raises(ValueError, match="TLS"):
        listener.admin(cfg, journal, dict(operation="network", bind="10.2.3.4", source="10.2.3.5"), tmp_path)
    assert listener.overview(cfg, journal)["options"] == saved
