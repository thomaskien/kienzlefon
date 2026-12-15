# kienzlefon
# Version: 1.6.2
# Changelog:
# - 1.6.2: AGI-Antwort 511 auf beendetem Kanal als regulaeren Hangup behandelt.
# - 1.5: Optionalen Signalton fuer administrative Ansagenaufnahmen ergaenzt.
# - 1.3: Mehrstellige, mit Raute abschliessbare DTMF-Eingabe ergaenzt.
# - 1.1: Aufnahmen starten mit der Asterisk-Option q ohne Signalton.
# - 1.0: Lokales AGI-Protokoll mit DTMF-, Aufnahme- und Routingbefehlen.

from __future__ import annotations

import os
import re
import select
import sys
import time
import wave
from dataclasses import dataclass
from pathlib import Path
from typing import TextIO

from .models import RecordingResult

RESPONSE = re.compile(r"^200 result=(-?\d+)(?: \((.*)\))?")
SAMPLE_RATE = 16000
PCM_BYTES_PER_SECOND = SAMPLE_RATE * 2
SILENCE_THRESHOLD = 256  # Asterisk DSP default, mean absolute PCM amplitude.


class AgiError(RuntimeError):
    pass


class AgiHangup(AgiError):
    pass


@dataclass(frozen=True)
class AgiResponse:
    result: int
    data: str
    raw: str


