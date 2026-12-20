"""Control v2: durable command IDs and an employee-scoped projection of local AMI events."""
from __future__ import annotations

import hashlib
import json
import re
import threading
import time
from contextlib import nullcontext
from uuid import NAMESPACE_URL, uuid4, uuid5

from .call_directory import instance, public_names
from .dialing import decide_number
from .directory import outbound
from .phone_plan import endpoint
from .telephony_control import ControlError, UUID, RETENTION, Rejected, SourceError, stamp

STATION = re.compile(r"(?:PJSIP/(\d+)-[A-Fa-f0-9]+|Local/(\d+)@kzf-phone-[A-Fa-f0-9]+;1)")
OUTSIDE = re.compile(r"Local/(\d+)@kzf-out-[A-Fa-f0-9]+;1")
REASONS = {"17": "busy", "18": "no_answer", "19": "no_answer", "21": "rejected",
           "26": "answered_elsewhere", "34": "no_capacity", "44": "no_capacity", "16": "normal"}
TERMINAL = {"ended", "failed", "cancelled", "unknown"}
BASE_KEYS = {"pbx_id", "extension", "request_id"}
DIAL_KEYS = BASE_KEYS | {"target_type", "target"}


def station(name):
    match = STATION.fullmatch(name)
    return (match[1] or match[2]) if match else ""


def safe_peer(config, value):
    if not re.fullmatch(r"\+?[0-9]{2,32}", value):
        return ""
    normalized = decide_number(config.dial_rules, value).normalized
    if normalized and any(decide_number(config.dial_rules, p.mobile).normalized == normalized
                          for p in config.directory.phones.values() if p.mobile):
        return ""
    return value


def new_call(identifier, source="", target="", request=""):
    return {"call_id": identifier, "request_id": request, "source_extension": source,
            "peer_number": target, "phase": "calling_employee" if source else "offered",
            "reason": None, "group": None, "legs": {}, "transfer": None, "updated": time.time()}


