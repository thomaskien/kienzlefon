"""Installation and live binding of a private Control v2 endpoint."""
from __future__ import annotations

import hashlib
import ipaddress
import json
import os
import socket
import ssl
import subprocess
import threading
import time
from datetime import datetime, timedelta, timezone

from .call_directory import digest, private_json
from .control_link import LINK, RIGHTS, Links, network_id
from .middleware import private_write

RECEIPT = "control-listener.json"


def address(raw):
    if not isinstance(raw, str):
        raise ValueError("Eine IP-Adresse als Text angeben.")
    ip = ipaddress.ip_address(raw)
    private = ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "fc00::/7")
    if "%" in raw or not (ip.is_loopback or any(ip in ipaddress.ip_network(net) for net in private)):
        raise ValueError("Eine konkrete private IP-Adresse oder Loopback wählen.")
    return ip


def interfaces():
    result = {"127.0.0.1": "Loopback"}
    try:
        info = subprocess.run(["ip", "-j", "address", "show", "up"], capture_output=True, timeout=5, check=True)
        for link in json.loads(info.stdout):
            for item in link.get("addr_info", []):
                try:
                    ip = str(address(item["local"]))
                except (KeyError, ValueError):
                    continue
                result[ip] = link["ifname"]
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    return result


def validate(cfg, options):
    ip, source = address(options["bind"]), address(options["source"])
    port, tls = options["port"], options["tls"]
    if (type(port) is not int or not 1024 <= port <= 65535 or type(tls) is not bool
            or source.version != ip.version or source.is_loopback != ip.is_loopback):
        raise ValueError("Bindung, Quell-IP und Port müssen zueinander passen.")
    if not tls and not (ip.is_loopback and source.is_loopback):
        raise ValueError("Für entfernte Verbindungen ist TLS erforderlich.")
    shared = (str(ip), port) == (cfg.control_api.bind, cfg.control_api.port)
    if shared and (tls or not any(source in ipaddress.ip_network(n) for n in cfg.control_api.allowed_networks)):
        raise ValueError("Die Bindung ist bereits vom lokalen Control-Dienst belegt. Anderen Port wählen.")
    return shared


def certificate(base, ip):
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec

    path = base / ("control-tls-" + hashlib.sha256(ip.encode()).hexdigest()[:16] + ".pem")
    if os.path.lexists(path):
        from .control_api import private_read
        cert = x509.load_pem_x509_certificate(private_read(path, 32768))
        if cert.not_valid_after_utc <= datetime.now(timezone.utc):
            raise ValueError("Das Zertifikat ist abgelaufen. Vor dem Wechsel neu ausstellen.")
    else:
        key = ec.generate_private_key(ec.SECP256R1())
        subject = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "Kienzlefon Control")])
        now = datetime.now(timezone.utc)
        cert = (x509.CertificateBuilder().subject_name(subject).issuer_name(subject).public_key(key.public_key())
                .serial_number(x509.random_serial_number()).not_valid_before(now - timedelta(minutes=5))
                .not_valid_after(now + timedelta(days=1825))
                .add_extension(x509.SubjectAlternativeName([x509.IPAddress(address(ip))]), critical=False)
                .sign(key, hashes.SHA256()))
        private_write(path, (cert.public_bytes(serialization.Encoding.PEM) +
                       key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                         serialization.NoEncryption())).decode())
    return path, cert.fingerprint(hashes.SHA256()).hex()


def transport(cfg, options):
    if not options["tls"]:
        return None
    path = cfg.source.parent / ("control-tls-" + hashlib.sha256(options["bind"].encode()).hexdigest()[:16] + ".pem")
    if not path.is_file() or path.is_symlink() or path.stat().st_mode & 0o077:
        raise ValueError("Privates TLS-Zertifikat fehlt oder Dateirechte sind ungültig.")
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.load_cert_chain(path)
    if certificate(cfg.source.parent, options["bind"])[1] != options["fingerprint"]:
        raise ValueError("TLS-Zertifikat stimmt nicht mit dem registrierten Fingerabdruck überein.")
    return context


