"""Control v2 installations. Only digests go into the private grant store."""
from __future__ import annotations

import fcntl
import hashlib
import hmac
import json
import os
import re
import secrets
import time
from contextlib import contextmanager
from uuid import uuid4

from .call_directory import digest, instance, private_json, revision
from .middleware import private_write
from .telephony_control import ControlError, SourceError, UUID

RIGHTS = ("directory", "read", "dial", "transfer", "routing", "live", "statistics")
HEX = re.compile("[0-9a-f]{64}")
LINK = "control-link.json"
IDENTITY = "control31-"
DIRECTORY_MODE = {"mode": "directory"}


def valid(ok, code="invalid_request"):
    if not ok:
        raise ControlError(code)


def sha(text):
    return hashlib.sha256(text.encode("ascii")).hexdigest()


def network_id(cfg):
    path = cfg.source.parent / LINK
    return digest(private_json(path)) if path.exists() else ""


def rights(values, allowed=RIGHTS):
    valid(isinstance(values, list) and all(v in allowed for v in values) and len(set(values)) == len(values))
    return sorted(values)


def discard_assignments(entry):
    """Old seat lists never grant or restrict the installation's service rights."""
    entry.pop("requested", None)
    entry.pop("approved", None)
    for check in list(entry.get("checks", {})):
        if check.startswith("state/"):
            del entry["checks"][check]


def phone_rights(cfg, entry):
    scopes = set(entry["permissions"])
    if not entry.get("directory_allowed") or not {"read", "directory"} <= scopes:
        return []
    if cfg.middleware.enabled and not cfg.middleware.click_to_dial:
        scopes.discard("dial")
    return sorted(scopes & {"read", "dial", "transfer"})


def view(cfg, identifier, entry, epoch=None, available=False):
    rev = digest([revision(cfg), identifier, entry["permissions"]])
    extra = {}
    if entry.get("directory_allowed") or entry.get("directory_mode"):
        access = dict(mode="directory" if entry.get("directory_mode") else "legacy",
                      permissions=phone_rights(cfg, entry))
        extra["phone_access"] = access
        rev = digest([rev, access])
    return dict(schema_version=2, pbx_id=cfg.control_api.pbx_id, pbx_epoch=epoch, revision=rev, **extra,
                installation_id=identifier, available=bool(available), permissions=entry["permissions"],
                # Empty response fields for the connection check in T2med 1.8.1.
                clients=[], pending=[])


