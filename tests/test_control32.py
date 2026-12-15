"""Authenticated directory mode against the real HTTP handler, with synthetic AMI channels."""
import json
from uuid import uuid4

import pytest

from kienzlefon import directory, directory_admin
from kienzlefon.control_link import RIGHTS, sha
from tests.test_control31 import cfg, service, server, send, desk, pair

MODE = {"mode": "directory"}
PREVIEW = {"X-Kienzlefon-Phone-Mode": "directory"}


def connect(server, scopes=RIGHTS):
    code = server.links.issue(server.config, list(scopes), directory_allowed=True)
    status, entry = send(server, "pair", dict(code=code, token_sha256=sha("a"*64), phone_access=MODE), "")
    assert status == 200 and entry["phone_access"]["mode"] == "directory" and not entry["clients"]
    return entry


def headers(server, number="300", session=None, preview=False):
    base = PREVIEW if preview else {}
    status, book = send(server, "directory", extra_headers=base)
    assert status == 200 and book["available"]
    row, = [item for item in book["extensions"] if item["extension"] == number]
    assert set(row) == {"extension", "label", "state", "instance_id"}
    assert "Local/" not in str(book)
    return {**base, "X-Kienzlefon-Session": session or str(uuid4()), "X-Kienzlefon-Instance": row["instance_id"],
            "X-Kienzlefon-Revision": book["revision"]}


def phone(server, auth, path="state", ext="300", **body):
    if body:
        body.update(extension=ext, pbx_id="praxis")
        body.setdefault("request_id", str(uuid4()))
    else:
        path += ("&" if "?" in path else "?") + "extension=" + ext
    status, result = send(server, path, body or None, extra_headers=auth)
    assert not any(key in json.dumps(result) for key in ("client_id", "source_extension", "Local/", "PJSIP/", "_owner"))
    return status, result


def edit(server, remove=False, create=False, label="Hausbesuch"):
    config = server.config
    if remove:
        book = directory.change(config.directory, "delete_phone", dict(extension="300"))
    else:
        row = dict(create=create, reset_password=False, extension="300", label=label, kind="external",
                   mobile="01716543210", caller_id="main")
        book = directory.change(config.directory, "save_phone", dict(phone=row))
    config.source.write_text(directory.render(config.source.read_text(), book, directory_admin.updated_policy(config, book)))
    server._current_config()


def test_add_phone_only_in_fon_remove_recreate_and_reconnect(server):
    edit(server, remove=True)
    connect(server)
    first = headers(server, "201")
    session = first["X-Kienzlefon-Session"]
    assert phone(server, first, ext="201")[0] == 200
    edit(server, create=True)
    second = headers(server, session=session)
    assert second["X-Kienzlefon-Revision"] != first["X-Kienzlefon-Revision"]
    assert phone(server, first, "calls", "201", target_type="internal", target="300")[0] == 409
    own = phone(server, second)[1]
    assert [r["extension"] for r in own["extensions"] if r["own_phone"]] == ["300"]
    assert phone(server, headers(server, "201", session), ext="201")[0] == 200
    actions = []
    server.plant._action = lambda a, **kw: actions.append((a, kw))
    body = dict(request_id=str(uuid4()), target_type="external", target="02331999999")
    status, accepted = phone(server, second, "calls", **body)
    assert status == 202
    identifier = accepted["request"]["call_id"]
    assert actions[0][1]["Channel"] == "Local/300@kzf-phone/n"
    assert "__KF3_CLI=4923311234" in actions[0][1]["Variable"]
    server.plant.connected = False
    assert phone(server, second)[1]["available"] is False
    server.plant.connected = True
    assert phone(server, second, "calls", **body) == (202, accepted)
    assert len(actions) == 1
    request = "requests/" + body["request_id"]
    assert phone(server, second, request)[1]["request"] == accepted["request"]
    other = headers(server)
    assert phone(server, other)[1]["calls"] == []
    assert phone(server, other, request)[0] == 404
    assert phone(server, other, "calls", **body)[0] == 409
    events = "events?after=0&pbx_epoch=" + server.epoch
    assert phone(server, second, events)[1]["events"] and not phone(server, other, events)[1]["events"]
    server.calls.emit(server.calls.calls[identifier], "ended")
    edit(server, remove=True)
    assert phone(server, second)[0] == 403
    edit(server, create=True)
    current = headers(server, session=session)
    assert current["X-Kienzlefon-Instance"] != second["X-Kienzlefon-Instance"]
    assert phone(server, second)[0] == 409
    assert phone(server, current, "calls/" + identifier)[0] == 404
    assert phone(server, current, request)[0] == 404
    assert phone(server, current, events)[1]["events"] == []
    assert phone(server, current, "calls", **body)[0] == 409 and len(actions) == 1
    edit(server, label="Unterwegs")
    assert phone(server, current)[0] == 409
    assert phone(server, headers(server))[0] == 200


