"""Anlageninterne Teilnehmer und Eingänge. Keine Providerdaten im Control-Export."""
from __future__ import annotations

import json
import re
import secrets
import tomllib
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path

ENV = Path("/etc/kienzlefax-installer.env")
ROUTES = {"entry": "Normaler Eingang", "queue": "Warteschlange",
          "priority": "Warteschlange mit hoher Priorität", "red": "ROT", "extension": "Nebenstelle"}


@dataclass(frozen=True)
class Phone:
    extension: str
    label: str
    kind: str = "sip"
    password: str = field(default="", repr=False)
    mobile: str = field(default="", repr=False)
    caller_id: str = ""
    generation: str = ""
    mobile_caller_id: str = ""


@dataclass(frozen=True)
class Line:
    id: str
    did: str
    user: str
    domain: str
    password: str = field(repr=False)
    outbound_proxy: str = ""
    expiration: int = 300
    route: str = "entry"
    extension: str = ""
    outbound: bool = False
    own_channels: int = 0  # Zero shares the primary connection's capacity.

    @property
    def endpoint(self):
        if self.id == "main":
            return "kfx-phone-in-endpoint"
        return f"kienzlefon-{self.id}-endpoint"


@dataclass(frozen=True)
class Directory:
    phones: dict[str, Phone]
    lines: dict[str, Line]
    fax: str = ""
    cidr: str = ""

    @property
    def external(self):
        return {key for key, phone in self.phones.items() if phone.kind == "external"}

    def validate(self, config):
        from .config import did_variants
        from .dialing import decide_number

        if self.cidr:
            import ipaddress
            ipaddress.ip_network(self.cidr, strict=False)
        occupied = did_variants(self.fax, config.dial_rules.area_code)
        for key, line in self.lines.items():
            if not re.fullmatch(r"main|direct-queue|direct-red|did-[0-9a-f]{12}", key):
                raise ValueError("Ungültige Leitungskennung")
            if not re.fullmatch(r"[0-9]{3,32}", line.did):
                raise ValueError("Ungültige Eingangsrufnummer")
            variants = did_variants(line.did, config.dial_rules.area_code)
            if variants & occupied:
                raise ValueError("Rufnummer ist bereits vergeben")
            occupied.update(variants)
            if line.route not in ROUTES or (line.route == "extension" and line.extension not in self.phones):
                raise ValueError("Ein Eingang verweist auf ein fehlendes Ziel")
            if line.route != "extension" and line.extension:
                raise ValueError("Nebenstelle nur bei Direktwahl angeben")
            if type(line.outbound) is not bool or type(line.expiration) is not int or not 1 <= line.expiration <= 86400:
                raise ValueError("Ungültige Leitungsoptionen")
            if type(line.own_channels) is not int or not 0 <= line.own_channels < 2**31:
                raise ValueError("Die Anzahl eigener Sprachkanäle muss eine ganze Zahl ab 0 sein")
            if key == "main" and line.own_channels:
                raise ValueError("Eigene Sprachkanäle sind nur für Zusatzleitungen zulässig")
            if key == "main" and not line.domain and not line.user:
                continue  # Extern gepflegter Trunk ohne lokale Registrierung.
            if (not re.fullmatch(r"[+a-zA-Z0-9_.@-]{1,180}", line.user)
                    or not re.fullmatch(r"[A-Za-z0-9.:-]{1,255}", line.domain)
                    or not re.fullmatch(r"(?:sip:)?[a-zA-Z0-9.:\-]*(?:;lr)?(?:;transport=(?:tls|tcp|udp))?", line.outbound_proxy)
                    or (not line.password and not (line.domain == "tel.t-online.de" and line.user == "anonymous@t-online.de"))
                    or (line.password and not line.password.isprintable())):
                raise ValueError("Ungültige oder unvollständige SIP-Zugangsdaten")
            if line.domain == "tel.t-online.de" and not re.fullmatch(r"(?:0049|49|0)[1-9]\d+", line.did):
                raise ValueError("Telekom benötigt eine deutsche Rufnummer mit Vorwahl")
        mobiles = set()
        for ext, phone in self.phones.items():
            if not isinstance(phone.generation, str) or not re.fullmatch(r"(?:[a-f0-9]{32})?", phone.generation):
                raise ValueError("Ungültiger Nebenstellenstand")
            if (not re.fullmatch(r"[1-9][0-9]{1,5}", ext) or ext in {"110", "112", "116117", "777"}
                    or ext == config.announcement_ivr.extension or ext in config.ai_integration.extensions
                    or ext in {str(n) for n in range(8800, 8810)}):
                raise ValueError("Ungültige oder reservierte Nebenstellennummer")
            if not phone.label.strip() or not phone.label.isprintable() or len(phone.label.encode()) > 79:
                raise ValueError("Gerätename fehlt oder ist zu lang")
            if phone.kind == "external":
                decision = decide_number(config.dial_rules, phone.mobile)
                if (not re.fullmatch(r"\+?[0-9]{6,32}", phone.mobile) or not decision.allowed
                        or decision.normalized in mobiles or phone.password
                        or did_variants(phone.mobile, config.dial_rules.area_code) & occupied):
                    raise ValueError("Mobilziel gesperrt, bereits belegt oder eigene Rufnummer")
                mobiles.add(decision.normalized)
            elif (phone.kind != "sip" or phone.mobile or phone.mobile_caller_id != ""
                  or not phone.password or not phone.password.isprintable()):
                raise ValueError("SIP-Zugang unvollständig")
            senders = [phone.caller_id]
            if phone.kind == "external":
                senders.append(phone.mobile_caller_id)
            for sender in senders:
                if not isinstance(sender, str) or (sender and (
                        sender not in self.lines or not self.lines[sender].outbound)):
                    raise ValueError("Die Absenderrufnummer ist einer Nebenstelle zugewiesen oder nicht freigegeben")
                if (not sender and not self.lines["main"].outbound
                        and config.asterisk.main_outbound_endpoint == self.lines["main"].endpoint):
                    raise ValueError("Die Praxis-Standardnummer wird als Absender benötigt")

    @classmethod
    def parse(cls, raw, names):
        phones, lines = {}, {}
        for data in raw.get("phones", []):
            # Ignore obsolete bindings on import. They are never re-exported.
            fields = {k: v for k, v in data.items() if k != "client_ids"}
            if fields.get("kind") == "external":
                # Older installations used a single line for both call legs.
                fields.setdefault("mobile_caller_id", fields.get("caller_id", ""))
            entry = Phone(**fields)
            if entry.extension in phones:
                raise ValueError("Doppelte Nebenstelle")
            phones[entry.extension] = replace(entry, label=names.get(entry.extension, entry.label))
        for data in raw.get("lines", []):
            line = Line(**data)
            if line.id in lines:
                raise ValueError("Doppelte Leitungskennung")
            lines[line.id] = line
        if not phones or "main" not in lines:
            raise ValueError("Mindestens ein Telefon und die Hauptleitung sind erforderlich")
        return cls(phones, lines, raw.get("fax", ""), raw.get("cidr", ""))


