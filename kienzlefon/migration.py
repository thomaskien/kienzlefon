# kienzlefon
# Version: 2.4.0
# Changelog:
# - 2.4.0: Fehlende Ansagenmodi konservativ aus der Vorlage ergaenzt.
# - 2.3.2: Obsolete Hauptserver-Assistentenansage aus bestehenden Konfigurationen entfernt.
# - 2.3: Fehlende AI-Assistentenansage konservativ aus der Vorlage ergaenzt.
# - 2.0: Fehlende Qwen3-TTS-Optionen konservativ aus der Vorlage ergaenzt.
# - 1.9: Fehlende Demo-Anonymisierung ergaenzt und boolesche Werte sicher aktualisiert.
# - 1.8.2: Freigegebene Notruf- und Fallback-Standardtexte konservativ aktualisiert.
# - 1.8: Fehlenden Telepraxis-Demomodus konservativ aus der Vorlage ergaenzt.
# - 1.7: Fehlende Rottelefon- und Sonderqueue-Werte konservativ ergaenzt.
# - 1.6: Altes Whisper-Modell konservativ in die getrennte Modellwahl migriert.
# - 1.6: Einzelwertaktualisierung auf genau eine TOML-Zeile begrenzt.
# - 1.5: Standardtext der 16-kHz-Aufnahme konservativ aktualisiert.
# - 1.4: PIN- und alte Administrationsschluessel konservativ aus 1.3 entfernt.
# - 1.3: Fehlende 1.3-TOML-Eintraege ohne Ueberschreiben bestehender Werte ergaenzt.

from __future__ import annotations

import json
import os
import re
import tomllib
from pathlib import Path

REMOVED_KEYS = {
    "whisper": {"modell"},
    "ansagen_ivr": {"pin", "pin_versuche"},
    "ansagen": {
        "ai_assistant_intro",
        "admin_pin",
        "admin_pin_failed",
        "admin_override_menu",
        "admin_override_keep",
        "admin_override_block",
        "admin_override_disabled",
        "admin_override_status_disabled",
        "admin_override_status_keep",
        "admin_override_status_block",
    },
}

OLD_PROMPT_DEFAULTS = {
    "emergency": "Bei lebensbedrohlichen Notf\u00e4llen w\u00e4hlen Sie bitte sofort die 112.",
    "urgent_help": (
        "Bei dringenden Beschwerden au\u00dferhalb unserer Sprechzeiten wenden Sie sich bitte "
        "an den \u00e4rztlichen Bereitschaftsdienst unter 116117."
    ),
    "no_selection_closed": (
        "Bitte sagen Sie Vorname, Nachname und Geburtsdatum und sagen Sie uns, worum es geht. "
        "Wir k\u00f6nnen Sie auch zur\u00fcckrufen. Bitte nennen Sie uns gegebenenfalls eine "
        "R\u00fcckrufnummer. Danach einfach auflegen."
    ),
    "personal_data_fallback": (
        "Ihre Personalangaben konnten nicht vollst\u00e4ndig aufgenommen werden. Bitte sagen Sie "
        "nun in einer zusammenh\u00e4ngenden Nachricht Vorname, Nachname und Geburtsdatum und "
        "sagen Sie uns, worum es geht. Bitte nennen Sie uns gegebenenfalls eine R\u00fcckrufnummer. "
        "Danach einfach auflegen."
    ),
    "admin_main": (
        "F\u00fcr die Ansagenverwaltung dr\u00fccken Sie 1. F\u00fcr die Override-Steuerung "
        "dr\u00fccken Sie 2. Zum Beenden dr\u00fccken Sie 0."
    ),
    "admin_prompt_select": (
        "Bitte geben Sie die Nummer des Ansagebausteins ein und best\u00e4tigen Sie mit der "
        "Raute-Taste."
    ),
    "admin_prompt_actions": (
        "Zum Aufnehmen dr\u00fccken Sie 1. Zum Anh\u00f6ren der neuen Aufnahme dr\u00fccken Sie 2. "
        "Zum Aktivieren dr\u00fccken Sie 3. F\u00fcr die computergenerierte Ansage dr\u00fccken Sie "
        "4. Zur\u00fcck mit 0."
    ),
    "admin_record": (
        "Die Aufnahme startet jetzt sofort. Beenden Sie mit einer Taste oder durch Stille.",
        "Sprechen Sie nach dem Ende dieser Ansage. Die Aufnahme beginnt sofort und ohne "
        "Signalton. Beenden Sie die Aufnahme mit einer beliebigen Taste oder durch eine "
        "l\u00e4ngere Sprechpause.",
    ),
    "admin_record_ready": (
        "Die Aufnahme wurde gespeichert und kann jetzt angeh\u00f6rt oder aktiviert werden."
    ),
    "admin_activated": "Die aufgenommene Ansage ist jetzt aktiv.",
    "admin_generated": "Die computergenerierte Ansage ist jetzt aktiv.",
    "admin_invalid": "Diese Eingabe ist nicht verf\u00fcgbar.",
    "webadmin_record_actions": (
        "Sie h\u00f6ren jetzt Ihre Aufnahme. Dr\u00fccken Sie 1 zum \u00dcbernehmen, 2 zum "
        "erneuten Aufnehmen oder 3 zum Verwerfen."
    ),
}