class AgiChannel:
    def __init__(self, stdin: TextIO = sys.stdin, stdout: TextIO = sys.stdout, *, audio_fd: int = 3):
        self.stdin = stdin
        self.stdout = stdout
        self.environment = self._read_environment()
        self.audio_fd = audio_fd if self.environment.get("agi_enhanced") == "1.0" else None

    def _read_environment(self) -> dict[str, str]:
        result: dict[str, str] = {}
        while True:
            line = self.stdin.readline()
            if line == "":
                raise AgiHangup("AGI-Eingang vor Umgebungsdaten beendet")
            line = line.rstrip("\r\n")
            if not line:
                return result
            key, separator, value = line.partition(":")
            if separator:
                result[key.strip()] = value.strip()

    def _wait_for_response(self, audio: bytearray | None) -> None:
        # EAGI also writes caller audio while playing prompts. Drain that pipe
        # continuously, retaining samples only during the requested field.
        assert self.audio_fd is not None
        while True:
            ready, _, _ = select.select([self.stdin, self.audio_fd], [], [])
            if self.audio_fd in ready:
                data = os.read(self.audio_fd, 65536)
                if not data:
                    raise AgiHangup("EAGI-Audiokanal beendet")
                if audio is not None:
                    audio.extend(data)
            if self.stdin in ready:
                return

    def command(self, command: str, *, audio: bytearray | None = None) -> AgiResponse:
        self.stdout.write(command + "\n")
        self.stdout.flush()
        if self.audio_fd is not None:
            self._wait_for_response(audio)
        line = self.stdin.readline()
        if line == "":
            raise AgiHangup(f"Kanal waehrend AGI-Befehl beendet: {command}")
        raw = line.rstrip("\r\n")
        if raw == "511" or raw.startswith("511 "):
            raise AgiHangup(f"AGI-Kanal ist bereits beendet: {command}: {raw}")
        match = RESPONSE.match(raw)
        if not match:
            raise AgiError(f"Unerwartete AGI-Antwort: {raw}")
        response = AgiResponse(int(match[1]), match[2] or "", raw)
        if response.result < 0:
            raise AgiHangup(f"AGI-Befehl meldet Hangup/Fehler: {command}: {raw}")
        return response

    @staticmethod
    def _quote(value: str) -> str:
        return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'

    def stream_file(self, filename: Path, escape_digits: str = "") -> str | None:
        response = self.command(
            f"STREAM FILE {self._quote(str(filename))} {self._quote(escape_digits)}"
        )
        return chr(response.result) if response.result > 0 else None

    def get_option(self, filename: Path, escape_digits: str, timeout_ms: int) -> str | None:
        response = self.command(
            f"GET OPTION {self._quote(str(filename))} {self._quote(escape_digits)} {timeout_ms}"
        )
        return chr(response.result) if response.result > 0 else None

    def get_variable(self, name: str) -> str:
        response = self.command(f"GET VARIABLE {name}")
        return response.data if response.result == 1 else ""

    def set_variable(self, name: str, value: str) -> None:
        self.command(f"SET VARIABLE {name} {self._quote(value)}")

    def exec(self, application: str, arguments: str = "") -> AgiResponse:
        suffix = f" {self._quote(arguments)}" if arguments else ""
        return self.command(f"EXEC {application}{suffix}")

    def goto(self, destination: str) -> None:
        self.exec("Goto", destination)

    def read_digits(
        self,
        variable: str,
        prompt: Path,
        maximum_digits: int,
        attempts: int = 1,
        timeout_seconds: int = 10,
    ) -> str:
        arguments = (
            f"{variable},{prompt},{maximum_digits},,,{attempts},{timeout_seconds}"
        )
        self.exec("Read", arguments)
        return self.get_variable(variable)

    def record(
        self,
        path: Path,
        *,
        silence_seconds: int,
        max_seconds: int,
        beep: bool = False,
        terminate_any_digit: bool = True,
    ) -> RecordingResult:
        if self.audio_fd is not None and not beep and terminate_any_digit:
            return self._record_wideband(path, silence_seconds, max_seconds)
        options = "k"
        if not beep:
            options += "q"
        if terminate_any_digit:
            options += "y"
        arguments = f"{path},{silence_seconds},{max_seconds},{options}"
        self.exec("Record", arguments)
        status = self.get_variable("RECORD_STATUS") or "UNKNOWN"
        present = path.is_file() and path.stat().st_size > 44
        return RecordingResult(path=path, status=status, present=present)

    def _record_wideband(self, path: Path, silence_seconds: int, max_seconds: int) -> RecordingResult:
        # Record() with silence detection switches the read format to 8 kHz,
        # even for .wav16. EAGI supplies signed 16-bit mono PCM directly.
        if self.get_variable("CHANNEL(audioreadformat)") != "slin16":
            raise AgiError("EAGI liefert kein 16-kHz-PCM")
        deadline = time.monotonic() + max_seconds if max_seconds > 0 else None
        silence_limit = silence_seconds * PCM_BYTES_PER_SECOND
        quiet = 0
        tail = bytearray()
        status = "TIMEOUT"
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o640)
        with os.fdopen(fd, "wb") as handle, wave.open(handle, "wb") as wav:
            wav.setparams((1, 2, SAMPLE_RATE, 0, "NONE", ""))
            try:
                while True:
                    wait_ms = 100
                    if deadline is not None:
                        wait_ms = min(wait_ms, int((deadline - time.monotonic()) * 1000))
                        if wait_ms <= 0:
                            break
                    start = len(tail) - len(tail) % 2
                    digit = self.command(f"WAIT FOR DIGIT {wait_ms}", audio=tail).result
                    end = len(tail) - len(tail) % 2
                    if digit:
                        # As in Record(), suppress the last quarter second of DTMF.
                        del tail[-(PCM_BYTES_PER_SECOND // 4):]
                        status = "DTMF"
                        break
                    if silence_limit > 0:
                        quiet = _trailing_silence(tail[start:end], quiet)
                        if quiet >= silence_limit:
                            # Leave at most one second of trailing silence.
                            if quiet > PCM_BYTES_PER_SECOND:
                                del tail[-(quiet - PCM_BYTES_PER_SECOND):]
                            status = "SILENCE"
                            break
                    keep = max(PCM_BYTES_PER_SECOND // 4, quiet - PCM_BYTES_PER_SECOND)
                    if end > keep:
                        wav.writeframes(tail[:end - keep])
                        del tail[:end - keep]
            finally:
                # Finalize the WAV header and pending samples on hangup as well.
                wav.writeframes(tail[:len(tail) - len(tail) % 2])
            return RecordingResult(path=path, status=status, present=wav.getnframes() > 0)


def _trailing_silence(pcm: bytearray, quiet: int) -> int:
    """Count consecutive quiet PCM bytes in 20 ms windows."""
    samples = memoryview(pcm).cast("h")
    window = SAMPLE_RATE // 50
    for offset in range(0, len(samples), window):
        frame = samples[offset:offset + window]
        if sum(map(abs, frame)) < SILENCE_THRESHOLD * len(frame):
            quiet += frame.nbytes
        else:
            quiet = 0
    return quiet