def load_env(path=ENV):
    # Parse only KFX's quoted assignments. Never source environment data in the worker.
    values = {}
    if path.exists():
        for row in path.read_text().splitlines():
            key, sep, value = row.partition("=")
            if sep and key.startswith("KFX_"):
                if value.startswith('"') and value.endswith('"'):
                    value = re.sub(r'\\(["\\$`])', r'\1', value[1:-1])
                values[key] = value
    return values


def initial(config, env):
    from .telephony_policy import managed_phones

    sip = {entry.extension: entry.password for entry in config.standalone_extensions}
    if config.ivr.red_enabled:
        sip[config.ivr.red_extension] = config.asterisk.red_password
    lines = {}
    for key, line, route in (("direct-queue", config.asterisk.direct_queue, "queue"),
                             ("direct-red", config.asterisk.direct_red, "red")):
        if line.enabled:
            lines[key] = Line(key, line.did.lstrip("+"), line.user, line.domain, line.password,
                              line.outbound_proxy, line.expiration, route, outbound=line.use_for_outbound)
    phones = {}
    for ext, label in managed_phones(config).items():
        key = "direct-red" if ext == config.ivr.red_extension else "direct-queue" if ext not in sip else ""
        selected = key if key in lines and lines[key].outbound else ""
        phones[ext] = Phone(ext, label, password=sip.get(ext) or env.get(f"KFX_PHONE_ENDPOINT_{ext}_PASSWORD", ""),
                            caller_id=selected)
    def get(name, default=""):
        return env.get("KFX_PHONE_IN_SIP_" + name) or default
    lines["main"] = Line("main", get("NUMBER", config.asterisk.main_outbound_number).lstrip("+"),
                         get("USER"), get("DOMAIN"), get("PASSWORD"),
                         get("OUTBOUND_PROXY").replace(r"\;", ";"), int(get("EXPIRATION", "300")), outbound=True)
    return Directory(phones, lines, env.get("KFX_FAX_DID", ""), env.get("KFX_PHONE_ALLOWED_CIDR") or env.get("KFX_PHONE_LOCAL_CIDR", ""))


