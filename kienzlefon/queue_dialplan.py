"""Reversible Queue entry/member wrappers; retain native priorities and ordering."""
from __future__ import annotations

import glob
import re
from pathlib import Path

from .config import AppConfig, validate_contact, CONTACT_FIELDS
from .queue_dispatch import member_interface
from .transfer_dialplan import _split_arguments
from .transfer_features import _INCLUDE, _SECTION, _include_argument, _strip_comment

BEGIN = "; kienzlefon queue cycle begin"
END = "; kienzlefon queue cycle end"
MEMBER_BEGIN = "; kienzlefon queue member begin"
MEMBER_END = "; kienzlefon queue member end"
RULE_NAME = "kienzlefon-progressive"
CONTACT_BEGIN = "; kienzlefon contact begin"
CONTACT_END = "; kienzlefon contact end"


def contact_enabled(ivr):
    return ivr.contact_mode == "callback" or ivr.callback_limit_enabled or ivr.callback_timeout_enabled


def contact_routes(ivr):
    if not contact_enabled(ivr):
        return ""
    # B runs on the calling channel after admission. Never hold the lock while waiting.
    return """
[kzf-callback-unlock]
exten => s,1,GotoIf($["${KZF_SLOT}"!="1"]?done)
 same => n,Set(KZF_RELEASE=${UNLOCK(kzf_queue_slot)})
 same => n,Set(KZF_SLOT=0)
 same => n(done),Return()

[kzf-callback]
exten => direct,1,Goto(start,1)
exten => full_queue,1,Goto(start,1)
exten => timeout,1,Goto(start,1)
exten => start,1,Set(KZF_CALLBACK_BYPASS=1)
 same => n,Set(AGISIGHUP=no)
 same => n,Set(AGIEXITONHANGUP=no)
 same => n,Answer()
 same => n,Set(KF_LIVE_STAGE=ivr)
 same => n,Set(EAGI_AUDIO_FORMAT=slin16)
 same => n,EAGI(/opt/kienzlefon/venv/bin/kienzlefon-agi,--config,/etc/kienzlefon/kienzlefon.toml,--phase,${KZF_REASON})
 same => n,GotoIf($["${AGISTATUS}"="FAILURE" | "${AGISTATUS}"="NOTFOUND"]?kfx-phone-queue,s,1)
 same => n,Hangup()
"""


def strip_contact(text):
    return re.sub(r"(?ms)^" + CONTACT_BEGIN + r"\n.*?^" + CONTACT_END + r"\n", "", text)


def prepare_contact(text, config, queues):
    ivr = config.ivr
    text = strip_contact(text)
    if not contact_enabled(ivr):
        return text
    context = re.search(r"(?ms)^\[kfx-phone-queue\]\n(exten => s,1,[^\n]+\n)(.*?)(?=^\[|\Z)", text)
    if not context or ivr.queue_context != "kfx-phone-queue,s,1":
        raise ValueError("Für die Rückrufaufnahme wird der reguläre Praxiseingang benötigt")
    if ivr.contact_mode == "queue" and ivr.callback_limit_enabled:
        section = re.search(r"(?ms)^\[" + re.escape(ivr.queue_name) + r"\]\n(.*?)(?=^\[|\Z)", queues)
        limits = re.findall(r"(?m)^\s*maxlen\s*=\s*(\d+)", section[1] if section else "")
        limits += re.findall(r"\$\{KFX_QUEUE_WAITING\}\s*>=\s*(\d+)", context[2])
        hard_limit = min((int(n) for n in limits if int(n)), default=None)
        if not hard_limit:
            raise ValueError("Technische Obergrenze der Praxiswarteschlange fehlt")
        validate_contact({k: getattr(ivr, k) for k in CONTACT_FIELDS}, hard_limit)
    lines = [CONTACT_BEGIN, " same => n,Set(KZF_WAIT=)", " same => n,Set(KZF_LIMIT=0)",
             ' same => n,GotoIf($["${KZF_CALLBACK_BYPASS}"="1" | ("${QUEUE_PRIO}"!="" & "${QUEUE_PRIO}"!="0")]?kzf_regular)']
    if ivr.contact_mode == "callback":
        lines += [" same => n,Set(KZF_REASON=direct)", " same => n,Goto(kzf-callback,direct,1)"]
    else:
        if ivr.callback_limit_enabled:
            lines += [" same => n,Set(KZF_REASON=full_queue)", f" same => n,Set(KZF_LIMIT={ivr.callback_limit})",
                      f" same => n,GotoIf($[${{QUEUE_WAITING_COUNT({ivr.queue_name})}}>={ivr.callback_limit}]?kzf-callback,full_queue,1)"]
        if ivr.callback_timeout_enabled:
            lines += [f" same => n,Set(KZF_WAIT={ivr.callback_timeout})"]
    lines += [" same => n(kzf_regular),NoOp(Kienzlefon Warteschlange)", CONTACT_END, ""]
    return text[:context.end(1)] + "\n".join(lines) + text[context.end(1):]


