"""Kienzlefon 3.0 extensions. Only trusted contexts can originate an outside call."""
from __future__ import annotations

import hashlib
import re
from dataclasses import replace

from .directory import outbound
from .dialing import decide_number, format_sip_target


def endpoint(config, extension):
    if extension in config.mobile_extensions:
        return f"Local/{extension}@kzf-phone/n"
    return f"PJSIP/{extension}"


def internal(config):
    return "".join(f"exten => {ext},1,Dial({endpoint(config, ext)},30)\n same => n,Hangup()\n"
                   for ext in config.directory.phones)


def telekom_id(did):
    return "+" + (did[2:] if did.startswith("00") else "49" + did[1:] if did.startswith("0") else did)


def registration(line, stable):
    from .asterisk import _registration
    from .config import SipLineConfig

    name = "kienzlefon-" + line.id
    item = SipLineConfig(True, line.did, line.user, line.password, line.domain, line.outbound_proxy,
                         line.expiration, line.outbound)
    item = replace(item, outbound_proxy=item.outbound_proxy.removesuffix(";lr"))
    text = _registration(name, f"kzf-in-{line.id}", item, stable)
    if line.domain == "tel.t-online.de":
        identity = telekom_id(line.did)
        text = text.replace(f"client_uri=sip:{line.user}@", f"client_uri=sip:{identity}@")
        text = text.replace(f"from_user={line.user}\n", f"from_user={identity}\n")
        text = text.replace("auth_type=userpass\n", "auth_type=userpass\nrealm=tel.t-online.de\n")
        if not line.password:
            digest = hashlib.md5(f"{line.user}:tel.t-online.de:".encode(), usedforsecurity=False).hexdigest()
            text = text.replace("auth_type=userpass\n", "auth_type=md5\n").replace("password=\n", f"md5_cred={digest}\n")
    return text


def patch_base(config, etc):
    """Remove superseded generated KFX stations and direct routes on every reload."""
    from .phone_callerid import render_names

    sip = etc / "pjsip-kfx-telefonie.conf"
    first = config.asterisk.first_queue_extension
    original = {str(n) for n in range(first, first + config.asterisk.queue_extension_count)}
    if sip.exists():
        def keep(match):
            return "" if match[1] in original else match[0]
        text = re.sub(r"(?ms)^\[(\d+)(?:-auth)?\]\s*\n.*?(?=^\[|\Z)", keep, sip.read_text())
        sip.write_text(text)
    path = etc / "pjsip.conf"
    path.write_text(render_names(path.read_text(), config.sip_names))
    path = etc / "extensions-kfx-telefonie.conf"
    text = re.sub(r"(?m)^exten => \d+,1,NoOp\(Interner Anruf zu Empfang \d+\)\n(?:[ \t]+same => .*\n)+",
                  "", path.read_text())
    text = re.sub(r"(?m)^ same => n\(accepted\),Goto\((?:kienzlefon-entry|kienzlefon-middleware-in|kzf-main),s,1\)$",
                  " same => n(accepted),Goto(kzf-main,s,1)", text, count=1)
    path.write_text(text)


PRIMARY_CAPACITY = "Gosub(kfx_external_capacity,primary-phone,1)"


def separate_capacity(config):
    return bool(config.directory and (
        any(line.own_channels for line in config.directory.lines.values())
        or (config.asterisk.main_outbound_endpoint == "kfx-phone-out-endpoint"
            and not config.asterisk.outbound_counts_capacity)
    ))


def capacity(config, trunk):
    if separate_capacity(config):
        return f"Gosub(kzf-line-capacity,{trunk},1)"
    return PRIMARY_CAPACITY


def capacity_routes(config):
    """Use the actual SIP endpoint for both directions, independently of the displayed number."""
    if not separate_capacity(config):
        return ""
    routes = ["[kzf-line-capacity]"]
    for line in config.directory.lines.values():
        reserve = PRIMARY_CAPACITY
        if line.own_channels:
            reserve = f"Gosub(kzf-reserve-line,s,1({line.id},{line.own_channels}))"
        routes.append(f"exten => {line.endpoint},1,{reserve}\n same => n,Return()")
    if config.asterisk.main_outbound_endpoint == "kfx-phone-out-endpoint":
        reserve = PRIMARY_CAPACITY if config.asterisk.outbound_counts_capacity else "Set(KFX_CAPACITY_OK=1)"
        routes.append(f"exten => kfx-phone-out-endpoint,1,{reserve}\n same => n,Return()")
    # GROUP membership belongs to this channel and expires on hangup. Keep the
    # check and reservation under one lock, including simultaneous queue calls.
    routes.append(r"""
[kzf-reserve-line]
exten => s,1,Set(KFX_CAPACITY_OK=0)
 same => n,GotoIf($["${GROUP(kzf_line_${ARG1})}"="active"]?reserved)
 same => n,Set(KF_LINE_LOCK=${LOCK(kzf_line_${ARG1})})
 same => n,GotoIf($["${KF_LINE_LOCK}"!="1"]?done)
 same => n,Set(KF_LINE_USED=${GROUP_COUNT(active@kzf_line_${ARG1})})
 same => n,GotoIf($["${KF_LINE_USED}"=""]?unlock)
 same => n,GotoIf($[${KF_LINE_USED}>=${ARG2}]?unlock)
 same => n,Set(GROUP(kzf_line_${ARG1})=active)
 same => n,Set(KFX_CAPACITY_OK=$["${GROUP(kzf_line_${ARG1})}"="active"])
 same => n(unlock),Set(KF_LINE_UNLOCK=${UNLOCK(kzf_line_${ARG1})})
 same => n(done),Return()
 same => n(reserved),Set(KFX_CAPACITY_OK=1)
 same => n,Return()
""")
    return "\n".join(routes)


