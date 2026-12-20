from dataclasses import replace
import json
import time
from types import SimpleNamespace
from uuid import uuid4

import pytest

from kienzlefon import directory
from kienzlefon.asterisk import install_asterisk_config, render_extensions, render_pjsip
from kienzlefon.call_control import Calls
from kienzlefon.config import load_config
from kienzlefon.directory_admin import export, update_env, updated_policy
from kienzlefon.telephony_ami import state_interface
from kienzlefon.telephony_control import ControlError, Journal


@pytest.fixture
def configured(app_config):
    env = {"KFX_PHONE_ENDPOINT_201_PASSWORD": "original", "KFX_PHONE_IN_SIP_DOMAIN": "sip.example.org",
           "KFX_PHONE_IN_SIP_USER": "incoming", "KFX_PHONE_IN_SIP_PASSWORD": "provider-secret"}
    book = directory.initial(app_config, env)
    book.phones["300"] = directory.Phone("300", "Hausbesuch", "external", mobile="01716543210",
                                         caller_id="main")
    for n, route in enumerate(directory.ROUTES):
        key = f"did-{n:012x}"
        book.lines[key] = directory.Line(key, f"49233199{n}", "test", "sip.example.org", "pw",
                                         route=route, extension="300" if route == "extension" else "")
    policy = updated_policy(app_config, book)
    app_config.source.write_text(directory.render(app_config.source.read_text(), book, policy))
    return load_config(app_config.source)


def test_managed_phone_and_lines(configured, tmp_path):
    cfg = configured
    sip = render_pjsip(cfg)
    plan = render_extensions(cfg)
    assert "Local/300@kzf-phone/n" in plan and "PJSIP/300" not in plan
    assert "[300-auth]" not in sip and "[201-auth]" in sip and "password=original" in sip
    assert state_interface(cfg, "300") == "Custom:kzf-300"
    assert "kzf-priority" in plan and "kzf-transfer" in plan
    assert "${KF3_SOURCE},20," in plan and "Gosub(kfx_external_capacity,primary-phone,1)" in plan
    assert "Dial(PJSIP/491716543210@kfx-phone-in-endpoint,30" in plan
    assert "kzf-in-did-000000000004" in plan
    assert "PJSIP/300" not in sip
    assert "300" in cfg.local_extensions
    target = tmp_path / "admin.json"
    export(cfg, target, True)
    assert "provider-secret" not in target.read_text()
    assert "01716543210" in target.read_text()
    assert "original" in target.read_text()
    export(cfg, target, False)
    assert "original" not in target.read_text()
    with pytest.raises(ValueError):
        directory.change(cfg.directory, "delete_phone", {"extension": "300"}).validate(cfg)
    updated = directory.change(cfg.directory, "delete_line", {"line_id": "did-000000000004"})
    updated = directory.change(updated, "delete_phone", {"extension": "300"})
    text = directory.render(cfg.source.read_text(), updated, updated_policy(cfg, updated))
    cfg.source.write_text(text)
    restored = load_config(cfg.source)
    assert "300" not in restored.local_extensions and "300" not in restored.routing_policy.members
    assert restored.directory.phones["201"].password == "original"


