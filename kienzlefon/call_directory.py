"""Logical phone directory and non-secret revision identifiers for Control v2."""
from __future__ import annotations

import hashlib
import json
import re

from .middleware import telephone_extensions


def digest(value):
    return hashlib.sha256(json.dumps(value, separators=(",", ":"), sort_keys=True).encode()).hexdigest()


def instance(cfg, ext):
    phone = cfg.directory.phones.get(ext)
    if not phone:
        return None
    return digest([cfg.control_api.pbx_id, ext, phone.generation or "existing"])


def public_names(config):
    names = telephone_extensions(config)
    # A pasted private target must not become a public display label.
    from .config import did_variants
    private = {number for p in config.directory.phones.values() if p.mobile
               for number in did_variants(p.mobile, config.dial_rules.area_code) if len(number) >= 6}
    return {ext: (ext if any(number in re.sub(r"\D", "", label) for number in private) else label)
            for ext, label in names.items()}


def revision(config):
    # No target number, SIP password, call or event is part of this identifier.
    return digest([config.control_api.pbx_id, public_names(config),
                   {n: [p.kind, p.generation] for n, p in config.directory.phones.items()},
                   config.middleware.enabled, config.middleware.click_to_dial])


def private_json(path):
    from .control_api import no_duplicates, private_read
    return json.loads(private_read(path, 512 * 1024), object_pairs_hook=no_duplicates)


def directory(api, names, rev, *, phones=False):
    cfg = api.service.config
    available = bool(api.ready)
    rows = []
    for ext, label in sorted(names.items()):
        if phones and ext not in cfg.directory.phones:
            continue
        state = api.state(ext) if available else "unknown"
        if state == "dialing":
            state = "busy"
        if state not in {"idle", "busy", "ringing", "offline", "unknown"}:
            state = "unknown"
        number = {"extension": ext, "instance_id": instance(cfg, ext)} if phones else {"id": ext}
        rows.append({**number, "label": label, "state": state})
    return {"schema_version": 2, "pbx_id": cfg.control_api.pbx_id, "pbx_epoch": api.epoch,
            "revision": rev, "available": available, "extensions": rows}