def contact_queue(args, ivr):
    # Serialize the second count and actual Queue entry, including simultaneous callers.
    before, after = [], []
    if ivr.contact_mode == "queue" and ivr.callback_limit_enabled:
        if len(args) < 2:
            args.append("")
        if "B(" in args[1]:
            raise ValueError("Die Praxiswarteschlange hat bereits einen B-Hook")
        args[1] += "B(kzf-callback-unlock^s^1)"
        before += [
            " same => n,GotoIf($[${KZF_LIMIT}=0]?kzf_enter)",
            " same => n,Set(KZF_SLOT=${LOCK(kzf_queue_slot)})",
            ' same => n,GotoIf($["${KZF_SLOT}"!="1"]?kzf-callback,full_queue,1)',
            f" same => n,GotoIf($[${{QUEUE_WAITING_COUNT({ivr.queue_name})}}<${{KZF_LIMIT}}]?kzf_enter)",
            " same => n,Gosub(kzf-callback-unlock,s,1)",
            " same => n,Goto(kzf-callback,full_queue,1)",
            " same => n(kzf_enter),NoOp(Kienzlefon Queue)",
        ]
        after += [" same => n,Gosub(kzf-callback-unlock,s,1)",
                  ' same => n,GotoIf($[${KZF_LIMIT}>0 & "${QUEUESTATUS}"="FULL"]?kzf-callback,full_queue,1)']
    if ivr.contact_mode == "queue" and ivr.callback_timeout_enabled:
        args.extend([""] * (5 - len(args)))
        if args[4]:
            raise ValueError("Die Praxiswarteschlange hat bereits eine eigene Zeitgrenze")
        args[4] = "${KZF_WAIT}"
        after += [' same => n,GotoIf($["${KZF_WAIT}"="" | "${QUEUESTATUS}"!="TIMEOUT"]?kzf_done)',
                  " same => n,Set(KZF_REASON=timeout)", " same => n,Goto(kzf-callback,timeout,1)",
                  " same => n(kzf_done),NoOp(Kienzlefon Queue beendet)"]
    return before, after


