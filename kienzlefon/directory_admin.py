"""Privileged web worker. Publish validated directory, KFX and Asterisk changes together."""
from __future__ import annotations

import fcntl
import hashlib
import os
import re
from contextlib import contextmanager
from dataclasses import asdict, replace
from pathlib import Path

from .config import load_config
from .directory import ENV, change, load_env, render
from .control_transition import idle, limited, restrict_ami
from .phone_plan import telekom_id
from .spool import write_json_atomic
from .telephony_control import Journal, _change_policy
from .telephony_policy import Membership, policy_for
from .transfer_setup import _cli


def revision(config, env_path):
    digest = hashlib.sha256(config.source.read_bytes())
    if env_path.exists():
        digest.update(env_path.read_bytes())
    return digest.hexdigest()


def export(config, target, show_password, env_path=ENV):
    book = config.directory
    if not book:
        target.unlink(missing_ok=True)
        return
    phones = []
    for p in book.phones.values():
        data = asdict(p)
        data.pop("generation")
        if not show_password:
            data.pop("password")
        phones.append(data)
    lines = []
    for line in book.lines.values():
        data = asdict(line)
        del data["password"]
        lines.append(dict(data, main=line.id == "main"))
    write_json_atomic(target, dict(phones=phones, lines=lines,
                                  revision=revision(config, env_path)), mode=0o640)


def updated_policy(config, book):
    policy = policy_for(config)
    members = {ext: policy.members[ext] for ext in book.phones if ext in policy.members}
    for ext in book.phones.keys() - members.keys():
        members[ext] = {key: Membership(eligible=True, can_enable=True, can_disable=True)
                        for key in ("normal", "specialist")}
    updated = replace(policy, members=members)
    if not all(updated.defaults().values()):
        raise ValueError("Das letzte Standardmitglied von Normal oder ROT kann nicht gelöscht werden")
    return updated


def update_env(text, changes):
    for key, value in changes.items():
        quoted = '"' + re.sub(r'([\\$"`])', r'\\\1', str(value)) + '"'
        row = f"{key}={quoted}"
        text, count = re.subn(rf"^{key}=.*$", lambda _: row, text, flags=re.M)
        if not count:
            text = text.rstrip() + "\n" + row + "\n"
    return text


def kfx_changes(config, book, env):
    main = book.lines["main"]
    fields = {}
    original = config.directory.lines["main"]
    if replace(main, route=original.route, extension=original.extension, outbound=original.outbound) != original:
        keys = {"NUMBER": main.did, "USER": main.user, "PASSWORD": main.password,
                "DOMAIN": main.domain, "OUTBOUND_PROXY": main.outbound_proxy, "EXPIRATION": main.expiration}
        fields.update({"KFX_PHONE_IN_SIP_" + k: v for k, v in keys.items()})
        if env.get("KFX_PHONE_SEPARATE_OUTBOUND") != "y":
            fields.update({"KFX_PHONE_OUT_SIP_" + k: v for k, v in keys.items()})
        if env.get("KFX_PHONE_IN_PROVIDER") == "telekom":
            fields["KFX_PHONE_IN_PJSIP_CLIENT_URI"] = f"sip:{telekom_id(main.did)}@{main.domain}"
            fields["KFX_PHONE_IN_PJSIP_FROM_USER"] = telekom_id(main.did)
    for ext, phone in book.phones.items():
        key = f"KFX_PHONE_ENDPOINT_{ext}_PASSWORD"
        if key in env and phone.kind == "sip" and env[key] != phone.password:
            fields[key] = phone.password
    return fields


def edit_main(etc, old, new, env):
    """Edit only the managed provider blocks, preserving TLS, codecs and fax stanzas."""
    from .asterisk import _asterisk_value, _atomic_install
    from .phone_plan import registration

    path = etc / "pjsip-kfx-telefonie.conf"
    text = path.read_text()
    templates = registration(new, set()).replace("kienzlefon-main", "kfx-phone-in")
    if env.get("KFX_PHONE_IN_PROVIDER") == "manual" and new.user:
        raise ValueError("Manueller Anschluss braucht eine von Kienzlefax verwaltete SIP-Registrierung")
    for suffix in ("registration", "auth", "aor", "endpoint"):
        pattern = rf"(?ms)^\[kfx-phone-in-{suffix}\]\n(.*?)(?=^\[|\Z)"
        current = re.search(pattern, text)
        if not current:
            if not new.user:
                continue
            raise ValueError("SIP-Hauptleitung in Kienzlefax unvollständig")
        values = dict(re.findall(r"^(\w+)=(.*)$", re.search(pattern, templates)[1], re.M))
        original = dict(re.findall(r"^(\w+)=(.*)$", current[1], re.M))
        if suffix == "auth":
            fields = {"auth_type", "username", "password", "md5_cred", "realm"}
        elif suffix == "registration":
            fields = {"server_uri", "client_uri", "expiration", "contact_user", "outbound_proxy"}
            if old.domain == new.domain:
                values["server_uri"] = original["server_uri"]
            if old.did == new.did and new.user == old.user and old.domain == new.domain:
                for key in ("contact_user", "client_uri"):
                    values[key] = original[key]
            elif original.get("contact_user") == old.user:
                values["contact_user"] = _asterisk_value(new.user)
            elif new.domain == "tel.t-online.de":
                values["contact_user"] = telekom_id(new.did)
        elif suffix == "aor":
            fields = {"contact", "outbound_proxy"}
            if old.domain == new.domain:
                values["contact"] = original["contact"]
            if new.outbound_proxy:
                values["outbound_proxy"] = "sip:" + _asterisk_value(new.outbound_proxy.removeprefix("sip:").removesuffix(";lr") + ";lr")
        else:
            fields = {"from_user", "from_domain", "outbound_proxy"}
            if old.did == new.did and new.user == old.user:
                values["from_user"] = original.get("from_user", new.user)
        body = [row for row in current[1].splitlines() if row.partition("=")[0] not in fields]
        body.extend(f"{key}={values[key]}" for key in sorted(fields & values.keys()))
        text = text[:current.start(1)] + "\n".join(body).strip() + "\n\n" + text[current.end(1):]
    _atomic_install(path, text)
    if old.did != new.did:
        path = etc / "extensions.conf"
        def rewrite(match):
            prior = match[1]
            if prior == old.did:
                number = new.did
            elif prior.lstrip("+") == telekom_id(old.did).lstrip("+"):
                number = telekom_id(new.did) if prior.startswith("+") else telekom_id(new.did)[1:]
            elif prior == "0" + telekom_id(old.did)[3:]:
                number = "0" + telekom_id(new.did)[3:]
            else:
                return match[0]
            return f"exten => {number},1,Goto(kfx-phone-in,s,1)"
        _atomic_install(path, re.sub(r"(?m)^exten => (\+?\d+),1,Goto\(kfx-phone-in,s,1\)$", rewrite, path.read_text()))


