"""Control-v2 group membership via the authenticated installation, without a phone."""
import json
import time
from dataclasses import replace
from uuid import uuid4

import pytest

from kienzlefon.control_api import ControlService
from kienzlefon.control_link import IDENTITY, sha
from kienzlefon.telephony_control import stamp
from kienzlefon.telephony_policy import Membership
from tests.test_control31 import cfg, server, service  # noqa: F401 - shared HTTP fixtures
from tests.test_control31 import pair, send
from tests.test_telephony_control import Plant, command

ACCESS = "routing/access"
REQUESTS = "routing/requests"


def prepare(server):
    plant = Plant()
    server.controller.plant = server.plant = plant
    members = server.config.routing_policy.members
    members["201"] = {route: Membership(True, True, True, True) for route in ("normal", "specialist")}
    members["300"] = {route: Membership(True, False, True, True) for route in ("normal", "specialist")}
    server.controller.refresh(server.config)
    server.epoch = server.journal.load()["epoch"]
    plant.changes.clear()
    return plant


def get_access(server, **kwargs):
    status, access = send(server, ACCESS, **kwargs)
    assert status == 200 and access["schema_version"] == 2 and access["scope"] == "installation"
    assert access["pbx_id"] == "praxis" and access["pbx_epoch"] == server.epoch
    assert access["routing_control"]["pbx_epoch"] == server.epoch and access["generated_at"]
    assert access["migration_required"] is False
    assert all(set(row) == {"id", "routing"} for row in access["extensions"])
    assert "client_id" not in json.dumps(access)
    return access


def row(server, extension="300"):
    return next(e["routing"] for e in get_access(server)["extensions"] if e["id"] == extension)


def grant(server, key, value):
    server.links.administer(server.config, "approve", key, None,
                            web_changes={"permissions": {"routing": value}})


def test_routing_only_without_phone_live_or_gdt(server):
    link = pair(server, scopes=["routing"])
    assert send(server, "plant/state")[0] == send(server, "directory")[0] == 403
    plant = prepare(server)
    server.calls = None
    access = get_access(server)
    assert access["installation_id"] == link["installation_id"]
    assert access["granted"] and access["remote_enabled"] and access["reason_code"] is None
    assert access["routing_control"]["available"]
    assert row(server)["normal"] is False and row(server)["specialist"] is False
    assert row(server, "201")["permissions"]["normal"]["disable_reason"] == "last_member"
    denied = send(server, REQUESTS, command(server.journal.load(), "201"))
    assert denied[0] == 409 and denied[1]["error"]["code"] == "last_member"
    for route in ("normal", "specialist"):
        for member, changed in ((True, True), (True, False), (False, True)):
            cmd = command(server.journal.load(), "300", route, member=member)
            status, accepted = send(server, REQUESTS, cmd)
            assert status == 202 and accepted["request"]["state"] == "accepted"
            assert accepted["schema_version"] == 2 and accepted["error"] is None
            assert send(server, REQUESTS, cmd) == (202, accepted)
            assert row(server)[route] is (member if not changed else not member)
            server.controller.refresh(server.config)
            result = send(server, REQUESTS + "/" + cmd["request_id"])
            assert result[0] == 200 and result[1]["request"]["state"] == "applied"
            assert result[1]["request"]["changed"] is changed and "client_id" not in str(result)
            assert send(server, REQUESTS, cmd) == result
            assert row(server)[route] is member
            assert send(server, REQUESTS, dict(cmd, member=not member))[1]["error"]["code"] == "request_id_conflict"
    assert plant.changes == [(g, "300", penalty) for g in ("normal", "specialist") for penalty in (0, None)]


def test_recheck_rights_before_execution_and_result(server):
    key = pair(server, scopes=["routing"])["installation_id"]
    plant = prepare(server)
    cmd = command(server.journal.load(), "300", member=True)
    lookup = REQUESTS + "/" + cmd["request_id"]
    assert send(server, REQUESTS, cmd)[0] == 202
    grant(server, key, False)
    access = get_access(server)
    assert access["remote_enabled"] and not access["granted"] and access["reason_code"] == "routing_forbidden"
    assert not access["extensions"]
    for path, body in [(REQUESTS, cmd), (lookup, None)]:
        status, response = send(server, path, body)
        assert status == 403 and response["schema_version"] == 2 and response["request"] is None
        assert response["error"]["code"] == "routing_forbidden"
    server.controller.refresh(server.config)
    grant(server, key, True)
    assert send(server, lookup)[1]["request"]["state"] == "rejected"
    assert not plant.changes
    code = server.links.issue(server.config, ["routing"])
    assert send(server, "pair", dict(code=code, token_sha256=sha("c" * 64)), "")[0] == 200
    assert send(server, lookup, token="c" * 64)[0] == 404
    assert send(server, lookup, token="")[0] == 401
    server.links.administer(server.config, "revoke", key, None, web_changes={})
    assert send(server, lookup)[0] == 401