def incoming(config):
    from .statistics import entry_statement
    destinations = {"entry": "kienzlefon-middleware-in" if config.middleware.enabled else "kienzlefon-entry",
                    "queue": "kfx-phone-queue", "priority": "kzf-priority", "red": "kienzlefon-specialist"}
    routes = []
    for line in config.directory.lines.values():
        if line.id == "main":
            header = "[kzf-main]\nexten => s,1,NoOp(Kienzlefon Haupteingang)"
        else:
            stat = entry_statement(config.statistics_pbx_id) if config.statistics_pbx_id else "NoOp(Kienzlefon Direktwahl)"
            header = f"""[kzf-in-{line.id}]
exten => _X.,1,Goto(s,1)
exten => _+X.,1,Goto(s,1)
exten => inbound-calls,1,Goto(s,1)
exten => s,1,{stat}\n same => n,{capacity(config, line.endpoint)}
 same => n,GotoIf($["${{KFX_CAPACITY_OK}}"="1"]?accepted)
 same => n,Hangup(17)
 same => n(accepted),NoOp(Eingang {line.id})"""
        if line.route != "entry":
            header += """
 same => n,AGI(/opt/kienzlefon/venv/bin/kienzlefon-callerid,--config,/etc/kienzlefon/kienzlefon.toml)
 same => n,Gosub(kienzlefon-lookup,s,1)"""
        if line.route == "extension":
            header += f"\n same => n,Dial({endpoint(config, line.extension)},30,tb(kzf-employee^s^1))\n same => n,Hangup()"
        else:
            if line.route == "red":
                header += "\n same => n,Answer()"
            header += f"\n same => n,Goto({destinations[line.route]},s,1)"
        routes.append(header)
    return "\n\n".join(routes) + "\n"