def test_reapply_to_kfx(configured, tmp_path):
    etc = tmp_path / "etc"
    etc.mkdir()
    for name in ("pjsip.conf", "features.conf", "queues.conf", "extensions.conf"):
        (etc / name).write_text("[general]\n")
    (etc / "pjsip-kfx-telefonie.conf").write_text("[201-auth]\ntype=auth\n[201]\ntype=endpoint\n[provider]\ntype=aor\n")
    (etc / "queues-kfx.conf").write_text("[praxis]\nstrategy=ringall\nmember => PJSIP/201,0\n")
    path = etc / "extensions-kfx-telefonie.conf"
    path.write_text("""[kfx-phone-in]
 same => n(accepted),Goto(kfx-phone-queue,s,1)
[kfx-phone-queue]
exten => s,1,NoOp(KienzleFax Telefoniewarteschlange)
 same => n,Set(QUEUE_RAISE_PENALTY=0)
 same => n,Queue(praxis,r)
[kfx-phone-local]
exten => 201,1,NoOp(Interner Anruf zu Empfang 201)
 same => n,Hangup()
exten => _X.,1,NoOp(KienzleFax Telefonie ausgehend)
 same => n(dial),Set(CALLERID(num)=4923311234)
 same => n,Dial(PJSIP/${EXTEN}@kfx-phone-in-endpoint,120)
""")
    for _ in range(2):
        install_asterisk_config(configured, etc)
        assert path.read_text().count("\nexten => 300,1,") == 1
        assert path.read_text().count("\nexten => 201,1,") == 1
        assert "Goto(kzf-main,s,1)" in path.read_text()
        assert "Goto(kzf-in-did-" in path.read_text()
        assert "[201-auth]" not in (etc / "pjsip-kfx-telefonie.conf").read_text()


def test_kfx_env_quotes(tmp_path):
    path = tmp_path / "kfx.env"
    changes = {"KFX_PHONE_IN_SIP_PASSWORD": 'abc"\\$`;$(echo x)'}
    text = update_env('KFX_PHONE_IN_SIP_PASSWORD="old"\nKFX_FAX_DID=1234\n', changes)
    path.write_text(text)
    assert directory.load_env(path) == dict(changes, KFX_FAX_DID="1234")


@pytest.fixture
def calls(configured, tmp_path):
    return setup_calls(configured, tmp_path)


def setup_calls(configured, tmp_path):
    cfg = replace(configured, control_api=replace(configured.control_api, enabled=True, pbx_id="praxis"))
    actions = []
    plant = SimpleNamespace(connected=True, sessions=1, _action=lambda action, **kw: actions.append((action, kw)),
                            bridge_members=lambda _: set(), variable=lambda *a: "1")
    service = SimpleNamespace(config=cfg, epoch=str(uuid4()), journal=Journal(tmp_path / "journal"), plant=plant)
    from kienzlefon.control_link import IDENTITY, Links, RIGHTS, sha, view
    service.links = Links(service.journal.directory)
    code = service.links.issue(cfg, list(RIGHTS), directory_allowed=True)
    key, entry = service.links.pair(cfg, dict(code=code, token_sha256=sha("a"*64), phone_access={"mode": "directory"}))
    service.identity = IDENTITY + key
    service.rev = view(cfg, key, entry)["revision"]
    api = Calls(service)
    api.epoch = service.epoch
    api.session = 1
    api.synced = time.monotonic()
    return api, actions


def command(api, method, path, body, actor="session"):
    from urllib.parse import parse_qs, urlsplit
    request = urlsplit(path)
    return api.handle(method, request.path, parse_qs(request.query), body, api.service.identity,
                      "300", actor, api.service.rev)


def test_idempotent_call_and_privacy(calls):
    api, actions = calls
    body = {"pbx_id": "praxis", "extension": "300", "request_id": str(uuid4()),
            "target_type": "external", "target": "02331999999"}
    def post():
        return command(api, "POST", "calls", body)[1]["request"]
    first = post()
    assert post() == first and len(actions) == 1
    assert actions[0][1]["Channel"] == "Local/300@kzf-phone/n"
    assert "01716543210" not in str(actions)
    body["target"] = "02331999998"
    with pytest.raises(ControlError, match="belegt"):
        post()
    uid = "kf3-" + first["call_id"]
    def event(event, channel, key, **values):
        api.event(dict(event=event, channel=channel, uniqueid=key, linkedid=uid, **values))
    phone = "Local/300@kzf-phone-0000001;1"
    other = "Local/02331999999@kzf-out-0000002;1"
    event("Newchannel", phone, uid, calleridnum="01716543210")
    event("Newstate", phone, uid, channelstatedesc="Ringing")
    assert api.state("300") == "ringing"
    event("Newstate", phone, uid, channelstatedesc="Up")
    event("UserEvent", phone, uid, userevent="KF3Stage", callref=first["call_id"], phase="answered")
    event("Newchannel", other, "leg2")
    event("BridgeEnter", other, "leg2", bridgeuniqueid="bridge")
    call = api.calls[first["call_id"]]
    assert call["phase"] == "calling_target"
    event("BridgeEnter", phone, uid, bridgeuniqueid="bridge")
    assert call["phase"] == "connected"
    assert api.actions(call, "300", "session") == ["blind", "attended"]
    api.service.plant.bridge_members = lambda _: {uid, "leg2"}
    response = command(api, "POST", "transfers", dict(body, target="201", target_type="internal",
                          mode="blind", request_id=str(uuid4()), call_id=call["call_id"]))
    assert response[0] == 202 and actions[-1][0] == "BlindTransfer"
    uri = "events?extension=300&pbx_epoch=" + api.epoch
    public = command(api, "GET", uri, {})[1]
    assert "01716543210" not in json.dumps(public) and "Local/" not in json.dumps(public)
    assert public["events"][-1]["phase"] == "transferred"
    assert command(api, "GET", uri, {}, "other")[1]["events"] == []