def test_revoke_between_inventory_and_actual_queue_change(server, monkeypatch):
    key = pair(server, scopes=["routing"])["installation_id"]
    plant = prepare(server)
    cmd = command(server.journal.load(), "300", member=True)
    assert send(server, REQUESTS, cmd)[0] == 202
    inventory = plant.inventory

    def revoke_when_applying(config):
        if server.journal.pending()[0][1]["state"] == "applying":
            grant(server, key, False)
        return inventory(config)

    monkeypatch.setattr(plant, "inventory", revoke_when_applying)
    server.controller.refresh(server.config)
    assert not plant.changes and not server.journal.pending()
    assert server.journal.request(IDENTITY + key, cmd["request_id"])[1]["error"]["code"] == "routing_forbidden"


def test_current_direction_global_switch_stale_and_conflicts(server):
    pair(server, scopes=["routing"])
    plant = prepare(server)
    cmd = command(server.journal.load(), "300", member=True)
    assert send(server, REQUESTS, dict(cmd, expires_at=stamp(time.time() - 3)))[1]["error"]["code"] == "request_expired"
    assert send(server, REQUESTS, dict(cmd, pbx_epoch=str(uuid4())))[1]["error"]["code"] == "pbx_restarted"
    assert send(server, REQUESTS, dict(cmd, expected_revision=cmd["expected_revision"] + "9"))[0] == 409
    server.controller.snapshot = replace(server.controller.snapshot, age_start=time.monotonic() - 12)
    assert get_access(server)["reason_code"] == "stale" and row(server)["normal"] is None
    assert send(server, REQUESTS, cmd)[0] == 503
    plant.connected = False
    assert get_access(server)["reason_code"] == "source_disconnected"
    plant.connected = True
    server.controller.refresh(server.config)
    assert send(server, REQUESTS, cmd)[0] == 202
    server.controller.refresh(server.config)
    policy = server.config.routing_policy
    policy.members["300"]["normal"] = Membership(True, False, False, True)
    assert not get_access(server)["routing_control"]["available"]
    server.controller.refresh(server.config)
    assert row(server)["permissions"]["normal"]["enable_reason"] == "admin_locked"
    assert row(server)["permissions"]["normal"]["can_disable"]
    assert row(server)["permissions"]["specialist"]["can_enable"]
    assert send(server, REQUESTS, cmd)[0] == 403
    assert send(server, REQUESTS + "/" + cmd["request_id"])[0] == 403
    server.config = replace(server.config, routing_policy=replace(policy, remote_enabled=False))
    server.controller.refresh(server.config)
    access = get_access(server)
    assert access["granted"] and not access["remote_enabled"] and access["reason_code"] == "global_disabled"
    assert not row(server)["permissions"]["normal"]["can_disable"]
    assert send(server, REQUESTS, command(server.journal.load(), "300"))[1]["error"]["code"] == "global_disabled"


@pytest.mark.parametrize("old", [{}, {"laptop": {"extension": "", "permissions": ["routing"]}}])
def test_direct_upgrade_discards_lists_and_never_executes_old_work(server, old):
    key = pair(server, scopes=["routing"])["installation_id"]
    with server.links.transaction(server.config) as raw:
        raw["entries"][key].update(requested=old, approved=old, checks={"state/laptop": 1})
    restarting = ControlService(server.config, server.journal, server.plant)
    assert "requested" not in restarting.links.path.read_text() and "laptop" not in restarting.links.path.read_text()
    plant = prepare(server)
    assert get_access(server)["granted"]
    cmd = command(server.journal.load(), "300", member=True)
    old_command = dict(cmd, client_id="laptop")
    for body in (old_command, dict(cmd, member=1), dict(cmd, route="ROT"), dict(cmd, extension=300)):
        assert send(server, REQUESTS, body)[0] == 400
    assert send(server, REQUESTS, cmd, extra_headers={"X-Kienzlefon-Workplace": "laptop"})[0] == 400
    assert send(server, ACCESS + "?client_id=laptop")[0] == 404
    server.journal.append(IDENTITY + key, old_command, dict(old_command, state="accepted"))
    server.controller.refresh(server.config)
    assert not plant.changes and not server.journal.pending()
    assert send(server, REQUESTS + "/" + cmd["request_id"])[0] == 404
    assert send(server, REQUESTS, dict(cmd, request_id=str(uuid4())))[0] == 202
    server.controller.refresh(server.config)
    assert plant.changes == [("normal", "300", 0)]


def test_config_changed_on_disk_blocks_read_and_write_until_reloaded(server):
    pair(server, scopes=["routing"])
    plant = prepare(server)
    cmd = command(server.journal.load(), "300", member=True)
    assert send(server, REQUESTS, cmd)[0] == 202
    path = server.config.source
    path.write_text(path.read_text().replace("remote_enabled = true", "remote_enabled = false"))
    assert send(server, ACCESS)[0] == 503
    assert send(server, REQUESTS, cmd)[0] == 503
    assert send(server, REQUESTS + "/" + cmd["request_id"])[0] == 503
    server.controller.refresh(server.config, current_config=server._current_config)
    assert not get_access(server)["remote_enabled"]
    assert not plant.changes
