"""Migrate existing phones once and collect any number of additional lines."""
from __future__ import annotations

import argparse
import getpass
import os
import tempfile
from dataclasses import replace
from pathlib import Path

from .config import load_config
from .directory import ENV, ROUTES, append_directory, change, initial, load_env, render
from .telephony_policy import policy_for


def prompt(label, default=""):
    return input(label + (f" [{default}]" if default else "") + ": ").strip() or default


def yes(question):
    return prompt(question + " (j/n)", "n").lower() in {"ja", "j", "y", "yes"}


def configure(path: Path, env_path=ENV, *, migrate_only=False):
    config = load_config(path)
    env = load_env(env_path)
    book = config.directory or initial(config, env)
    if config.directory and migrate_only:
        return
    if config.directory:
        # Kienzlefax can also update the main registration between installer runs.
        fresh = initial(config, env).lines["main"]
        previous = book.lines["main"]
        book.lines["main"] = replace(fresh, route=previous.route, extension=previous.extension,
                                     outbound=previous.outbound)
        book = replace(book, fax=env.get("KFX_FAX_DID", ""))
    book.validate(config)
    for line in (() if migrate_only else book.lines.values()):
        print(f"{line.did} – {ROUTES[line.route]} {line.extension}")
    while not migrate_only and yes("Weitere Eingangsrufnummer einrichten?"):
        while True:
            did = prompt("Rufnummer").removeprefix("+")
            print("  ".join(f"{n} {name}" for n, name in enumerate(ROUTES.values(), 1)))
            selection = prompt("Ziel", "1")
            route = dict(zip("12345", ROUTES)).get(selection)
            if not route:
                print("Bitte eine Auswahl von 1 bis 5 treffen.")
                continue
            ext = prompt("Nebenstelle") if route == "extension" else ""
            domain = prompt("SIP-Domain", book.lines["main"].domain)
            user = prompt("SIP-Anmeldename", did)
            password = getpass.getpass("SIP-Passwort: ")
            proxy = prompt("Outbound-Proxy (optional)")
            expiration = prompt("Registrierungsdauer in Sekunden", "300")
            try:
                line = dict(id="", did=did, route=route, extension=ext, domain=domain, user=user,
                            password=password, clear_password=False, outbound_proxy=proxy,
                            expiration=int(expiration), outbound=yes("Als Absenderrufnummer freigeben?"))
                updated = change(book, "save_line", {"line": line})
                updated.validate(config)
                book = updated
                break
            except ValueError as exc:
                print(f"Eingangsnummer nicht gespeichert. {exc}")
                if not yes("Erneut versuchen?"):
                    break
    text = (append_directory(path.read_text(), book) if migrate_only
            else render(path.read_text(), book, policy_for(config)))
    target = path.stat()
    with tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False) as handle:
        handle.write(text)
        temporary = Path(handle.name)
    try:
        load_config(temporary)
        if os.geteuid() == 0:
            os.chown(temporary, target.st_uid, target.st_gid)
        temporary.chmod(target.st_mode & 0o770)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--env", type=Path, default=ENV)
    args = parser.parse_args()
    configure(args.config, args.env)