def test_parallel_queue_offers(calls):
    api, _ = calls
    for uid, channel in [("root", "PJSIP/kfx-phone-in-endpoint-0001"), ("a", "PJSIP/201-0002"),
                         ("b", "Local/300@kzf-phone-0003;1")]:
        api.event(dict(event="Newchannel", channel=channel, uniqueid=uid, linkedid="root", calleridnum="0233198877"))
        if uid == "root":
            api.event(dict(event="QueueCallerJoin", queue="praxis", channel=channel, uniqueid=uid, linkedid="root"))
    for uid in ("root", "a"):
        api.event(dict(event="BridgeEnter", uniqueid=uid, channel=api.channels[uid], linkedid="root", bridgeuniqueid="b1"))
    call = next(iter(api.calls.values()))
    assert call["legs"]["b"]["reason"] == "answered_elsewhere"
    assert call["peer_number"] == "0233198877" and api.state("300") == "idle"
    assert not api.actions(call, "300", "session") and api.actions(call, "201", "second")



@pytest.mark.parametrize(("cause", "reason"), [("17", "busy"), ("21", "rejected"), ("19", "no_answer"),
                                               ("34", "no_capacity")])
def test_callback_failure_stops_before_second_leg(calls, cause, reason):
    api, actions = calls
    body = {"pbx_id": "praxis", "extension": "300", "request_id": str(uuid4()),
            "target_type": "external", "target": "02331999999"}
    request = command(api, "POST", "calls", body)[1]["request"]
    uid = "kf3-" + request["call_id"]
    row = dict(channel="Local/300@kzf-phone-00000001;1", uniqueid=uid, linkedid=uid)
    api.event(dict(row, event="Newchannel"))
    api.event(dict(row, event="Hangup", cause=cause))
    assert api.state("300") == "idle"
    call = api.calls[request["call_id"]]
    assert call["phase"] == "failed" and call["reason"] == reason
    assert len(actions) == 1
    restored = Calls(api.service)
    assert command(restored, "POST", "calls", body)[1]["request"] == request
    assert len(actions) == 1
    url = "calls/" + call["call_id"] + "?extension=300"
    assert command(restored, "GET", url, {})[1]["call"]["reason"] == reason


