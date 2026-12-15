"""Optionales Bearer-Token für den Commander im Praxisnetz."""

import argparse
import os
import sys
from ipaddress import ip_address
from pathlib import Path
from tempfile import mkstemp


def commander_address(value: str) -> str:
    try:
        address = ip_address(value)
    except ValueError:
        raise ValueError("[whisper].commander_ip muss eine IP-Adresse sein") from None
    if address.is_unspecified or address.is_multicast or getattr(address, "scope_id", None):
        raise ValueError("[whisper].commander_ip muss eine erreichbare Unicast-Adresse sein")
    return str(address)


def token_path(config_file: Path, address: str) -> Path:
    return config_file.parent / f"commander-token-{commander_address(address)}"


def validate_token(value: str) -> None:
    if not value or not value.isascii() or not value.isprintable() or value != value.strip():
        raise ValueError("Der Commander-Token muss aus druckbaren ASCII-Zeichen ohne Randabstände bestehen.")


def read_token(path: Path) -> str:
    try:
        value = path.read_text(encoding="ascii").removesuffix("\n")
    except FileNotFoundError:
        return ""
    validate_token(value)
    return value


def replace_token_file(path: Path, content: bytes | None) -> None:
    if content is None:
        path.unlink(missing_ok=True)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = mkstemp(dir=path.parent)
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


def save_token(path: Path, value: str) -> None:
    validate_token(value)
    replace_token_file(path, (value + "\n").encode("ascii"))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Commander-Token aus der Standardeingabe speichern")
    parser.add_argument("path", type=Path)
    args = parser.parse_args()
    try:
        save_token(args.path, sys.stdin.read())
    except ValueError as exc:
        parser.exit(1, f"{exc}\n")