def validate_rules_include(etc: Path, planned: dict[str, str]) -> None:
    """Read the proposed include graph before publishing; names must be unique.

    Do not deduplicate visited files: two differently spelled includes of the
    same rule file create two Asterisk rule lists and must be rejected as well.
    """
    etc = etc.resolve()
    count = 0

    def local_path(path: Path) -> Path:
        # Generated includes target production /etc/asterisk; map them to the
        # caller's configuration directory for isolated installation planning.
        if path.is_relative_to("/etc/asterisk"):
            path = etc / path.relative_to("/etc/asterisk")
        return path.resolve()

    def read(path: Path, stack: tuple[Path, ...]) -> None:
        nonlocal count
        path = local_path(path)
        if path in stack or len(stack) >= 32:
            raise ValueError("Queue-Regeln: zyklische oder zu tiefe Includes")
        text = (planned[path.name] if path.parent == etc and path.name in planned
                else path.read_text(encoding="utf-8"))
        for raw in text.splitlines():
            line = _strip_comment(raw).strip()
            directive = _INCLUDE.fullmatch(line)
            if directive:
                kind = directive[1].lower()
                if kind == "exec":
                    raise ValueError("Queue-Regeln: #exec kann nicht sicher geprueft werden")
                argument = Path(_include_argument(directive[2]))
                pattern = local_path(argument if argument.is_absolute() else etc / argument)
                matches = {Path(item).resolve() for item in glob.glob(str(pattern))}
                matches.update(etc / name for name in planned if (etc / name).match(str(pattern)))
                if not matches and kind == "include":
                    raise ValueError(f"Queue-Regeln: Pflicht-Include fehlt: {argument}")
                for child in sorted(matches):
                    read(child, (*stack, path))
                continue
            if line.startswith("#"):
                raise ValueError("Queue-Regeln: unbekannte Praeprozessoranweisung")
            section = _SECTION.fullmatch(line)
            if section and section[1].strip().lower() == RULE_NAME:
                count += 1
                if path != etc / "queuerules-kienzlefon.conf" or section[2]:
                    raise ValueError(f"Queue-Regel {RULE_NAME} ist fremd belegt: {path}")
    read(etc / "queuerules.conf", ())
    if count != 1:
        raise ValueError(f"Queue-Regel {RULE_NAME} muss genau einmal eingebunden sein (gefunden: {count})")


def render_rules(config: AppConfig, timing: tuple[int, int]) -> str:
    # app_queue's head-caller path applies rules at elapsed > rule_time. Use the
    # second before the next cycle, otherwise a stage can be a full cycle late.
    cycle = sum(timing)
    rules = "\n".join(f"penaltychange => {index * cycle - 1},,,{index}"
                      for index in range(1, penalty_stages(config) + 1))
    return f"; Kienzlefon Rufzyklen\n[{RULE_NAME}]\n{rules}\n"


def penalty_stages(config: AppConfig) -> int:
    return 1000 if config.control_api.enabled else config.asterisk.queue_extension_count - 1


def unwrap(text: str, begin: str = BEGIN, end: str = END) -> str:
    return re.sub(re.escape(begin) + r"\n; original: ([^\n]*)\n.*?" + re.escape(end),
                  lambda match: match[1], text, flags=re.DOTALL)


def practice_timing(path: Path, queue: str) -> tuple[int, int]:
    text = path.read_text(encoding="utf-8") if path.is_file() else ""
    section = re.search(r"^\[" + re.escape(queue) + r"\]\n(.*?)(?=^\[|\Z)", text,
                        re.MULTILINE | re.DOTALL)
    body = section[1] if section else ""
    values = {}
    for key, default, lower, upper in (("timeout", 19, 2, 600), ("retry", 1, 1, 60)):
        found = re.findall(r"^\s*" + key + r"\s*=\s*([^;\n]+)", body, re.MULTILINE)
        value = int(found[-1].strip()) if found else default
        if not lower <= value <= upper:
            raise ValueError(f"Queue {queue}: {key} muss zwischen {lower} und {upper} liegen")
        values[key] = value
    return values["timeout"], values["retry"]