def configure(cfg, bind, source, port, tls):
    options = dict(bind=str(address(bind)), source=str(address(source)), port=port, tls=tls, fingerprint="")
    if options["bind"] not in interfaces():
        raise ValueError("Die gewählte lokale IP ist auf keiner aktiven Schnittstelle verfügbar.")
    shared = validate(cfg, options)
    base = cfg.source.parent
    previous = private_json(base / LINK) if (base / LINK).exists() else {}
    if not shared and (bind, port) != (previous.get("bind"), previous.get("port")):
        with socket.socket(socket.AF_INET6 if ":" in bind else socket.AF_INET) as probe:
            probe.bind((bind, port))
    if tls:
        options["fingerprint"] = certificate(base, options["bind"])[1]
        transport(cfg, options)
    private_write(base / LINK, json.dumps(options))
    return options


def receipt(directory, options):
    try:
        status = private_json(directory / RECEIPT)
        return bool(status["ok"] and status["revision"] == digest(options) and 0 <= time.time() - status["at"] < 15)
    except (OSError, KeyError, ValueError):
        return False


def wait_ready(directory, options, timeout=10):
    deadline = time.monotonic() + timeout
    while not receipt(directory, options):
        if time.monotonic() > deadline:
            raise ValueError("Control v2 hat die neue Bindung nicht bestätigt.")
        time.sleep(0.25)


class Listeners:
    """Keep local admin and the legacy migration listener intact during binding changes."""
    def __init__(self, service):
        self.service = service
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self.watch, daemon=True)
        self.server = self.current = None

    def close(self):
        self.service.shared_link = None
        if self.server:
            self.server.shutdown()
            self.server.server_close()
            self.server = None
        self.current = None

    def apply(self, options):
        from .control_api import ControlServer
        if self.current == options:
            return
        cfg = self.service.config
        shared = validate(cfg, options)
        context = transport(cfg, options)
        self.close()
        if shared:
            self.service.shared_link = options
        else:
            self.server = ControlServer(self.service, options, context)
            threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.current = options

    def check(self):
        path = self.service.source.parent / LINK
        if not path.exists():
            self.close()
            return
        options = private_json(path)
        self.apply(options)
        private_write(self.service.journal.directory / RECEIPT, json.dumps(
            dict(ok=True, at=time.time(), revision=digest(options))))

    def watch(self):
        while not self.stop.wait(2):
            try:
                self.check()
            except (OSError, ValueError, KeyError, TypeError):
                self.close()

    def start(self):
        try:
            self.check()
        except (OSError, ValueError, KeyError, TypeError):
            self.close()
        self.thread.start()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.stop.set()
        if self.thread.ident is not None:
            self.thread.join(7)
        self.close()
        (self.service.journal.directory / RECEIPT).unlink(missing_ok=True)


def dialog(path, required):
    from .config import load_config
    from .middleware_setup import ask, yes
    from .control_transition import prepare_control

    target = path.parent / LINK
    old = private_json(target) if target.exists() else {}
    if not required and not yes("T2med über Control v2 einrichten?", bool(old)):
        return
    prepare_control(path, unified=True)
    cfg = load_config(path)
    if not cfg.directory:
        raise ValueError("Telefonieverzeichnis einrichten.")
    choices = interfaces()
    print("Private Netzwerkadressen einschließlich VPN")
    for number, (ip, name) in enumerate(choices.items(), 1):
        print(f"  {number}  {name}  {ip}")
    selected = ask("Lokale Bind-IP oder Nummer", old.get("bind", "127.0.0.1"))
    if selected.isdigit() and 1 <= int(selected) <= len(choices):
        selected = list(choices)[int(selected) - 1]
    loopback = address(selected).is_loopback
    source = selected if loopback else ask("Erlaubte Quell-IP der Middleware", old.get("source", ""))
    tls = not loopback or yes("TLS auf Loopback mit separatem Port einrichten?", old.get("tls", False))
    default = 8768 if tls and cfg.control_api.bind == selected and cfg.control_api.port == 8767 else 8767
    port = int(ask("Control-v2-Port", str(old.get("port", default))))
    opts = configure(cfg, selected, source, port, tls)
    print("Control v2 eingerichtet für", opts["bind"], "Port", port, "Quelle", source)
    if opts["fingerprint"]:
        print("SHA-256-Zertifikatfingerabdruck", opts["fingerprint"])
    if not old or yes("Einen weiteren Kopplungscode ausgeben?", False):
        flags = {"directory": "Übersicht", "read": "Gespräche lesen", "dial": "Wählen",
                 "transfer": "Vermitteln", "routing": "Rufgruppen schalten", "live": "Live-Zähler",
                 "statistics": "Anrufstatistik"}
        scopes = [k for k in RIGHTS if yes("Freigabe für " + flags[k] + "?", True)]
        allow = {"directory", "read"} <= set(scopes) and yes(
            "App-Telefonie für alle aktuellen und künftigen Nebenstellen erlauben?", True)
        private_write(path.parent / "control-invite.json", json.dumps(dict(permissions=scopes, directory_allowed=allow)))