@pytest.mark.parametrize("decision", ["complete", "cancel"])
def test_consult_mobile_owner_and_reconnect(calls, decision):
    api, actions = calls
    channels = {"peer": "PJSIP/kfx-phone-in-endpoint-0001", "staff": "Local/300@kzf-phone-0003;1",
                "target": "PJSIP/201-0002"}
    def event(kind, key, bridge=""):
        api.event(dict(event=kind, channel=channels[key], uniqueid=key, linkedid="peer", bridgeuniqueid=bridge,
                       calleridnum="0233198877"))
    for key in ["peer", "staff"]:
        event("Newchannel", key)
        event("BridgeEnter", key, "first")
    api.service.plant.bridge_members = lambda _: {"peer", "staff"}
    api.service.plant.variable = lambda c, v: "1" if v == "KF_TRANSFER_READY" else "*3"
    call = next(iter(api.calls.values()))
    body = dict(pbx_id="praxis", extension="300", request_id=str(uuid4()), target_type="internal",
                 target="201", call_id=call["call_id"], mode="attended")
    request = command(api, "POST", "transfers", body)[1]["request"]
    assert actions[-1][0] == "Atxfer" and api.actions(call, "300", "session") == ["cancel"]
    event("BridgeLeave", "staff", "first")
    event("Newchannel", "target")
    for key in ["staff", "target"]:
        event("BridgeEnter", key, "consultation")
    assert api.actions(call, "300", "session") == ["complete", "cancel"]
    api.service.plant.bridge_members = lambda _: {"staff", "target"}
    url = "transfers/" + request["transfer_id"]
    finish = {"extension": "300", "request_id": str(uuid4()), "pbx_id": "praxis"}
    with pytest.raises(ControlError, match="Gespräch"):
        command(api, "POST", url + "/" + decision, finish, "other")
    command(api, "POST", url + "/" + decision, finish)
    if decision == "complete":
        assert [row[1]["Digit"] for row in actions[-2:]] == ["*", "3"]
        event("BridgeLeave", "staff", "consultation")
        event("BridgeEnter", "peer", "consultation")
    else:
        assert actions[-1][0] == "CancelAtxfer"
        event("BridgeEnter", "staff", "first")
    status = command(api, "GET", url + "?extension=300", {})[1]
    assert status["call"]["phase"] == ("returned" if decision == "cancel" else "target_connected")
    assert "01716543210" not in json.dumps(status)
    with pytest.raises(ControlError, match="Gesprächsstand"):
        command(api, "GET", "events?extension=300&pbx_epoch=old", {})


def test_group_and_sender_constraints(configured):
    from kienzlefon.telephony_control import _change_policy
    from kienzlefon.telephony_policy import policy_for
    cfg = configured
    book = cfg.directory
    prior = policy_for(cfg)
    assert prior.members["300"]["normal"].eligible
    assert prior.members["300"]["specialist"].eligible
    old = {"policy": prior.export(), "members": {"normal": ["300"], "specialist": ["201", "300"]}}
    without = directory.change(book, "delete_phone", {"extension": "300"})
    policy = updated_policy(cfg, without)
    with pytest.raises(ValueError, match="wirksames"):
        _change_policy(old, policy)
    old["members"]["normal"].append("201")
    assert _change_policy(old, policy) == {"normal": ["201"], "specialist": ["201"]}
    invalid = replace(book, lines=dict(book.lines))
    invalid.lines["did-000000000000"] = replace(invalid.lines["did-000000000000"], did="02331991")
    with pytest.raises(ValueError, match="vergeben"):
        invalid.validate(cfg)
    invalid = replace(book, lines=dict(book.lines, main=replace(book.lines["main"], outbound=False)))
    with pytest.raises(ValueError, match="Absender|Standardnummer"):
        invalid.validate(cfg)
    assert "exten => 8803,1,Goto(kzf-priority,s,1)" in render_extensions(cfg)


def test_installer_collects_multiple_lines_and_preserves_passwords(app_config, tmp_path, monkeypatch):
    from kienzlefon.installer_directory import configure
    env = tmp_path / "basis.env"
    env.write_text("KFX_PHONE_ENDPOINT_201_PASSWORD=preserved\nKFX_PHONE_IN_SIP_DOMAIN=sip.example.org\n"
                   "KFX_PHONE_IN_SIP_PASSWORD=first\nKFX_PHONE_IN_SIP_USER=first\n")
    answers = iter(["j", "492331991", "2", "", "", "", "", "j",
                    "j", "492331992", "4", "", "", "", "", "n", "n", "n"])
    monkeypatch.setattr("builtins.input", lambda label: next(answers))
    monkeypatch.setattr("getpass.getpass", lambda label: "second")
    for _ in range(2):
        configure(app_config.source, env)
        cfg = load_config(app_config.source)
        assert cfg.directory.phones["201"].password == "preserved"
        assert {item.route for item in cfg.directory.lines.values()} == {"entry", "queue", "red"}
        assert next(item for item in cfg.directory.lines.values() if item.route == "queue").outbound