def render(config, features):
    if not config.directory:
        return ""
    # The persistent employee-facing Local half is the only proxy with transfer rights.
    # Neither the provider nor a caller can choose the number belonging to that proxy.
    phones = []
    for ext, phone in config.directory.phones.items():
        if phone.kind == "sip":
            phones.append(f"""exten => {ext},1,Dial(PJSIP/{ext},30)
 same => n,Hangup(${{HANGUPCAUSE}})""")
            continue
        trunk, sender = outbound(config, ext, to_mobile=True)
        target = format_sip_target(config.dial_rules, decide_number(config.dial_rules, phone.mobile), trunk)
        phones.append(f"""exten => {ext},1,Set(KF_LOCK=${{LOCK(kzf_{ext})}})
 same => n,GotoIf($["${{KF_LOCK}}"!="1"]?busy)
 same => n,GotoIf($[${{GROUP_COUNT({ext}@kzf_mobile)}}>0]?occupied)
 same => n,Set(GROUP(kzf_mobile)={ext})
 same => n,Set(CHANNEL(hangup_handler_push)=kzf-release,s,1({ext}))
 same => n,Set(DEVICE_STATE(Custom:kzf-{ext})=RINGING)
 same => n,Set(KF_UNLOCK=${{UNLOCK(kzf_{ext})}})
 same => n,{capacity(config, trunk)}
 same => n,GotoIf($["${{KFX_CAPACITY_OK}}"!="1"]?full)
 same => n,Set(CALLERID(all)={sender} <{sender}>)
 same => n,Set(__KF_LIVE_OUTBOUND=1)
 same => n,Dial(PJSIP/{target}@{trunk},30,IU(kzf-answered^{ext}))
 same => n,Hangup(${{HANGUPCAUSE}})
 same => n(occupied),Set(KF_UNLOCK=${{UNLOCK(kzf_{ext})}})
 same => n(busy),Hangup(17)
 same => n(full),Hangup(34)""")
    text = capacity_routes(config) + incoming(config) + "\n[kzf-phone]\n" + "\n".join(phones)
    text += r"""

[kzf-release]
exten => s,1,Set(DEVICE_STATE(Custom:kzf-${ARG1})=NOT_INUSE)
 same => n,Return()

[kzf-answered]
exten => s,1,Set(DEVICE_STATE(Custom:kzf-${ARG1})=INUSE)
 same => n,Return()

[kzf-priority]
exten => s,1,Answer()
 same => n,Set(QUEUE_PRIO=PRIORITY_VALUE)
 same => n,Goto(kfx-phone-queue,s,1)

[kzf-employee]
exten => s,1,Set(FEATUREMAP(atxfer)=ATTENDED_CODE)
 same => n,Set(FEATURE(atxferabort)=ABORT_CODE)
 same => n,Set(FEATURE(atxfercomplete)=COMPLETE_CODE)
 same => n,Set(FEATURE(inherit)=yes)
 same => n,Set(KF_TRANSFER_READY=1)
 same => n,Return()

[kzf-call]
exten => s,1,Gosub(kzf-employee,s,1)
 same => n,UserEvent(KF3Stage,CallRef: ${KF3_CALL},Phase: answered,Employee: ${KF3_SOURCE})
 same => n,Gosub(kzf-dial,s,1(${KF3_TYPE},${KF3_TARGET},30,T))
 same => n,Hangup()

[kzf-transfer]
exten => _X.,1,GotoIf($["${KF3_TARGET}"!="${EXTEN}" | "${KF3_TRANSFER}"=""]?deny)
 same => n,UserEvent(KF3Stage,CallRef: ${KF3_CALL},Phase: dialing_target,TransferRef: ${KF3_TRANSFER})
 same => n,Gosub(kzf-dial,s,1(${KF3_TYPE},${KF3_TARGET},30,))
 same => n,GotoIf($["${DIALSTATUS}"="ANSWER" | "${KF3_MODE}"!="blind"]?done)
 same => n,UserEvent(KF3Stage,CallRef: ${KF3_CALL},Phase: returning,TransferRef: ${KF3_TRANSFER})
 same => n,Gosub(kzf-dial,s,1(internal,${KF3_SOURCE},20,))
 same => n,GotoIf($["${DIALSTATUS}"="ANSWER"]?done)
 same => n,UserEvent(KF3Stage,CallRef: ${KF3_CALL},Phase: priority_queue,TransferRef: ${KF3_TRANSFER})
 same => n,Goto(kzf-priority,s,1)
 same => n(deny),Hangup(21)
 same => n(done),Hangup()

[kzf-dial]
exten => s,1,GotoIf($["${ARG1}"="internal"]?internal)
 same => n,Dial(Local/${ARG2}@kzf-out/n,${ARG3},${ARG4}I)
 same => n,Return()
 same => n(internal),Goto(kzf-station,${ARG2},1)

[kzf-out]
exten => _X.,1,OUTBOUND_CAPACITY
 same => n,GotoIf($["${KFX_CAPACITY_OK}"!="1"]?full)
 same => n,Set(KZF_DIAL_ALLOWED=0)
 same => n,Set(KZF_OUT_ENDPOINT=${KF3_TRUNK})
 same => n,Set(KZF_OUT_CALLERID=${KF3_CLI})
 same => n,AGI(/opt/kienzlefon/venv/bin/kienzlefon-wahlpruefung,--config,/etc/kienzlefon/kienzlefon.toml,--number,${EXTEN})
 same => n,GotoIf($["${KZF_DIAL_ALLOWED}"!="1"]?denied)
 same => n,Set(CALLERID(all)=${KZF_DIAL_CALLERID} <${KZF_DIAL_CALLERID}>)
 same => n,Set(__KF_LIVE_OUTBOUND=1)
 same => n,Dial(PJSIP/${KZF_SIP_TARGET}@${KZF_OUT_ENDPOINT},120,I)
 same => n,Hangup(${HANGUPCAUSE})
 same => n(full),Hangup(34)
 same => n(denied),Hangup(21)

[kzf-station]
"""
    for ext in config.directory.phones:
        text += f"exten => {ext},1,Dial({endpoint(config, ext)},${{ARG3}},${{ARG4}}tb(kzf-employee^s^1))\n same => n,Return()\n"
    return (text.replace("PRIORITY_VALUE", str(config.ivr.pharmacy_priority))
            .replace("OUTBOUND_CAPACITY", capacity(config, "${KF3_TRUNK}"))
            .replace("ATTENDED_CODE", features["atxfer"]).replace("ABORT_CODE", features["atxferabort"])
            .replace("COMPLETE_CODE", features["atxfercomplete"]))