def _discard_phone_assignments(text: str) -> str:
    """Strip obsolete generated fields only when all other TOML values are unchanged."""
    expected = tomllib.loads(text)
    phones = expected.get("telefonie", {}).get("phones", [])
    policy = expected.get("routing_policy", {})
    if not (any("client_ids" in phone for phone in phones) or {"workplace_ids", "workplace_mode"} & policy.keys()):
        return text
    for phone in phones:
        phone.pop("client_ids", None)
    limit = None
    if {"workplace_ids", "workplace_mode"} & policy.keys():
        from .telephony_policy import RoutingPolicy
        limit = RoutingPolicy.parse(policy).routing_allowlist
        policy.pop("workplace_ids", None)
        policy.pop("workplace_mode", None)
        if limit is not None:
            policy["routing_allowlist"] = list(limit)
    result = []
    section = None
    for line in text.splitlines(keepends=True):
        if line.lstrip().startswith("["):
            section = line.partition("#")[0].strip()
        if section == "[[telefonie.phones]]" and re.match(r"^\s*client_ids\s*=", line):
            continue
        if section == "[routing_policy]" and re.match(r"^\s*workplace_(mode|ids)\s*=", line):
            continue
        result.append(line)
        if section == "[routing_policy]" and line.strip().startswith("[") and limit is not None:
            result.append("routing_allowlist = " + json.dumps(policy["routing_allowlist"]) + "\n")
    cleaned = "".join(result)
    # Nonstandard layouts retain their formatting. The runtime ignores old fields.
    try:
        return cleaned if tomllib.loads(cleaned) == expected else text
    except tomllib.TOMLDecodeError:
        return text


def migrate_config(target: Path, template: Path, *, preserve: bool = False) -> bool:
    text = target.read_text(encoding="utf-8")
    template_text = template.read_text(encoding="utf-8")
    updated = _discard_phone_assignments(_migrate_legacy_whisper_model(text))
    # Also on modular updates, advance only the unchanged 3.1 standard announcement.
    closed = tomllib.loads(template_text).get("ansagen", {}).get("no_selection_closed", "")
    prefix = "Ich werde jetzt eine Nachricht für die Praxis aufnehmen. "
    if closed.startswith(prefix) and tomllib.loads(updated).get("ansagen", {}).get("no_selection_closed") == closed[len(prefix):]:
        updated = re.sub(r"^no_selection_closed\s*=.*$", lambda _: "no_selection_closed = " +
                         json.dumps(closed, ensure_ascii=False), updated, count=1, flags=re.M)
    if not preserve:
        updated = _replace_old_defaults(updated, template_text)
        updated = _migrate_queue_position_prompts(updated, template_text, target.parent)
        for section, keys in REMOVED_KEYS.items():
            updated = _remove_keys(updated, section, keys)
    current = tomllib.loads(updated)
    for section, body in _sections(template_text):
        existing = current.get(section, {})
        current_match = re.search(
            rf"^\[{re.escape(section)}\]\n(?P<body>.*?)(?=^\[|\Z)", updated, re.M | re.S
        )
        if current_match is None:
            if isinstance(existing, dict):
                body = "\n".join(line for line in body.splitlines() if _key(line) not in existing)
            updated = updated.rstrip() + f"\n\n[{section}]\n{body.rstrip()}\n"
            continue
        missing = [line for line in body.splitlines() if _key(line) not in existing]
        missing = [line for line in missing if _key(line) is not None]
        if section == "wartemusik" and existing.get("installiert") is False:
            # A partial older configuration must not become musik + installiert=false.
            missing = ['modus = "klingelzeichen"' if _key(line) == "modus" else line
                       for line in missing]
        if missing:
            insertion = current_match.end("body")
            updated = updated[:insertion].rstrip() + "\n" + "\n".join(missing) + "\n\n" + updated[insertion:].lstrip("\n")
    if updated == text:
        return False
    tomllib.loads(updated)
    temporary = target.with_name(f".{target.name}.tmp.{os.getpid()}")
    try:
        temporary.write_text(updated, encoding="utf-8")
        os.chmod(temporary, target.stat().st_mode & 0o777)
        os.replace(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)
    return True