def test_private_callback_and_repeated_primary_edits(configured, tmp_path):
    from kienzlefon.directory_admin import env_transaction, kfx_changes
    from kienzlefon.call_control import safe_peer
    assert safe_peer(configured, "+491716543210") == ""
    book = configured.directory
    line = replace(book.lines["main"], route="priority")
    updated = replace(book, lines=dict(book.lines, main=line))
    assert not kfx_changes(configured, updated, {})
    updated.lines["main"] = replace(line, did="492331778899")
    fields = kfx_changes(configured, updated, {"KFX_PHONE_SEPARATE_OUTBOUND": "y"})
    assert "KFX_PHONE_OUT_SIP_NUMBER" not in fields
    env = tmp_path / "basis.env"
    env.write_text("KFX_KIM_ENABLED=y\n")
    with pytest.raises(RuntimeError):
        with env_transaction(env, fields):
            assert directory.load_env(env)["KFX_PHONE_IN_SIP_NUMBER"] == "492331778899"
            raise RuntimeError
    assert env.read_text() == "KFX_KIM_ENABLED=y\n"



def test_setup_cannot_create_a_legacy_call_identity(configured, monkeypatch, tmp_path):
    import sys
    from kienzlefon.control_setup import main
    token = tmp_path / "middleware.test"
    monkeypatch.setattr(sys, "argv", ["setup", "--config", str(configured.source), "register", "--calls",
                                    "--client", "laptop", "--id", "practice", "--token-file", str(token)])
    with pytest.raises(SystemExit) as failure:
        main()
    assert failure.value.code == 2 and not token.exists()


def test_directory_admin_updates_only_submitted_fields(configured):
    book = configured.directory
    def save(**fields):
        return directory.change(book, "save_phone", {"phone": {"extension": "300", "create": False, **fields}})
    book = save(label="Unterwegs")
    book = save(mobile="01716543211")
    book = save(mobile="01716543212")
    book.validate(configured)
    phone = book.phones["300"]
    assert (phone.label, phone.mobile, phone.caller_id) == ("Unterwegs", "01716543212", "main")
    for field in ("generation", "password"):
        with pytest.raises(ValueError):
            save(**{field: "manipuliert"})
    with pytest.raises(ValueError):
        save(create=True)
    for fields in ({"route": "red"}, {"user": "neu"}, {"expiration": 600}):
        book = directory.change(book, "save_line", {"line": {"id": "main", **fields}})
    book.validate(configured)
    line = book.lines["main"]
    assert (line.route, line.user, line.expiration, line.password) == ("red", "neu", 600, "provider-secret")
    cleared = directory.change(book, "save_line", {"line": {"id": "main", "clear_password": True}})
    assert cleared.lines["main"].password == ""
    with pytest.raises(ValueError):
        directory.change(book, "save_line", {"line": {"id": "main", "did": "492331990"}}).validate(configured)
    book = directory.change(book, "delete_phone", {"extension": "300"})
    with pytest.raises(ValueError):
        save(label="Kein Wiederanlegen")