class Links:
    def __init__(self, directory):
        self.dir = directory
        self.path = directory / "middleware-v2.json"

    def read(self, cfg):
        if not os.path.lexists(self.path):
            return {"pbx_id": cfg.control_api.pbx_id, "entries": {}}
        data = private_json(self.path)
        valid(data["pbx_id"] == cfg.control_api.pbx_id, "state_unavailable")
        for entry in data["entries"].values():
            discard_assignments(entry)
        return data

    def migrate(self, cfg):
        if self.path.exists() and any(
                "requested" in e or "approved" in e for e in private_json(self.path)["entries"].values()):
            # Re-read under the same lock as concurrent admin and pairing changes.
            with self.transaction(cfg):
                pass

    @contextmanager
    def transaction(self, cfg):
        self.dir.mkdir(parents=True, mode=0o700, exist_ok=True)
        fd = os.open(self.dir / ".middleware-v2.lock", os.O_NOFOLLOW | os.O_CREAT | os.O_RDWR, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            data = self.read(cfg)
            yield data
            output = json.dumps(data, sort_keys=True, separators=(",", ":"))
            valid(len(output) <= 512 * 1024, "payload_too_large")
            private_write(self.path, output)
            d = os.open(self.dir, os.O_DIRECTORY | os.O_RDONLY)
            try:
                os.fsync(d)
            finally:
                os.close(d)
        finally:
            os.close(fd)

    def issue(self, cfg, permissions, directory_allowed=False):
        valid(cfg.directory and cfg.control_api.enabled and cfg.control_api.pbx_id, "state_unavailable")
        valid(type(directory_allowed) is bool)
        code = secrets.token_hex(16)
        with self.transaction(cfg) as data:
            data["invite"] = dict(hash=sha(code), expires=int(time.time()) + 600, network=network_id(cfg),
                                  permissions=rights(permissions), directory_allowed=directory_allowed)
        return code

    def pair(self, cfg, body):
        from .control_api import credentials
        modern = "phone_access" in body
        valid(set(body) <= {"code", "token_sha256", "clients", "phone_access"}
              and {"code", "token_sha256"} <= set(body) and body.get("clients", []) == [])
        valid(not modern or body["phone_access"] == DIRECTORY_MODE)
        code, token = body["code"], body["token_sha256"]
        valid(isinstance(code, str) and re.fullmatch("[a-f0-9]{32}", code), "unauthenticated")
        valid(isinstance(token, str) and HEX.fullmatch(token))
        with self.transaction(cfg) as data:
            invite = data.get("invite")
            valid(invite and invite["network"] == network_id(cfg) and 0 < invite["expires"] - time.time() <= 600
                  and hmac.compare_digest(invite["hash"], sha(code)), "unauthenticated")
            for path in (cfg.control_api.credentials_file, cfg.source.parent / "call-identities.json"):
                if path.exists():
                    valid(token not in credentials(path).values(), "client_forbidden")
            valid(all(e["hash"] != token for e in data["entries"].values()), "client_forbidden")
            key = str(uuid4())
            valid(not modern or invite.get("directory_allowed"), "client_forbidden")
            entry = dict(hash=token, permissions=invite["permissions"], enabled=True, created=int(time.time()),
                         directory_allowed=bool(invite.get("directory_allowed")), directory_mode=modern)
            data["entries"][key] = entry
            del data["invite"]
        return key, entry

    def find(self, cfg, header):
        match = re.fullmatch("Bearer ([0-9a-f]{64})", header)
        if match and self.path.exists():
            token = sha(match[1])
            for key, entry in self.read(cfg)["entries"].items():
                if hmac.compare_digest(entry["hash"], token):
                    valid(entry["enabled"], "unauthenticated")
                    return key, entry
        return None

    def activate(self, service, key, body):
        valid(set(body) == {"revision", "phone_access"} and body["phone_access"] == DIRECTORY_MODE)
        with service.journal.locked(), service.calls.lock, self.transaction(service.config) as data:
            cfg = service.config
            entry = data["entries"].get(key)
            valid(entry and entry["enabled"], "unauthenticated")
            valid(phone_rights(cfg, entry), "client_forbidden")
            valid(cfg.source.read_bytes() == service.calls.config_bytes and service.calls.ready, "state_unavailable")
            rev = view(cfg, key, entry)["revision"]
            valid(rev == body["revision"], "revision_conflict")
            if not entry.get("directory_mode"):
                check = entry.get("directory_probe", {})
                valid(check.get("revision") == rev and check.get("epoch") == service.epoch and
                      check.get("network") == network_id(cfg) and 0 <= time.time() - check.get("at", 0) <= 300,
                      "revision_conflict")
                try:
                    valid(not service.plant.channels(), "call_conflict")
                except SourceError:
                    raise ControlError("state_unavailable") from None
                entry["directory_mode"] = True
                for name in ("generation", "checked_at", "directory_probe"):
                    entry.pop(name, None)
            return entry

    def record_probe(self, cfg, key, result):
        with self.transaction(cfg) as data:
            entry = data["entries"].get(key)
            valid(entry and entry["enabled"] and phone_rights(cfg, entry), "client_forbidden")
            valid(view(cfg, key, entry)["revision"] == result["revision"], "revision_conflict")
            entry["directory_probe"] = dict(at=time.time(), revision=result["revision"],
                                            epoch=result["pbx_epoch"], network=network_id(cfg))

    def record_check(self, cfg, key, entry, connection, check):
        """For legacy retirement require reads with the actual new credential, all on the same revision."""
        now = int(time.time())
        rev = connection["revision"]
        if not connection["available"]:
            return
        if not cfg.middleware.enabled and check not in ("connection", "directory"):
            return
        network = network_id(cfg)
        generation = digest([rev, connection["pbx_epoch"], network])
        if entry.get("generation") == generation and now - entry.get("checks", {}).get(check, 0) < 60:
            return
        required = {"connection", "directory"}
        if cfg.middleware.enabled:
            required.add("occupancy")
            if "statistics" in entry["permissions"]:
                required.add("statistics")
            if "live" in entry["permissions"]:
                required.add("plant/state")
            if phone_rights(cfg, entry):
                required.add("phone_state")
        with self.transaction(cfg) as data:
            active = data["entries"].get(key)
            valid(active and active["enabled"] and view(cfg, key, active)["revision"] == rev, "revision_conflict")
            if active.get("generation") != generation:
                active.update(generation=generation, checks={})
                active.pop("checked_at", None)
            active["checks"][check] = now
            if all(0 <= now - active["checks"].get(k, 0) <= 300 for k in required):
                active.update(checked_at=min(active["checks"][k] for k in required),
                              checked_revision=rev, checked_network=network)

    def administer(self, cfg, action, key, rev, permissions=None, *, directory_allowed=None, web_changes=None):
        with self.transaction(cfg) as data:
            entry = data["entries"].get(key)
            if web_changes is None:
                valid(entry and view(cfg, key, entry)["revision"] == rev, "revision_conflict")
            else:
                valid(entry and isinstance(web_changes, dict), "unknown_installation")
                if action == "approve":
                    # Use the current grants inside the same transaction as the write.
                    valid(set(web_changes) <= {"permissions", "directory_allowed"})
                    scopes = set(entry["permissions"])
                    delta = web_changes.get("permissions", {})
                    valid(isinstance(delta, dict))
                    for choice, enabled in delta.items():
                        valid(choice in RIGHTS and type(enabled) is bool)
                        if enabled:
                            scopes.add(choice)
                        else:
                            scopes.discard(choice)
                    permissions = sorted(scopes)
                    if "directory_allowed" in web_changes:
                        directory_allowed = web_changes["directory_allowed"]
                        valid(type(directory_allowed) is bool)
            entry.pop("directory_probe", None)
            if action == "revoke":
                del data["entries"][key]
            elif action in {"block", "unblock"}:
                entry["enabled"] = action == "unblock"
                entry.pop("checked_at", None)
                entry.pop("generation", None)
            else:
                valid(action == "approve")
                entry["permissions"] = rights(permissions)
                if directory_allowed is not None:
                    valid(type(directory_allowed) is bool)
                    entry["directory_allowed"] = directory_allowed
                entry.pop("generation", None)
                entry.pop("checked_at", None)

    def overview(self, cfg):
        data = self.read(cfg)
        result = []
        for key, entry in data["entries"].items():
            state = view(cfg, key, entry)
            state.pop("clients")
            state.pop("pending")
            result.append(dict(state, enabled=entry["enabled"], checked_at=entry.get("checked_at"),
                               directory_allowed=bool(entry.get("directory_allowed"))))
        return result

    def permits(self, cfg, principal):
        if not principal.startswith(IDENTITY):
            return False
        entry = self.read(cfg)["entries"].get(principal[len(IDENTITY):])
        return bool(entry and entry["enabled"] and "routing" in entry["permissions"])


def phone_request(handler, connection, entry, identity, body, preview):
    """Authorize the installation, phone lifetime and session before dispatch."""
    from urllib.parse import parse_qs, urlsplit

    service = handler.server.service
    cfg = service.config
    method = handler.command
    parsed = urlsplit(handler.path)
    path = parsed.path.removeprefix("/control/v2/")
    query = parse_qs(parsed.query, keep_blank_values=True, max_num_fields=4)
    valid(not parsed.fragment and all(len(v) == 1 for v in query.values()))
    if method == "POST":
        valid(not query and not {"client_id", "source_extension"} & body.keys())
        ext = body.get("extension")
    else:
        valid(set(query) <= ({"extension", "after", "pbx_epoch"} if path == "events" else {"extension"}))
        ext = query.get("extension", [""])[0]
    allowed = phone_rights(cfg, entry)
    valid(allowed and isinstance(ext, str) and ext in cfg.directory.phones, "client_forbidden")
    def header(name):
        values = handler.headers.get_all("X-Kienzlefon-" + name, [])
        valid(len(values) == 1)
        return values[0]
    session = header("Session")
    valid(UUID.fullmatch(session))
    life = instance(cfg, ext)
    valid(header("Instance") == life, "revision_conflict")
    rev = connection["revision"]
    if method == "POST":
        valid(header("Revision") == rev, "revision_conflict")
    if preview:
        valid(method == "GET" and path == "state" and not entry.get("directory_mode"), "client_forbidden")
    actor = digest([identity, life, session])
    status, result = service.calls.handle(method, path, query, body, identity, ext, actor, rev, preview=preview)
    result.update(extension=ext, instance_id=life)
    if path == "state" and result.get("available"):
        key = connection["installation_id"]
        if preview:
            result.update(probe_only=True)
            service.links.record_probe(cfg, key, result)
        else:
            service.links.record_check(cfg, key, entry, connection, "phone_state")
    return handler._json(status, result)


def dispatch(handler, installation):
    """Route authenticated calls without giving this principal access to legacy paths."""
    from .call_directory import directory, public_names
    service = handler.server.service
    cfg = service.config
    path = handler.path.removeprefix("/control/v2/")
    method = handler.command
    if path.startswith("routing/"):
        valid(installation, "unauthenticated")
        valid("X-Kienzlefon-Workplace" not in handler.headers)
        return handler._routing(*installation)
    valid(service.calls and cfg.source.read_bytes() == service.calls.config_bytes, "state_unavailable")
    if path == "pair":
        valid(method == "POST", "method_not_allowed")
        key, entry = service.links.pair(cfg, handler._body(nested=True))
    else:
        valid(installation, "unauthenticated")
        key, entry = installation
    if path == "connection" and method == "POST":
        body = handler._body(nested=True)
        entry = service.links.activate(service, key, body)
    connection = view(cfg, key, entry, service.epoch, service.calls.ready)
    modern = entry.get("directory_mode", False)
    preview = handler.headers.get("X-Kienzlefon-Phone-Mode") == "directory" and not modern
    if preview:
        valid(method == "GET" and phone_rights(cfg, entry) and
              (path in ("connection", "directory") or path.startswith("state?")), "client_forbidden")
    if path in ("pair", "connection"):
        valid(method in ("GET", "POST"), "method_not_allowed")
        if path == "connection" and method == "GET":
            service.links.record_check(cfg, key, entry, connection, path)
        return handler._json(200, connection)
    scope = set(entry["permissions"])
    identity = IDENTITY + key
    common = dict(schema_version=2, pbx_id=cfg.control_api.pbx_id, pbx_epoch=service.epoch)
    if path in {"directory", "plant/capabilities", "plant/state", "statistics", "occupancy"}:
        valid(method == "GET", "method_not_allowed")
        if path == "occupancy":
            try:
                valid(service.plant.connected and service.epoch, "state_unavailable")
                count = len(service.plant.channels())
            except SourceError:
                raise ControlError("state_unavailable") from None
            if count == 0:
                service.links.record_check(cfg, key, entry, connection, path)
            return handler._json(200, dict(common, available=True, active_channels=count, busy=bool(count)))
        if path == "directory":
            valid("directory" in scope, "client_forbidden")
            with service.calls.lock:
                valid(cfg is service.config, "state_unavailable")
                result = directory(service.calls, public_names(cfg), connection["revision"], phones=modern or preview)
            if preview:
                result["probe_only"] = True
            elif result["available"]:
                service.links.record_check(cfg, key, entry, connection, path)
            return handler._json(200, result)
        if path == "statistics":
            valid("statistics" in scope, "client_forbidden")
            today = service.statistics.today(connection["available"])
            if today["status"] != "unavailable":
                service.links.record_check(cfg, key, entry, connection, path)
            return handler._json(200, dict(common, call_statistics={"today": today}))
        valid("live" in scope, "client_forbidden")
        state = service.state() if path == "plant/state" else service.capabilities()
        if path == "plant/state" and handler.headers.get("X-Kienzlefon-Display") == "1":
            state["ai_enabled"] = cfg.ai_integration.admission_enabled
        if path == "plant/state":
            service.links.record_check(cfg, key, entry, connection, path)
        return handler._json(200, state)
    body = handler._body() if method == "POST" else {}
    valid(modern or preview, "client_forbidden")
    return phone_request(handler, connection, entry, identity, body, preview)