def test_stored_phone_grants_are_inert_until_explicit_switch(server):
    installed = pair(server, [])
    with server.links.transaction(server.config) as store:
        link = store["entries"][installed["installation_id"]]
        old_grants = {"laptop": {"extension": "300", "permissions": ["read", "dial", "routing"]},
                      "desk": {"extension": "201", "permissions": ["read", "transfer"]}}
        link.update(directory_mode=False, directory_allowed=False, requested=old_grants, approved=old_grants)
    old = send(server, "connection")[1]
    assert old["clients"] == [desk("laptop", "", ("routing",))]
    assert server.links.overview(server.config)[0]["requested"] == old["clients"]
    assert send(server, "state?client_id=laptop")[0] == 403
    assert send(server, "directory", extra_headers=PREVIEW)[0] == 403
    server.links.administer(server.config, "approve", old["installation_id"], old["revision"],
                            list(RIGHTS), old["clients"], directory_allowed=True)
    persisted = json.loads(server.links.path.read_text())["entries"][old["installation_id"]]
    for field in ("requested", "approved"):
        assert persisted[field] == {"laptop": {"extension": "", "permissions": ["routing"]}}
    rev = send(server, "connection")[1]["revision"]
    switch = dict(revision=rev, phone_access=MODE)
    assert send(server, "connection", switch)[0] == 409
    probe = headers(server, preview=True)
    state = phone(server, probe)[1]
    assert state["probe_only"] and not state["calls"] and not any(r["dial"] for r in state["extensions"])
    assert phone(server, probe, "calls", target_type="internal", target="201")[0] == 403
    assert send(server, "state?client_id=laptop")[0] == 403
    server.plant.channels = lambda: {"busy": {}}
    assert send(server, "connection", switch)[0] == 409
    server.plant.channels = lambda: {}
    status, new = send(server, "connection", switch)
    assert status == 200 and new["clients"] == [desk("laptop", "", ("routing",))]
    assert send(server, "routing/workplaces")[1]["client_ids"] == ["laptop"]
    assert send(server, "state?client_id=laptop")[0] == 400
    assert phone(server, headers(server))[0] == 200
    assert send(server, "connection", dict(revision=new["revision"], clients=[desk()]))[0] == 400
    server.links.administer(server.config, "approve", old["installation_id"], new["revision"],
                            list(RIGHTS), new["clients"], directory_allowed=False)
    assert phone(server, headers(server))[0] == 403
    assert send(server, "routing/workplaces")[1]["client_ids"] == ["laptop"]


def test_code_and_restricted_service_grants(server):
    code = server.links.issue(server.config, list(RIGHTS))
    assert send(server, "pair", dict(code=code, token_sha256=sha("a"*64), phone_access=MODE), "")[0] == 403
    entry = connect(server, ("directory", "read"))
    first = headers(server)
    assert phone(server, first)[0] == 200
    assert phone(server, first, "calls", target="201", target_type="internal")[0] == 403
    assert send(server, "routing/workplaces")[0] == 403
    assert send(server, "state?extension=300")[0] == 400
    assert send(server, "state?extension=300&extension=201", extra_headers=first)[0] == 400
    assert send(server, "calls", dict(extension="300", source_extension="201"), extra_headers=first)[0] == 400
    server.links.administer(server.config, "block", entry["installation_id"], entry["revision"])
    assert phone(server, first)[0] == 401


def test_dial_internal_300_and_direct_number(server):
    connect(server)
    auth = headers(server, "201")
    actions = []
    server.plant._action = lambda a, **kw: actions.append((a, kw))
    for kind, number in (("internal", "300"), ("external", "01716543210")):
        status, reply = phone(server, auth, "calls", "201", target_type=kind, target=number)
        assert status == 202
        assert "__KF3_TARGET=" + number in actions[-1][1]["Variable"]
        assert actions[-1][1]["Channel"] == "PJSIP/201"
        assert phone(server, auth, ext="201")[0] == 200
        server.calls.emit(server.calls.calls[reply["request"]["call_id"]], "ended")


@pytest.mark.parametrize("ext,target", [("201", "300"), ("300", "201")])
@pytest.mark.parametrize("action", ["blind", "cancel", "complete"])
def test_transfer_both_directions_and_ownership(server, ext, target, action):
    connect(server)
    auth, other = headers(server, ext), headers(server, ext)
    api = server.calls
    channels = {"peer": "PJSIP/trunk-00ab", "201": "PJSIP/201-00f1", "300": "Local/300@kzf-phone-00fa;1"}
    def event(kind, key, bridge=""):
        api.event(dict(event=kind, channel=channels[key], uniqueid=key, linkedid="peer", bridgeuniqueid=bridge,
                       calleridnum="02331999999"))
    for key in ("peer", ext):
        event("Newchannel", key)
        event("BridgeEnter", key, "first")
    server.plant.variable = lambda *_: "1"
    server.plant.bridge_members = lambda name: {"peer", ext} if name == "first" else {ext, target}
    call = phone(server, auth, ext=ext)[1]["calls"][0]
    assert set(call["allowed_actions"]) == {"blind", "attended"}
    status, reply = phone(server, auth, "transfers", ext, target=target, target_type="internal",
                          mode="blind" if action=="blind" else "attended", call_id=call["call_id"])
    assert status == 202
    url = "transfers/" + reply["request"]["transfer_id"]
    assert phone(server, auth, url, ext)[1]["call"]["transfer"]["extension"] == ext
    if action != "blind":
        event("BridgeLeave", ext, "first")
        event("Newchannel", target)
        for key in (target, ext):
            event("BridgeEnter", key, "second")
        assert set(phone(server, auth, url, ext)[1]["call"]["allowed_actions"]) == {"cancel", "complete"}
        assert not phone(server, other, url, ext)[1]["call"]["allowed_actions"]
        assert phone(server, other, url + "/" + action, ext, request_id=str(uuid4()))[0] == 409
        assert phone(server, auth, url + "/" + action, ext, request_id=str(uuid4()))[0] == 202