def test_external_defaults_and_legacy_line_selection(configured):
    import tomllib
    raw = tomllib.loads(configured.source.read_text())["telefonie"]
    extra = "did-000000000000"
    for line in raw["lines"]:
        line.pop("own_channels", None)
        if line["id"] == extra:
            line["outbound"] = True
    for phone in raw["phones"]:
        phone.pop("mobile_caller_id", None)
        if phone["extension"] == "300":
            phone["caller_id"] = extra
    book = directory.Directory.parse(raw, {})
    book.validate(configured)
    assert book.phones["300"].mobile_caller_id == book.phones["300"].caller_id == extra
    assert not any(line.own_channels for line in book.lines.values())
    book = directory.change(book, "save_phone", dict(phone=dict(
        extension="301", create=True, label="Mobil", kind="external", mobile="01716543211")))
    book.validate(configured)
    assert book.phones["301"].mobile_caller_id == book.phones["301"].caller_id == "main"
    cfg = replace(configured, directory=book)
    assert "kzf-line-capacity" not in render_extensions(cfg)
    assert directory.outbound(cfg, "301", to_mobile=True) == directory.outbound(cfg, "301")
    book = directory.change(book, "save_phone", dict(phone=dict(extension="300", create=False, caller_id="main")))
    assert book.phones["300"].mobile_caller_id == extra
    book = directory.change(book, "save_phone", dict(phone=dict(
        extension="300", create=False, kind="sip", mobile="")))
    book.validate(configured)
    assert book.phones["300"].mobile_caller_id == ""


@pytest.mark.parametrize("limit", [-1, 1.5, True, "2", None, 2**31])
def test_invalid_line_capacity(configured, limit):
    with pytest.raises(ValueError, match="Sprachkanäle"):
        directory.change(configured.directory, "save_line", dict(
            line=dict(id="did-000000000000", own_channels=limit))).validate(configured)


def test_mobile_route_requires_authorized_line(configured):
    extra = "did-000000000000"
    book = configured.directory
    with pytest.raises(ValueError, match="Zusatzleitungen"):
        directory.change(book, "save_line", dict(line=dict(id="main", own_channels=1))).validate(configured)
    for sender in (extra, "unknown", None, [], False):
        with pytest.raises(ValueError, match="Absenderrufnummer"):
            directory.change(book, "save_phone", dict(phone=dict(
                extension="300", create=False, mobile_caller_id=sender))).validate(configured)
    book = directory.change(book, "save_line", dict(line=dict(id=extra, own_channels=2, outbound=True)))
    with pytest.raises(ValueError):
        directory.change(book, "save_phone", dict(phone=dict(
            extension="201", create=False, mobile_caller_id=extra))).validate(configured)
    book = directory.change(book, "save_phone", dict(phone=dict(
        extension="300", create=False, mobile_caller_id=extra)))
    book.validate(configured)
    with pytest.raises(ValueError, match="Absenderrufnummer"):
        directory.change(book, "delete_line", dict(line_id=extra)).validate(configured)
    with pytest.raises(ValueError, match="Absenderrufnummer"):
        directory.change(book, "save_line", dict(line=dict(id=extra, outbound=False))).validate(configured)