def confirm(cfg, directory):
    base = cfg.source.parent
    options = private_json(base / LINK)
    wait_ready(directory, options, timeout=15)
    request = base / "control-invite.json"
    if request.exists():
        with open("/dev/tty", "w", encoding="utf-8") as terminal:
            grant = private_json(request)
            if isinstance(grant, list):
                grant = {"permissions": grant}
            code = Links(directory).issue(cfg, **grant)
            terminal.write("T2med-Einmalcode (10 Minuten gültig): " + code + "\n")
        request.unlink()


def overview(cfg, directory):
    base = cfg.source.parent
    target = base / LINK
    if not cfg.control_api.enabled or not cfg.directory or not (target.exists() or cfg.middleware.enabled):
        return None
    options = private_json(target) if target.exists() else {}
    entries = Links(directory).overview(cfg)
    for entry in entries:
        entry.pop("clients")
        entry["routing_requested"] = sorted(row["client_id"] for row in entry.pop("requested"))
        entry["routing_approved"] = sorted(row["client_id"] for row in entry.pop("approved"))
    return dict(options=options, interfaces=interfaces(),
                ready=bool(options and receipt(directory, options)), network_revision=digest(options),
                entries=entries, pbx_id=cfg.control_api.pbx_id,
                legacy=cfg.middleware.enabled and not (base / "control-retired").exists())


def retire(cfg, directory, entry_id, revision, etc):
    """Explicit, idle-only retirement of the old T2med principal, never of internal AMI."""
    from .control_link import view
    from .control_transition import idle
    from .middleware import MANAGED, read_connection, provision
    from .middleware_dialplan import render_middleware
    from .asterisk import _atomic_install
    from .middleware_setup import disconnect_previous
    from .transfer_setup import _cli
    from .webadmin import _set_toml_value, _write_bytes_atomic
    from .config import load_config
    from .telephony_control import Journal

    base = cfg.source.parent
    with Journal(directory).locked(), Links(directory).transaction(cfg) as data:
        entry = data["entries"].get(entry_id)
        if (not entry or not entry["enabled"] or not cfg.middleware.enabled
                or entry.get("checked_network") != digest(private_json(base / LINK))
                or entry.get("checked_revision") != revision or view(cfg, entry_id, entry)["revision"] != revision
                or not 0 <= time.time() - entry.get("checked_at", 0) <= 300):
            raise ValueError("Die neue Middleware muss die aktuelle Verbindung innerhalb der letzten fünf Minuten prüfen.")
        idle()
        handoff = read_connection(base)
        if not handoff or not handoff.get("enabled") or handoff.get("ami", {}).get("username") != cfg.middleware.username:
            raise ValueError("Die alte AMI-Übergabe fehlt oder passt nicht zur Anlagenkonfiguration.")
        plan = etc / "extensions-kienzlefon.conf"
        paths = [cfg.source, base / "middleware-connection.toml", base / "middleware-connection.pending.toml",
                 etc / MANAGED, base / "control-retired"]
        if plan.is_file() and "KienzlefonLookupRequest" in plan.read_text():
            lookup = render_middleware(cfg)
            if "KienzlefonLookupRequest" not in lookup or plan.read_text().count(lookup) != 1:
                raise ValueError("Vorhandene AMI-Namensauflösung konnte nicht eindeutig zugeordnet werden.")
            paths.append(plan)
        original = {p: (p.read_bytes(), p.stat()) for p in paths if p.exists()}
        try:
            private_write(cfg.source, _set_toml_value(cfg.source.read_text(), "middleware", "aktiv", False),
                          cfg.source.stat().st_mode & 0o777)
            if plan in paths:
                _atomic_install(plan, plan.read_text().replace(lookup, render_middleware(cfg, statistics_only=True)))
                _cli("dialplan reload")
            provision(load_config(cfg.source), etc)
            _cli("manager reload")
            disconnect_previous(handoff, etc)
            private_write(base / "control-retired", "Control v2\n")
        except Exception:
            for path in paths:
                if path in original:
                    _write_bytes_atomic(path, *original[path])
                else:
                    path.unlink(missing_ok=True)
            _cli("manager reload")
            if plan in paths:
                _cli("dialplan reload")
            raise