def _migrate_queue_position_prompts(text: str, template_text: str, base: Path) -> str:
    """Ersetzt nur das unveraenderte TTS-Paar, niemals halbe Saetze/Aufnahmen."""
    legacy = {"queue_thereare", "queue_callswaiting"}
    current = tomllib.loads(text)
    prompts = current.get("ansagen", {})
    if not (
        re.fullmatch(r"vor\s+ihnen\s+warten(?:\s+noch)?[.:]?",
                     str(prompts.get("queue_thereare", "")).strip(), re.I)
        and re.fullmatch(r"anrufe[.]?", str(prompts.get("queue_callswaiting", "")).strip(), re.I)
    ):
        return text
    sources = current.get("ansagen_quellen", {})
    upload_value = current.get("tts", {}).get("uploadverzeichnis")
    upload = Path(upload_value).expanduser() if upload_value else None
    if upload is not None and not upload.is_absolute():
        upload = base / upload
    for key in legacy:
        source = sources.get(key)
        if source == "manuell" or (
            source != "tts" and upload is not None
            and any((upload / f"{key}.{suffix}").is_file() for suffix in ("wav16", "wav"))
        ):
            return text
    replacements = tomllib.loads(template_text).get("ansagen", {})
    if not legacy <= replacements.keys():
        return text
    section = re.search(r"^\[ansagen\]\n(?P<body>.*?)(?=^\[|\Z)", text, re.M | re.S)
    if section is None:
        return text
    body = section["body"]
    for key in legacy:
        body = re.sub(
            rf"^{key}\s*=.*$",
            lambda _match: f"{key} = {json.dumps(replacements[key], ensure_ascii=False)}",
            body, count=1, flags=re.M,
        )
    return text[:section.start("body")] + body + text[section.end("body"):]


def _migrate_legacy_whisper_model(text: str) -> str:
    whisper = tomllib.loads(text).get("whisper", {})
    legacy_model = whisper.get("modell")
    if legacy_model is None or "modell_standard" in whisper:
        return text
    match = re.search(
        r"(^\[whisper\]\n(?:(?!^\[).)*?^modell\s*=\s*)(?P<value>[^\n]+)$",
        text,
        re.M | re.S,
    )
    if match is None:
        raise ValueError("Altes TOML-Feld [whisper].modell konnte nicht migriert werden")
    insertion = match.end()
    return text[:insertion] + f"\nmodell_standard = {match['value'].strip()}" + text[insertion:]


def set_string(target: Path, section: str, key: str, value: str) -> None:
    text = target.read_text(encoding="utf-8")
    escaped = value.replace("\\", "\\\\").replace('"', '\\"')
    pattern = re.compile(
        rf"(^\[{re.escape(section)}\]\n(?:(?!^\[).)*?^{re.escape(key)}\s*=\s*)[^\n]*$",
        re.M | re.S,
    )
    updated, count = pattern.subn(rf'\g<1>"{escaped}"', text, count=1)
    if count != 1:
        raise ValueError(f"TOML-Feld fehlt nach Migration: [{section}].{key}")
    temporary = target.with_name(f".{target.name}.tmp.{os.getpid()}")
    try:
        temporary.write_text(updated, encoding="utf-8")
        os.chmod(temporary, target.stat().st_mode & 0o777)
        os.replace(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)