@pytest.mark.parametrize("reverse", [False, True])
def test_separate_mobile_and_destination_channels(configured, tmp_path, reverse):
    cfg = configured
    extra = "did-000000000000"
    book = directory.change(cfg.directory, "save_line", dict(line=dict(id=extra, outbound=True, own_channels=2)))
    first, second = ("main", extra) if reverse else (extra, "main")
    book = directory.change(book, "save_phone", dict(phone=dict(
        create=False, extension="300", mobile_caller_id=first, caller_id=second)))
    book = directory.change(book, "save_phone", dict(phone=dict(create=False, extension="300", label="Mobil")))
    book.validate(cfg)
    cfg.source.write_text(directory.render(cfg.source.read_text(), book, updated_policy(cfg, book)))
    cfg = load_config(cfg.source)
    assert cfg.directory == book
    target = tmp_path / "admin.json"
    export(cfg, target, False)
    admin = json.loads(target.read_text())
    assert next(row for row in admin["phones"] if row["extension"] == "300")["mobile_caller_id"] == first
    assert next(row for row in admin["lines"] if row["id"] == extra)["own_channels"] == 2
    api, actions = setup_calls(cfg, tmp_path)
    status, result = command(api, "POST", "calls", dict(
        pbx_id="praxis", extension="300", request_id=str(uuid4()), target_type="external", target="02331999999"))
    assert status == 202
    assert len(actions) == 1
    action, fields = actions[0]
    assert action == "Originate" and fields["Channel"] == "Local/300@kzf-phone/n"
    mobile, peer = book.lines[first], book.lines[second]
    assert fields["CallerID"] == mobile.did
    assert f"__KF3_TRUNK={peer.endpoint}" in fields["Variable"]
    assert f"__KF3_CLI={peer.did}" in fields["Variable"]
    assert "01716543210" not in str(actions)
    assert all(value not in str(result) for value in (mobile.did, peer.did, extra, "01716543210"))

    plan = render_extensions(cfg)
    def context(name):
        return plan.split(f"[{name}]\n", 1)[1].split("\n[", 1)[0]
    handset = context("kzf-phone").split("exten => 300,1,", 1)[1].split("\nexten =>", 1)[0]
    assert f"Gosub(kzf-line-capacity,{mobile.endpoint},1)" in handset
    assert f"Set(CALLERID(all)={mobile.did} <{mobile.did}>)" in handset
    assert f"Dial(PJSIP/491716543210@{mobile.endpoint},30" in handset
    assert handset.count("Dial(") == 1 and peer.endpoint not in handset
    assert handset.index('?full)') < handset.index('Dial(') < handset.index('n(full),Hangup(34)')
    assert "Gosub(kzf-line-capacity,${KF3_TRUNK},1)" in context("kzf-out")
    assert "Gosub(kzf-line-capacity,${KZF_OUT_ENDPOINT},1)" in context("kienzlefon-outbound")
    assert f"Gosub(kzf-line-capacity,{book.lines[extra].endpoint},1)" in context("kzf-in-" + extra)
    routes = context("kzf-line-capacity")
    assert f"exten => {book.lines[extra].endpoint},1,Gosub(kzf-reserve-line,s,1({extra},2))\n same => n,Return()" in routes
    assert "exten => kfx-phone-in-endpoint,1,Gosub(kfx_external_capacity,primary-phone,1)" in routes
    guard = context("kzf-reserve-line")
    assert "primary-phone" not in guard
    assert guard.index("LOCK(") < guard.index("GROUP_COUNT(") < guard.index(">=${ARG2}]?unlock)")
    assert guard.index(">=${ARG2}]?unlock)") < guard.index("Set(GROUP(") < guard.index("UNLOCK(")


def test_distinct_capacity_per_connection_and_loaded_plan(configured, monkeypatch):
    from kienzlefon import transfer_setup

    book = configured.directory
    for key, limit in (("did-000000000000", 1), ("did-000000000001", 2)):
        book = directory.change(book, "save_line", dict(line=dict(id=key, own_channels=limit, outbound=True)))
    book.validate(configured)
    cfg = replace(configured, directory=book, asterisk=replace(
        configured.asterisk, main_outbound_endpoint="kfx-phone-out-endpoint", outbound_counts_capacity=False))
    plan = render_extensions(cfg)
    assert "kienzlefon-did-000000000000-endpoint,1,Gosub(kzf-reserve-line,s,1(did-000000000000,1))" in plan
    assert "kienzlefon-did-000000000001-endpoint,1,Gosub(kzf-reserve-line,s,1(did-000000000001,2))" in plan
    assert "kienzlefon-did-000000000002-endpoint,1,Gosub(kfx_external_capacity,primary-phone,1)" in plan
    assert "kfx-phone-in-endpoint,1,Gosub(kfx_external_capacity,primary-phone,1)" in plan
    assert "kfx-phone-out-endpoint,1,Set(KFX_CAPACITY_OK=1)" in plan

    def cli(command):
        context = command.rsplit(" ", 1)[1]
        if context == "kfx-phone-queue":
            return "kienzlefon-transfer-caller b(kienzlefon-transfer-prepare^s^1)"
        return plan.split(f"[{context}]\n", 1)[1].split("\n[", 1)[0]

    monkeypatch.setattr(transfer_setup, "_cli", cli)
    transfer_setup.verify(cfg)
    plan = plan.replace("GROUP_COUNT(active@kzf_line_", "removed(active@kzf_line_")
    with pytest.raises(ValueError, match="kzf-reserve-line"):
        transfer_setup.verify(cfg)