def admin(cfg, directory, job, etc):
    from .control_link import HEX, rights
    from .control_transition import idle
    path = cfg.source.parent / LINK
    current = private_json(path) if path.exists() else {}
    if (not current and not cfg.middleware.enabled) or (not cfg.control_api.enabled or not cfg.directory or not cfg.statistics_pbx_id
            or cfg.statistics_pbx_id != cfg.control_api.pbx_id):
        raise ValueError("Zuerst T2med mit einheitlicher Anlagenkennung im Fon-Installer einrichten.")
    if job.get("operation") == "refresh":
        return
    action = job["operation"]
    links = Links(directory)
    if action == "network":
        idle()
        settings = {name: job.get(name, current.get(name)) for name in ("bind", "source", "port", "tls")}
        if any(value is None for value in settings.values()):
            raise ValueError("Für die erste Netzwerkbindung sind alle Angaben erforderlich.")
        new = configure(cfg, **settings)
        try:
            wait_ready(directory, new)
        except Exception:
            if current:
                private_write(path, json.dumps(current))
            else:
                path.unlink(missing_ok=True)
            raise
        # A previous admission code must not survive a change of trusted network.
        with links.transaction(cfg) as data:
            data.pop("invite", None)
            for entry in data["entries"].values():
                entry.pop("checked_at", None)
                entry.pop("generation", None)
        return
    if action in {"issue", "retire", "approve", "unblock"} and not (current and receipt(directory, current)):
        raise ValueError("Control v2 hat die aktive Netzwerkbindung noch nicht bestätigt.")
    if action == "issue":
        if not HEX.fullmatch(job["code_sha256"]) or type(job.get("directory_allowed", False)) is not bool:
            raise ValueError("Ungültige Kopplungsanfrage.")
        with links.transaction(cfg) as data:
            data["invite"] = dict(hash=job["code_sha256"], expires=int(time.time()) + 600, network=network_id(cfg),
                                  permissions=rights(job["permissions"]), directory_allowed=job.get("directory_allowed", False))
        return
    if action == "retire":
        if job.get("confirmed") is not True:
            raise ValueError("Bitte die Übernahme durch T2med ausdrücklich bestätigen.")
        retire(cfg, directory, job["installation_id"], job["revision"], etc)
        return
    if action in {"block", "unblock", "revoke"} or (action == "approve" and "changes" in job):
        if "clients" in job or not isinstance(job.get("changes", {}), dict):
            raise ValueError("Ungültige Freigabe.")
        links.administer(cfg, action, job["installation_id"], None, web_changes=job.get("changes", {}))
        return
    routing = None
    if action == "approve":
        if "clients" in job or not isinstance(job.get("routing_ids"), list):
            raise ValueError("Veraltete Freigabe. Bitte die Zugänge aktualisieren.")
        routing = [dict(client_id=key, extension="", permissions=["routing"]) for key in job["routing_ids"]]
    links.administer(cfg, action, job["installation_id"], job["revision"], job.get("permissions"), routing,
                     job.get("directory_allowed"))

