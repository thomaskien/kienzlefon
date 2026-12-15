"""Local setup and AMI privacy safeguards for installations upgrading to Control v2."""
from __future__ import annotations

import re
from pathlib import Path

from .middleware import MANAGED, provision, read_connection
from .transfer_setup import _cli


def idle():
    response = _cli("core show channels count")
    for kind in ("channel", "call"):
        if re.findall(r"^\s*([0-9]+) active " + kind + r"s?\b", response, re.M | re.I) != ["0"]:
            raise ValueError("Die Anlage ist belegt oder ihr Zustand ist unbekannt.")


def limited(etc):
    path = etc / MANAGED
    if not path.is_file() or path.is_symlink():
        return False
    rules = [line.strip() for line in path.read_text().splitlines()
             if re.match(r"^\s*(read|write|eventfilter)\s*=", line, re.I)]
    return rules == ["read=user", "write=none", "eventfilter=^UserEvent: KienzlefonCall(Entered|Route|Ended)"]


def restore_ami():
    _cli("manager reload")


def restrict_ami(cfg, etc):
    from .middleware_setup import disconnect_previous, verify_listener
    from .middleware_dialplan import render_middleware
    from .asterisk import _atomic_install
    plan = etc / "extensions-kienzlefon.conf"
    lookup = render_middleware(cfg, statistics_only=False)
    previous = read_connection(cfg.source.parent)
    if not previous or not previous.get("enabled") or not previous.get("ami", {}).get("username"):
        raise ValueError("Bestehenden AMI-Zugang prüfen.")
    provision(cfg, etc, statistics_only=True)
    restore_ami()
    disconnect_previous(previous, etc)
    verify_listener(cfg.middleware)
    # Retire the now unanswered AMI lookup without regenerating foreign dialplan contexts.
    if plan.is_file() and "KienzlefonLookupRequest" in plan.read_text():
        text = plan.read_text()
        if text.count(lookup) != 1:
            raise ValueError("AMI-Namensauflösung konnte nicht eindeutig zugeordnet werden.")
        _atomic_install(plan, text.replace(lookup, render_middleware(cfg, statistics_only=True)))
        _cli("dialplan reload")


def prepare_control(source, middleware_dir=Path("/etc/kienzlefon-t2med"), *, unified=False):
    """Enable an existing local T2med link without changing the configured listener or ACL."""
    import tomllib
    from .migration import set_boolean, set_string
    from .t2med_counters import common_id, read_config
    data = tomllib.loads(source.read_text())
    if not unified and not data.get("middleware", {}).get("aktiv"):
        return
    control = data["control_api"]
    path = middleware_dir / "config.toml"
    remote = read_config(path if path.is_file() else middleware_dir / "config.json")
    identifier = common_id(data, remote)
    if not control.get("enabled"):
        if control.get("bind") not in {"127.0.0.1", "::1"}:
            raise ValueError("Die lokale Anlagensteuerung benötigt eine Loopback-Adresse.")
        set_boolean(source, "control_api", "enabled", True)
    for section in ("control_api", "anrufstatistik"):
        if not data[section].get("pbx_id"):
            set_string(source, section, "pbx_id", identifier)