@contextmanager
def env_transaction(path, changes):
    if not changes:
        yield
        return
    # The unit exposes only this one writable file in /etc. Keep the original inode.
    with path.open("r+b") as output:
        fcntl.flock(output, fcntl.LOCK_EX)
        before = output.read()
        def write(data):
            output.seek(0)
            output.write(data)
            output.truncate()
            output.flush()
            os.fsync(output.fileno())
        try:
            write(update_env(before.decode(), changes).encode())
            yield
        except BaseException:
            write(before)
            raise


def apply(worker, job, etc=Path("/etc/asterisk"), env_path=ENV):
    from .asterisk import install_asterisk_config
    from .control_api import STATE_DIR, read_ami
    from .telephony_ami import AsteriskPlant
    from .webadmin import _write_bytes_atomic

    journal = Journal(STATE_DIR)
    with journal.locked():
        source = worker.config_path
        config = load_config(source)
        if not config.directory:
            raise ValueError("Telefonieverzeichnis ist nicht eingerichtet")
        book = change(config.directory, job["action"], job)
        book.validate(config)
        policy = updated_policy(config, book)
        live = journal.load()
        if live:
            _change_policy(live, policy)
            if any(row["state"] in {"applying", "unknown"} for _, row in journal.pending()):
                raise ValueError("Die Rufgruppen werden gerade abgeglichen")
        changed = {k for k, p in config.directory.phones.items() if p != book.phones.get(k)}
        if changed:
            if config.control_api.enabled:
                plant = AsteriskPlant(read_ami(source.parent / "control-ami.json"))
                try:
                    plant.connect()
                    channels = [item["channel"] for item in plant.channels().values()]
                finally:
                    if plant.connection:
                        plant.connection.close()
            else:
                channels = [line.partition("!")[0] for line in _cli("core show channels concise").splitlines()]
            if any(re.match(r"^(?:PJSIP|Local)/(" + "|".join(changed) + r")(?:-|@)", name) for name in channels):
                raise ValueError("Die betroffene Nebenstelle ist noch im Gespräch oder klingelt")
        text = render(source.read_text(), book, policy)
        temporary = worker._temporary_config(text)
        try:
            updated = load_config(temporary)
            env = load_env(env_path)
            changes = kfx_changes(config, book, env)
            if (config.middleware.enabled and (config.mobile_extensions or updated.mobile_extensions or
                                              (source.parent / "t2med-pairing.json").exists())
                    and not limited(etc)):
                idle()
                restrict_ami(config, etc)
            protected = [source, *etc.glob("*.conf"), source.parent / "middleware-connection.toml"]
            original = {p: (p.read_bytes(), p.stat()) for p in protected if p.is_file()}
            with env_transaction(env_path, changes):
                applying = False
                try:
                    idle()
                    applying = True
                    old, new = config.directory.lines["main"], book.lines["main"]
                    if "KFX_PHONE_IN_SIP_NUMBER" in changes:
                        edit_main(etc, old, new, env)
                    install_asterisk_config(updated, etc)
                    worker._replace_config(temporary)
                    _cli("pjsip reload")
                    _cli("dialplan reload")
                    _cli("module reload app_queue.so")
                except BaseException:
                    if not applying:
                        raise
                    for path, (data, info) in original.items():
                        if not path.exists() or path.read_bytes() != data:
                            _write_bytes_atomic(path, data, info)
                    for command in ("pjsip reload", "dialplan reload", "module reload app_queue.so"):
                        try:
                            _cli(command)
                        except Exception:
                            pass
                    raise
        finally:
            temporary.unlink(missing_ok=True)