class Calls:
    def __init__(self, service):
        self.service = service
        self.config_bytes = service.config.source.read_bytes()
        self.journal = service.journal
        self.lock = threading.RLock()
        self.calls = {}
        self.links = {}
        self.channels = {}
        self.devices = {}
        self.epoch = None
        self.session = None
        self.synced = 0.0
        with self.journal.connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS call_commands(
                    identity TEXT, id TEXT, client TEXT, signature TEXT, response TEXT,
                    PRIMARY KEY(identity,id));
                CREATE TABLE IF NOT EXISTS call_state(id TEXT PRIMARY KEY, epoch TEXT, body TEXT, updated REAL);
                CREATE TABLE IF NOT EXISTS transfer_state(id TEXT PRIMARY KEY, body TEXT, updated REAL);
                CREATE TABLE IF NOT EXISTS call_events(seq INTEGER PRIMARY KEY AUTOINCREMENT,
                    epoch TEXT, extensions TEXT, body TEXT, updated REAL);
            """)
            for identifier, epoch, body in db.execute("SELECT id,epoch,body FROM call_state"):
                call = json.loads(body)
                if call["phase"] not in TERMINAL:
                    self.calls[identifier] = call
                    for alias in call.get("links", []):
                        self.links[alias] = identifier

    @property
    def ready(self):
        return (self.epoch and self.epoch == self.service.epoch and self.service.plant.connected
                and self.session == self.service.plant.sessions and time.monotonic() - self.synced < 10)

    def sync(self):
        plant = self.service.plant
        if not self.service.config.directory or not self.service.epoch or not plant.connected:
            return
        with self.lock:
            batch, gap = plant.connection.drain_calls()
            if hasattr(self.service, "statistics"):
                self.service.statistics.capture(batch, (plant.sessions, self.service.epoch), gap)
            reconnect = gap or self.session != plant.sessions or self.epoch != self.service.epoch
            self.epoch = self.service.epoch
            if reconnect:
                # Replay notifications before the snapshot. Otherwise a stale
                # Newchannel from a disconnected session can resurrect an ended leg.
                for event in batch:
                    self.event(event)
                batch = []
                self.devices.clear()
                try:
                    for record in plant._action("DeviceStateList", complete="devicestatelistcomplete"):
                        if record.get("event", "").lower() == "devicestatechange":
                            self.event(record)
                except Rejected:
                    # Some systems expose only the subsequent DeviceStateChange events.
                    pass
                snapshot = plant.channels()
                self.channels.clear()
                for call in self.calls.values():
                    for leg in call["legs"].values():
                        leg["bridge"] = ""
                for record in snapshot.values():
                    self.event({**record, "event": "Newchannel"})
                for record in snapshot.values():
                    if record.get("bridgeid"):
                        self.event({**record, "event": "BridgeEnter", "bridgeuniqueid": record["bridgeid"]})
                for call in list(self.calls.values()):
                    if call["phase"] in TERMINAL:
                        continue
                    missing = [uid for uid in call["legs"] if uid not in snapshot]
                    for uid in missing:
                        call["legs"][uid]["phase"] = "ended"
                    if not set(call["legs"]) & snapshot.keys():
                        self.emit(call, "unknown", reason="state_lost")
                    elif missing and call["phase"] == "connected" and not any(
                            self.own_leg(call, ext) for ext in self.participants(call) if ext):
                        self.emit(call, "unconfirmed", reason="state_lost")
                self.session = plant.sessions
            for event in batch:
                self.event(event)
            self.synced = time.monotonic()
            for key, call in list(self.calls.items()):
                if call["phase"] == "calling_employee" and not call["legs"] and time.time() - call["updated"] > 35:
                    self.emit(call, "unknown", reason="state_lost")
                if call["phase"] in TERMINAL and time.time() - call["updated"] > 60:
                    self.calls.pop(key)
                    for alias in call.get("links", []):
                        if self.links.get(alias) == key:
                            self.links.pop(alias)

    def prune(self):
        with self.journal.connect() as db:
            db.execute("DELETE FROM call_events WHERE updated<?", (time.time() - RETENTION,))
            db.execute("DELETE FROM transfer_state WHERE updated<?", (time.time() - RETENTION,))
            db.execute("DELETE FROM call_state WHERE updated<?", (time.time() - RETENTION,))

    @staticmethod
    def participants(call):
        return {leg["extension"] for leg in call["legs"].values() if leg["extension"]} | {call["source_extension"]}

    def emit(self, call, phase, uid="", reason=None):
        leg = call["legs"].get(uid, {})
        transfer = call["transfer"]
        item = {"call_id": call["call_id"], "request_id": call["request_id"] or None,
                "leg_id": leg.get("leg_id"), "extension": leg.get("extension") or None,
                "role": leg.get("role"), "group": call["group"], "phase": phase, "reason": reason,
                "transfer_id": transfer["transfer_id"] if transfer else None, "at": stamp()}
        if phase not in {"leg_ended", "ringing", "answered", "dialing"}:
            call.update(phase=phase, reason=reason)
        call["updated"] = time.time()
        recipients = self.participants(call) - {""}
        if not recipients:
            return
        if phase == "leg_ended" and leg.get("extension"):
            recipients = {leg["extension"]}
        lifetimes = call.setdefault("lifetimes", {})
        subscriptions = []
        for number in recipients:
            life = lifetimes.setdefault(number, instance(self.service.config, number))
            if life:
                subscriptions.append(number + "@" + life)
        if call.get("actor"):
            item["_owner"] = [call["source_extension"], call["actor"]]
        with self.journal.connect() as db:
            db.execute("INSERT OR REPLACE INTO call_state VALUES(?,?,?,?)",
                       (call["call_id"], self.epoch, json.dumps(call), call["updated"]))
            if transfer:
                db.execute("INSERT OR REPLACE INTO transfer_state VALUES(?,?,?)",
                           (transfer["transfer_id"], json.dumps(call), call["updated"]))
            db.execute("INSERT INTO call_events(epoch,extensions,body,updated) VALUES(?,?,?,?)",
                       (self.epoch, json.dumps(sorted(subscriptions)), json.dumps(item), call["updated"]))

    def relate(self, call, *aliases):
        for alias in aliases:
            if alias and self.links.get(alias) != call["call_id"]:
                self.links[alias] = call["call_id"]
                call.setdefault("links", []).append(alias)

    def add_leg(self, call, uid, ext, role):
        call["legs"][uid] = {"leg_id": str(uuid5(NAMESPACE_URL, f"{self.epoch}/leg/{uid}")),
                             "extension": ext, "role": role, "phase": "dialing", "bridge": ""}
        self.emit(call, "dialing", uid)

    def event(self, row):
        cfg = self.service.config
        name = row.get("channel", "")
        kind = row.get("event", "").lower()
        uid = row.get("uniqueid", "")
        linked = row.get("linkedid") or uid
        if kind == "devicestatechange":
            match = re.fullmatch(r"PJSIP/([0-9]{2,8})", row.get("device", ""))
            if match and match[1] in cfg.directory.phones and match[1] not in cfg.mobile_extensions:
                self.devices[match[1]] = {
                    "NOT_INUSE": "idle", "INUSE": "busy", "BUSY": "busy", "ONHOLD": "busy",
                    "RINGINUSE": "ringing", "RINGING": "ringing", "UNAVAILABLE": "offline", "INVALID": "offline",
                }.get(row.get("state", "").upper(), "unknown")
            return
        if kind == "originateresponse":
            identifier = row.get("channelid", "") or uid
            call = self.calls.get(identifier.removeprefix("kf3-"))
            if call and row.get("response") == "Failure" and call["phase"] == "calling_employee":
                self.emit(call, "failed", reason={"5": "busy", "3": "no_answer"}.get(row.get("reason"), "unknown"))
            return
        if not uid or not name:
            return
        source = self.links.get(uid) or self.links.get(linked) or linked.removeprefix("kf3-")
        if kind == "userevent" and row.get("userevent") == "KF3Stage":
            source = row.get("callref", "")
            if source not in self.calls:
                return
            self.relate(self.calls[source], linked, uid)
        call = self.calls.get(source)
        ext = station(name)
        if ext not in cfg.directory.phones and ext not in cfg.ai_integration.extensions:
            ext = ""
        outside = OUTSIDE.fullmatch(name)
        if kind in {"newchannel", "bridgeenter"}:
            self.channels[uid] = name
        if not call and kind in {"newchannel", "bridgeenter", "dialbegin", "queuecallerjoin", "agentcalled"}:
            if not (ext or name.startswith(("PJSIP/", "Local/"))):
                return
            identifier = str(uuid5(NAMESPACE_URL, f"{self.epoch}/{linked}"))
            call = self.calls.setdefault(identifier, new_call(identifier))
            self.relate(call, linked)
        if not call:
            if kind == "hangup":
                self.channels.pop(uid, None)
            return
        if kind == "hangup":
            self.channels.pop(uid, None)
        if call["phase"] in TERMINAL:
            return
        self.relate(call, linked, uid)
        if kind == "dialbegin":
            dest = row.get("destuniqueid")
            self.relate(call, dest, row.get("destlinkedid"))
            target = row.get("destchannel", "")
            # Only the actual employee-facing channel can initiate public calls.
            # DialBegin on the private ;2 half contains the mobile number.
            if ext and not call["transfer"] and not call["request_id"] and uid == linked:
                call["source_extension"] = ext
                call["peer_number"] = safe_peer(cfg, row.get("dialstring", "").split("@")[0])
                if dest and target.startswith("PJSIP/") and not station(target) and dest not in call["legs"]:
                    self.channels[dest] = target
                    self.add_leg(call, dest, "", "peer")
            return
        if kind == "dialend":
            # A Local proxy may report cause 16 even when its provider refused the call.
            dest = row.get("destuniqueid")
            reason = {"NOANSWER": "no_answer", "BUSY": "busy", "CONGESTION": "no_capacity",
                      "CHANUNAVAIL": "unavailable"}.get(row.get("dialstatus"))
            if reason:
                if name.startswith("Local/") and name.endswith(";2"):
                    dest = next((key for key, value in self.channels.items() if value == name[:-1] + "1"), None)
                if dest in call["legs"]:
                    call["legs"][dest]["dial_reason"] = reason
            return
        if kind == "queuecallerjoin":
            call["group"] = "specialist" if row.get("queue") == cfg.special_queue.name else "normal"
            return
        transfer = call["transfer"]
        if kind == "userevent" and row.get("userevent") == "KF3Stage":
            phase = row.get("phase")
            if phase == "answered" and call["phase"] == "calling_employee":
                self.emit(call, "calling_target", uid)
            elif transfer and row.get("transferref") == transfer["transfer_id"] and phase in {
                    "dialing_target", "returning", "priority_queue"}:
                transfer.update(phase=phase)
                self.emit(call, phase, uid)
            return
        # The real provider side of a proxy is private. Both employee and external
        # destination have unique, stable front halves in the public call graph.
        incoming = (uid == linked and name.startswith("PJSIP/") and not ext
                    and not call["request_id"] and not row.get("context", "").startswith("kzf-out"))
        if incoming and not call["peer_number"]:
            call["peer_number"] = safe_peer(cfg, row.get("calleridnum", ""))
        if uid not in call["legs"] and (ext or outside or incoming) and kind in {"newchannel", "newstate", "bridgeenter"}:
            role = "employee" if ext else "peer"
            if transfer and transfer["phase"] in {"requested", "transferred", "dialing_target"}:
                role = "consult_target" if transfer["mode"] == "attended" else role
            if not call["peer_number"] and ext and not call["request_id"] and uid != linked:
                call["peer_number"] = safe_peer(cfg, row.get("calleridnum", ""))
            self.add_leg(call, uid, ext, role)
        leg = call["legs"].get(uid)
        if not leg:
            if kind == "hangup" and not any(alias in self.channels for alias in call.get("links", [])):
                if not self.participants(call) - {""}:
                    self.calls.pop(call["call_id"], None)
                    for alias in call["links"]:
                        self.links.pop(alias, None)
            return
        if kind in {"newchannel", "newstate"}:
            phase = {"Ringing": "ringing", "Up": "answered"}.get(row.get("channelstatedesc"))
            if phase and leg["phase"] not in {phase, "connected", "ended"}:
                leg["phase"] = phase
                self.emit(call, phase, uid)
        elif kind == "bridgeleave":
            if not row.get("bridgeuniqueid") or row["bridgeuniqueid"] == leg["bridge"]:
                leg["bridge"] = ""
        elif kind == "bridgeenter" and row.get("bridgeuniqueid"):
            bridge = row["bridgeuniqueid"]
            leg["bridge"] = bridge
            pair = [item for item in call["legs"].values() if item["bridge"] == bridge]
            if len(pair) != 2 or (not transfer and not any(item["extension"] for item in pair)):
                return
            for item in pair:
                item["phase"] = "connected"
            phase = "connected"
            if transfer and transfer["phase"] not in {"returned", "target_connected"}:
                employee = next((p for p in pair if p["extension"] == transfer["source_extension"]), None)
                if employee and any(p["role"] == "consult_target" for p in pair):
                    phase = "consulting"
                elif employee:
                    phase = "returned"
                else:
                    phase = "target_connected"
                transfer["phase"] = phase
            self.emit(call, phase, uid)
            if call["group"]:
                for spare, offer in call["legs"].items():
                    if offer["extension"] and offer["phase"] in {"dialing", "ringing"}:
                        offer.update(phase="ended", reason="answered_elsewhere")
                        self.emit(call, "leg_ended", spare, "answered_elsewhere")
        elif kind == "hangup":
            if leg["phase"] == "ended":
                return
            reason = REASONS.get(row.get("cause"), "unknown")
            if reason in {"normal", "unknown"} and leg["phase"] != "connected":
                reason = leg.get("dial_reason", reason)
            if (call["group"] and leg["extension"] and reason == "normal" and leg["phase"] != "connected"
                    and any(item["extension"] and item["phase"] in {"connected", "answered"}
                            for item in call["legs"].values())):
                reason = "answered_elsewhere"
            leg.update(phase="ended", bridge="", reason=reason)
            self.emit(call, "leg_ended", uid, reason)
            active = [p for p in call["legs"].values() if p["phase"] != "ended"]
            if not active:
                phase = "failed" if call["phase"] in {"calling_employee", "calling_target", "offered"} else "ended"
                if phase == "failed" and reason in {"unknown", "normal"}:
                    reason = next((p["reason"] for p in call["legs"].values()
                                   if p.get("reason") not in {None, "normal", "unknown"}), reason)
                self.emit(call, phase, uid, reason)

    def own_leg(self, call, ext):
        active = [(uid, leg) for uid, leg in call["legs"].items()
                  if leg["extension"] == ext and leg["phase"] == "connected" and leg.get("bridge")]
        if len(active) != 1:
            return None
        uid, leg = active[0]
        participants = {k for k, item in call["legs"].items() if item["bridge"] == leg["bridge"]}
        if len(participants) != 2 or not participants <= self.channels.keys():
            return None
        return uid, leg["bridge"], participants

    def visible(self, call, ext, actor):
        if call.get("lifetimes", {}).get(ext) != instance(self.service.config, ext):
            return False
        return call["source_extension"] != ext or call.get("actor") in (None, actor)

    def actions(self, call, ext, actor):
        if not self.visible(call, ext, actor):
            return []
        if not self.ready or call["phase"] in TERMINAL:
            return []
        transfer = call["transfer"]
        if transfer and transfer["phase"] in {"completing", "cancelling", "returning", "priority_queue"}:
            return []
        if transfer and transfer["phase"] in {"requested", "dialing_target", "consulting", "transferred"}:
            if transfer["mode"] == "attended" and transfer["source_extension"] == ext:
                if transfer["owner"][1] != actor:
                    return []
                return ["complete", "cancel"] if transfer["phase"] == "consulting" else ["cancel"]
            return []
        return ["blind", "attended"] if self.own_leg(call, ext) else []

    def view(self, call, ext, actor):
        if ext not in self.participants(call) or not self.visible(call, ext, actor):
            raise ControlError("unknown_call")
        result = {k: call[k] for k in ("call_id", "request_id", "phase", "reason", "group", "peer_number")}
        if not self.ready and result["phase"] not in TERMINAL:
            result["phase"] = "unknown"
        result["legs"] = [{k: v for k, v in leg.items() if k not in {"bridge", "dial_reason"}} for leg in call["legs"].values()]
        if call["source_extension"] and call["source_extension"] != ext and call["peer_number"] == ext:
            result["peer_number"] = call["source_extension"]
        else:
            result["peer_number"] = safe_peer(self.service.config, result["peer_number"])
        live = self.calls.get(call["call_id"])
        result["allowed_actions"] = self.actions(live, ext, actor) if live and live["transfer"] == call["transfer"] else []
        if call["transfer"]:
            result["transfer"] = {key: value for key, value in call["transfer"].items()
                                  if key not in {"source_uid", "owner"}}
            result["transfer"]["extension"] = result["transfer"].pop("source_extension")
            if result["transfer"]["target_type"] == "external":
                result["transfer"]["target"] = safe_peer(self.service.config, result["transfer"]["target"])
        return result

    def state(self, ext):
        if not self.ready:
            return "unknown"
        state = ("idle" if ext in self.service.config.mobile_extensions else self.devices.get(ext, "idle"))
        for call in self.calls.values():
            if ext in call.get("lifetimes", {}) and call["lifetimes"][ext] != instance(self.service.config, ext):
                continue
            if call["phase"] in TERMINAL:
                continue
            if call["phase"] == "calling_employee" and call["source_extension"] == ext:
                state = "dialing"
            for leg in call["legs"].values():
                if leg["extension"] != ext or leg["phase"] == "ended":
                    continue
                if leg["phase"] in {"answered", "connected"}:
                    return "busy"
                state = leg["phase"]
        return state

    def request(self, path, body, identity, ext, actor):
        cfg = self.service.config
        request_id = body.get("request_id")
        if (body.get("pbx_id") != cfg.control_api.pbx_id or body.get("extension") != ext
                or not isinstance(request_id, str)
                or not UUID.fullmatch(request_id)):
            raise ControlError("invalid_request")
        signature = hashlib.sha256(json.dumps([path, body], sort_keys=True).encode()).hexdigest()
        with self.journal.connect() as db:
            prior = db.execute("SELECT signature,response,client FROM call_commands WHERE identity=? AND id=?",
                               (identity, request_id)).fetchone()
            if prior:
                if signature != prior[0] or actor != prior[2]:
                    raise ControlError("request_id_conflict")
                return json.loads(prior[1])
        if not self.ready:
            raise ControlError("state_unavailable")
        result = {"request_id": request_id, "extension": ext, "state": "unknown", "pbx_epoch": self.epoch}
        if path in {"calls", "transfers"}:
            keys = DIAL_KEYS if path == "calls" else DIAL_KEYS | {"call_id", "mode"}
            if set(body) != keys:
                raise ControlError("invalid_request")
            target, kind = body["target"], body["target_type"]
            if not isinstance(target, str) or not re.fullmatch(r"\+?[0-9]{2,32}", target):
                raise ControlError("invalid_target")
            if kind == "internal" and target in cfg.directory.phones and target != ext:
                number = target
            elif (kind == "external" and target not in cfg.local_extensions
                  and decide_number(cfg.dial_rules, target).allowed):
                # Direct calls redact the peer in view(). Transfers publish their target verbatim.
                if path == "transfers" and not safe_peer(cfg, target):
                    raise ControlError("invalid_target")
                from .config import did_variants
                variants = did_variants(target, cfg.dial_rules.area_code)
                if any(variants & did_variants(line.did, cfg.dial_rules.area_code)
                       for line in cfg.directory.lines.values()):
                    raise ControlError("invalid_target")
                number = "00" + target[1:] if target.startswith("+") else target
            else:
                raise ControlError("invalid_target")
            trunk, caller = outbound(cfg, ext)
            values = {"KF3_SOURCE": ext, "KF3_TARGET": number, "KF3_TYPE": kind,
                      "KF3_TRUNK": trunk, "KF3_CLI": caller}
        plant = self.service.plant
        if path == "calls":
            if self.state(ext) != "idle":
                raise ControlError("extension_busy")
            cid = str(uuid4())
            call = new_call(cid, ext, target, request_id)
            call["actor"] = actor
            values["KF3_CALL"] = cid
            result["call_id"] = cid
            action = "Originate"
            fields = {"Channel": endpoint(cfg, ext), "ChannelId": "kf3-" + cid, "Context": "kzf-call",
                      "Exten": "s", "Priority": "1", "Timeout": "30000", "EarlyMedia": "false",
                      "CallerID": outbound(cfg, ext, to_mobile=True)[1] if ext in cfg.mobile_extensions else target,
                      "Async": "true",
                      "Variable": [f"__{name}={value}" for name, value in values.items()]}
        elif path == "transfers":
            if not isinstance(body["call_id"], str) or not isinstance(body["mode"], str):
                raise ControlError("invalid_request")
            call = self.calls.get(body["call_id"])
            mode = body["mode"]
            if not call or mode not in {"blind", "attended"} or mode not in self.actions(call, ext, actor):
                raise ControlError("call_conflict")
            uid, bridge, pair = self.own_leg(call, ext)
            channel = self.channels[uid]
            if plant.bridge_members(bridge) != pair or plant.variable(channel, "KF_TRANSFER_READY") != "1":
                raise ControlError("call_conflict")
            transfer_id = str(uuid4())
            values.update(KF3_CALL=call["call_id"], KF3_TRANSFER=transfer_id, KF3_MODE=mode)
            result.update(call_id=call["call_id"], transfer_id=transfer_id)
            fields = {"Channel": channel, "Context": "kzf-transfer", "Exten": number}
            action = "BlindTransfer" if mode == "blind" else "Atxfer"
        else:
            match = re.fullmatch(r"transfers/([a-f0-9-]{36})/(complete|cancel)", path)
            if not match or set(body) != BASE_KEYS:
                raise ControlError("invalid_request")
            call = next((c for c in self.calls.values() if (c["transfer"] or {}).get("transfer_id") == match[1]), None)
            if not call or call["transfer"]["owner"] != [identity, actor] or match[2] not in self.actions(call, ext, actor):
                raise ControlError("call_conflict")
            uid = call["transfer"]["source_uid"]
            channel = self.channels.get(uid)
            if not channel or station(channel) != ext:
                raise ControlError("call_conflict")
            if match[2] == "complete":
                active = self.own_leg(call, ext)
                if not active or active[0] != uid or plant.bridge_members(active[1]) != active[2]:
                    raise ControlError("call_conflict")
            result.update(call_id=call["call_id"], transfer_id=match[1])
            action = "CancelAtxfer" if match[2] == "cancel" else "PlayDTMF"
            fields = {"Channel": channel}
            if action == "PlayDTMF":
                code = plant.variable(channel, "FEATURE(atxfercomplete)")
                if not re.fullmatch(r"[0-9*#]{1,8}", code):
                    raise ControlError("call_conflict")
                fields["Receive"] = "true"
        # Write ahead of any irreversible AMI action. A lost ACK is never replayed.
        with self.journal.connect() as db:
            db.execute("INSERT INTO call_commands VALUES(?,?,?,?,?)",
                       (identity, request_id, actor, signature, json.dumps(result)))
        prior_transfer = call["transfer"]
        try:
            if path == "transfers":
                for participant in pair:
                    for key, value in values.items():
                        plant._action("Setvar", Channel=self.channels[participant], Variable="__" + key, Value=value)
                if plant.bridge_members(bridge) != pair:
                    raise Rejected("Gespräch inzwischen geändert")
                call["transfer"] = {"transfer_id": transfer_id, "mode": mode, "phase": "requested",
                                    "source_extension": ext, "owner": [identity, actor], "source_uid": uid,
                                    "target_type": kind, "target": target}
            if action == "PlayDTMF":
                for digit in code:
                    plant._action(action, Digit=digit, **fields)
            else:
                plant._action(action, **fields)
            result["state"] = "accepted"
            if path == "calls":
                self.calls[cid] = call
                self.relate(call, "kf3-" + cid)
                self.emit(call, "calling_employee")
            elif path == "transfers":
                self.emit(call, "transferred" if mode == "blind" else "consult_requested", uid)
            else:
                call["transfer"]["phase"] = "completing" if action == "PlayDTMF" else "cancelling"
                self.emit(call, call["transfer"]["phase"], uid)
        except Rejected:
            if path == "transfers":
                call["transfer"] = prior_transfer
            result.update(state="failed", reason="rejected")
        except (SourceError, OSError):
            result["state"] = "unknown"
            self.synced = 0
        with self.journal.connect() as db:
            db.execute("UPDATE call_commands SET response=? WHERE id=? AND identity=?",
                       (json.dumps(result), request_id, identity))
        return result

    def handle(self, method, path, query, body, identity, ext, actor, rev, *, preview=False):
        from .control_link import IDENTITY, phone_rights, view as link_view
        with (self.journal.locked() if method == "POST" else nullcontext()), self.lock:
            cfg = self.service.config
            if cfg.source.read_bytes() != self.config_bytes:
                raise ControlError("state_unavailable")
            key = identity.removeprefix(IDENTITY)
            current = self.service.links.read(cfg)["entries"].get(key)
            if not current or not current["enabled"]:
                raise ControlError("unauthenticated")
            if link_view(cfg, key, current)["revision"] != rev:
                raise ControlError("revision_conflict")
            rights = phone_rights(cfg, current)
            if (not actor or ext not in cfg.directory.phones or "read" not in rights
                    or not (current.get("directory_mode") or (preview and method == "GET" and path == "state"))):
                raise ControlError("client_forbidden")
            common = {"schema_version": 2, "pbx_id": cfg.control_api.pbx_id, "pbx_epoch": self.epoch,
                      "revision": rev}
            if method == "POST":
                if ("dial" if path == "calls" else "transfer") not in rights:
                    raise ControlError("client_forbidden")
                result = self.request(path, body, identity, ext, actor)
                return 202, {**common, "request": result}
            if method != "GET":
                raise ControlError("method_not_allowed")
            with self.journal.connect() as db:
                seq = db.execute("SELECT COALESCE(MAX(seq),0) FROM sqlite_sequence WHERE name='call_events'").fetchone()[0]
                common.update(event_seq=seq, available=bool(self.ready))
                if path in {"extensions", "state"}:
                    names = public_names(cfg)
                    active = bool(self.ready) and not preview
                    entries = [{"extension": number, "instance_id": instance(cfg, number),
                                "label": names[number], "state": self.state(number), "own_phone": number == ext,
                                "dial": number != ext and active and "dial" in rights,
                                "transfer_target": number != ext and active and "transfer" in rights,
                                "click_to_dial_source": number == ext and active and "dial" in rights}
                               for number in cfg.directory.phones]
                    result = {**common, "extensions": entries}
                    if path == "state":
                        result["calls"] = [self.view(call, ext, actor) for call in self.calls.values()
                                           if not preview and self.visible(call, ext, actor) and call["phase"] not in TERMINAL and (
                                               call["source_extension"] == ext or
                                               any(leg["extension"] == ext and leg["phase"] != "ended"
                                                   for leg in call["legs"].values()) or
                                               (call["transfer"] or {}).get("source_extension") == ext)]
                    if "transfer" not in rights:
                        for item in result.get("calls", []):
                            item["allowed_actions"] = []
                    return 200, result
                if path == "events":
                    after = query.get("after", ["0"])[0]
                    if (not re.fullmatch(r"\d{1,18}", after) or int(after) > seq or not self.ready
                            or query.get("pbx_epoch", [""])[0] != self.epoch):
                        raise ControlError("invalid_cursor")
                    rows = db.execute("SELECT seq,extensions,body FROM call_events WHERE epoch=? AND seq>? "
                                      "ORDER BY seq LIMIT 200", (self.epoch, int(after))).fetchall()
                    if int(after) and int(after) < seq and (not rows or rows[0][0] != int(after) + 1):
                        raise ControlError("invalid_cursor")
                    recipient = ext + "@" + instance(cfg, ext)
                    events = []
                    for n, extensions, row in rows:
                        if recipient not in json.loads(extensions):
                            continue
                        event = json.loads(row)
                        owner = event.pop("_owner", None)
                        if owner and owner[0] == ext and owner[1] != actor:
                            continue
                        events.append(dict(event, event_seq=n))
                    return 200, {**common, "event_seq": rows[-1][0] if rows else seq, "events": events}
                endpoint_name, _, identifier = path.partition("/")
                if not UUID.fullmatch(identifier):
                    raise ControlError("not_found")
                if endpoint_name == "requests":
                    record = db.execute("SELECT response FROM call_commands WHERE id=? AND identity=? AND client=?",
                                        (identifier, identity, actor)).fetchone()
                    if not record:
                        raise ControlError("request_not_found")
                    return 200, {**common, "request": json.loads(record[0])}
                if endpoint_name == "calls":
                    record = db.execute("SELECT body FROM call_state WHERE id=?", (identifier,)).fetchone()
                elif endpoint_name == "transfers":
                    record = db.execute("SELECT body FROM transfer_state WHERE id=?",
                                        (identifier,)).fetchone()
                else:
                    raise ControlError("not_found")
                if not record:
                    raise ControlError("unknown_call")
                saved = json.loads(record[0])
                if endpoint_name == "calls":
                    saved = self.calls.get(identifier, saved)
                view = self.view(saved, ext, actor)
                if "transfer" not in rights:
                    view["allowed_actions"] = []
                return 200, {**common, "call": view}