def set_boolean(target: Path, section: str, key: str, value: bool) -> None:
    text = target.read_text(encoding="utf-8")
    pattern = re.compile(
        rf"(^\[{re.escape(section)}\]\n(?:(?!^\[).)*?^{re.escape(key)}\s*=\s*)[^\n]*$",
        re.M | re.S,
    )
    literal = "true" if value else "false"
    updated, count = pattern.subn(rf"\g<1>{literal}", text, count=1)
    if count != 1:
        raise ValueError(f"TOML-Feld fehlt nach Migration: [{section}].{key}")
    temporary = target.with_name(f".{target.name}.tmp.{os.getpid()}")
    try:
        temporary.write_text(updated, encoding="utf-8")
        os.chmod(temporary, target.stat().st_mode & 0o777)
        os.replace(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)


def set_provider_target_defaults(target: Path, endpoints: list[str]) -> None:
    if not endpoints:
        return
    text = target.read_text(encoding="utf-8")
    values = tomllib.loads(text)["wahlregeln"].get("sip_zielformate", {})
    missing = sorted(set(endpoints) - values.keys())
    if not missing:
        return
    if not all(re.fullmatch(r"[A-Za-z0-9_-]+", endpoint) for endpoint in missing):
        raise ValueError("Ungueltiger SIP-Endpunkt")
    additions = "".join(f'{json.dumps(endpoint)} = "national"\n' for endpoint in missing)
    header = re.search(r"^\[wahlregeln\.sip_zielformate\]\s*\n", text, re.M)
    if header:
        updated = text[:header.end()] + additions + text[header.end():]
    else:
        values = {**values, **dict.fromkeys(missing, "national")}
        literal = "{ " + ", ".join(
            f"{json.dumps(endpoint)} = {json.dumps(value)}" for endpoint, value in values.items()
        ) + " }"
        pattern = r"(^\[wahlregeln\]\n(?:(?!^\[).)*?^sip_zielformate\s*=\s*)[^\n]*$"
        updated, count = re.subn(pattern, lambda match: match[1] + literal, text,
                                 count=1, flags=re.M | re.S)
        if count != 1:
            raise ValueError("SIP-Zielformate nach Migration nicht gefunden")
    tomllib.loads(updated)
    temporary = target.with_name(f".{target.name}.tmp.{os.getpid()}")
    try:
        temporary.write_text(updated, encoding="utf-8")
        os.chmod(temporary, target.stat().st_mode & 0o777)
        os.replace(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)


def _sections(text: str) -> list[tuple[str, str]]:
    matches = list(re.finditer(r"^\[([^]]+)\]\n", text, re.M))
    return [
        (match[1], text[match.end() : matches[index + 1].start() if index + 1 < len(matches) else len(text)])
        for index, match in enumerate(matches)
    ]


def _key(line: str) -> str | None:
    match = re.match(r"^([A-Za-z0-9_]+)\s*=", line)
    return match[1] if match else None


def _remove_keys(text: str, section: str, keys: set[str]) -> str:
    lines = text.splitlines()
    in_section = False
    kept: list[str] = []
    for line in lines:
        if line == f"[{section}]":
            in_section = True
        elif line.startswith("["):
            in_section = False
        key = _key(line) if in_section else None
        if key not in keys:
            kept.append(line)
    return "\n".join(kept) + "\n"


def _replace_old_defaults(text: str, template_text: str) -> str:
    current = tomllib.loads(text).get("ansagen", {})
    replacement = tomllib.loads(template_text).get("ansagen", {})
    updated = text
    for key, old_value in OLD_PROMPT_DEFAULTS.items():
        old_values = old_value if isinstance(old_value, tuple) else (old_value,)
        if current.get(key) not in old_values:
            continue
        pattern = re.compile(rf"^{re.escape(key)}\s*=.*$", re.M)
        updated, count = pattern.subn(
            f"{key} = {json.dumps(replacement[key], ensure_ascii=False)}", updated, count=1
        )
        if count != 1:
            raise ValueError(f"TOML-Ansage fehlt waehrend Migration: {key}")
    return updated