def decorate_entries(text: str, config: AppConfig, timing: tuple[int, int] = (19, 1)) -> str:
    text = unwrap(text)
    output = []
    context = ""
    for line in text.splitlines():
        if line.startswith("["):
            context = line.strip()
        match = re.fullmatch(
            r"(\s*(?:exten\s*=>\s*[^,]+,[^,]+,|same\s*=>\s*[^,]+,))"
            r"Queue\((.*)\)(\s*(?:;.*)?)", line,
        )
        if not match:
            output.append(line)
            continue
        args = _split_arguments(match[2])
        queue = args[0]
        if queue not in {config.ivr.queue_name, config.special_queue.name}:
            output.append(line)
            continue
        ring, retry = timing if queue == config.ivr.queue_name else (19, 1)
        output.extend((BEGIN, "; original: " + line))
        prefix = match[1]
        if config.control_api.enabled:
            output.append(prefix + "Gosub(kienzlefon-control-ready,s,1)")
            prefix = " same => n,"
        before, after = (contact_queue(args, config.ivr) if context == "[kfx-phone-queue]"
                         and queue == config.ivr.queue_name else ([], []))
        output.extend((prefix + "AGI(/opt/kienzlefon/venv/bin/kienzlefon-queue-dispatch,"
                       f"enter,--config,/etc/kienzlefon/kienzlefon.toml,--queue,{queue},"
                       f"--ring,{ring},--retry,{retry})", *before, f" same => n,Queue({','.join(args)}){match[3]}", *after, END))
    return "\n".join(output) + ("\n" if text.endswith("\n") else "")


def decorate_members(text: str, config: AppConfig) -> str:
    text = unwrap(text, MEMBER_BEGIN, MEMBER_END)
    section = re.search(r"^\[" + re.escape(config.ivr.queue_name)
                        + r"\]\n(?P<body>.*?)(?=^\[|\Z)", text, re.MULTILINE | re.DOTALL)
    if section is None:
        raise ValueError("Praxisqueue fuer Rufzyklen fehlt")
    first = config.asterisk.first_queue_extension
    allowed = {str(n) for n in range(first, first + config.asterisk.queue_extension_count)}
    output = []
    seen = set()
    for line in section["body"].splitlines():
        match = re.fullmatch(r"\s*member\s*=>\s*([^;]*?)(\s*(?:;.*)?)", line)
        if match is None:
            output.append(line)
            continue
        fields = [field.strip() for field in match[1].split(",")]
        if not fields[0].startswith("PJSIP/") or fields[0][6:] not in allowed:
            raise ValueError("Praxisqueue hat ein unbekanntes Mitglied; Rufzyklen nicht installiert")
        extension = fields[0][6:]
        if extension in seen:
            raise ValueError("Praxisqueue enthaelt ein Telefon mehrfach")
        while len(fields) < 5:
            fields.append("")
        fields[1] = str(int(extension) - first)
        # The real phone's state prevents both normal and red queues from
        # attempting an employee already in a call. Keep the original complete
        # line in its marker for review; these are the managed phone settings.
        fields[3] = fields[0]
        fields[4] = "no"
        fields[0] = member_interface(extension)
        managed = "; Mitgliedschaft verwaltet durch Kienzlefon Control API" if config.control_api.enabled else (
            "member => " + ",".join(fields) + match[2])
        output.extend((MEMBER_BEGIN, "; original: " + line, managed, MEMBER_END))
        seen.add(extension)
    if seen != allowed:
        raise ValueError("Praxisqueue hat nicht alle konfigurierten Telefon-Mitglieder")
    if config.directory and not config.control_api.enabled:
        from .telephony_policy import policy_for
        from .telephony_ami import state_interface
        policy = policy_for(config)
        for index, row in enumerate(output):
            if row.startswith("member => "):
                output[index] = "; Mitgliedschaft laut Telefonieverzeichnis"
        # Put the current defaults in one existing reversible marker.
        entries = [f"member => {member_interface(ext)},{policy.members[ext]['normal'].penalty},"
                   f"Telefon {ext},{state_interface(config, ext)},no"
                   for ext in sorted(policy.defaults()["normal"])]
        insert_at = output.index(MEMBER_END)
        output[insert_at:insert_at] = entries
    body = "\n".join(output) + "\n"
    return text[:section.start("body")] + body + text[section.end("body"):]