def render(text, book, policy):
    from .control_setup import render_policy
    from .webadmin import _set_toml_value

    # Only replace our generated array tables and retain all unrelated TOML.
    text = re.sub(r"(?ms)^\[telefonie\]\n.*?(?=^\[(?!\[?telefonie\.)|\Z)", "", text)
    raw = tomllib.loads(text)
    if "telefonie" in raw:
        raise ValueError("Telefonietabellen konnten nicht eindeutig ersetzt werden")
    names = {ext: p.label for ext, p in book.phones.items()}
    text = render_policy(text, policy, names)
    if "middleware" in raw:
        previous = raw["middleware"].get("nebenstellen", [])
        permitted = [s for s in previous if s in names or s.startswith("88")]
        text = _set_toml_value(text, "middleware", "nebenstellen", permitted)
    if raw["asterisk"].get("hauptausgang_endpoint", "kfx-phone-in-endpoint") == "kfx-phone-in-endpoint":
        text = _set_toml_value(text, "asterisk", "hauptausgang_nummer", book.lines["main"].did)
    return append_directory(text, book)


def append_directory(text, book):
    """Add the new directory to a legacy configuration without rewriting existing tables."""
    rows = ["", "[telefonie]", "fax = " + json.dumps(book.fax), "cidr = " + json.dumps(book.cidr)]
    for key, entries in (("phones", book.phones), ("lines", book.lines)):
        for entry in entries.values():
            rows.extend(("", f"[[telefonie.{key}]]"))
            rows.extend(f"{k} = {json.dumps(v, ensure_ascii=False)}" for k, v in asdict(entry).items())
    return text.rstrip() + "\n" + "\n".join(rows) + "\n"


def outbound(config, extension, *, to_mobile=False):
    if config.directory:
        phone = config.directory.phones.get(extension)
        if phone:
            selected = phone.mobile_caller_id if to_mobile else phone.caller_id
            if selected:
                line = config.directory.lines[selected]
                return line.endpoint, line.did
    return config.asterisk.main_outbound_endpoint, config.asterisk.main_outbound_number


def change(book, action, payload):
    phones, lines = book.phones.copy(), book.lines.copy()
    if action == "save_phone":
        data = payload["phone"].copy()
        ext = data["extension"]
        prior = phones.get(ext)
        if data.pop("create") is not (prior is None):
            raise ValueError("Nebenstelle zwischenzeitlich geändert oder bereits belegt")
        if not prior and not re.fullmatch(r"[1-9][0-9]{2,3}", ext):
            raise ValueError("Neue Nebenstellen benötigen drei oder vier Ziffern")
        reset = data.pop("reset_password", False)
        editable = {"kind", "label", "mobile", "caller_id", "mobile_caller_id"}
        if (type(reset) is not bool or "enable_calls" in payload
                or data.keys() - editable - {"extension"}):
            raise ValueError("Ungültiger Telefonauftrag")
        if data.get("kind") == "external" and (not prior or prior.kind != "external"):
            data.setdefault("caller_id", "main")
            data.setdefault("mobile_caller_id", "main")
        if prior:
            if prior.kind == "external" and data.get("kind") == "sip":
                data.setdefault("mobile_caller_id", "")
            data = {**{k: getattr(prior, k) for k in editable}, **data}
        if reset and data["kind"] != "sip":
            raise ValueError("Nur SIP-Nebenstellen haben ein Telefonpasswort")
        password = ""
        if data["kind"] == "sip":
            password = prior.password if prior and prior.password and not reset else secrets.token_urlsafe(21)
        # A browser must never be able to restore a previous incarnation.
        phone = Phone(**data, password=password, generation=prior.generation if prior else "")
        phones[ext] = phone if phone == prior else replace(phone, generation=secrets.token_hex(16))
    elif action == "delete_phone":
        del phones[payload["extension"]]
    elif action == "save_line":
        data = payload["line"].copy()
        old = lines.get(data["id"])
        if data["id"] and not old:
            raise ValueError("Unbekannte Eingangsnummer")
        if not data["id"]:
            data["id"] = "did-" + secrets.token_hex(6)
        clear = data.pop("clear_password", False)
        if type(clear) is not bool or (clear and data.get("password")):
            raise ValueError("Ungültige Passwortauswahl")
        if data.keys() - Line.__dataclass_fields__.keys():
            raise ValueError("Ungültiger Leitungsauftrag")
        if not data.get("password"):
            data["password"] = old.password if old and not clear else ""
        if old:
            data = {**asdict(old), **data}
        data["did"] = data["did"].removeprefix("+")
        lines[data["id"]] = Line(**data)
    elif action == "delete_line" and payload["line_id"] != "main":
        del lines[payload["line_id"]]
    else:
        raise ValueError("Unzulässige Telefonieänderung")
    return replace(book, phones=phones, lines=lines)

