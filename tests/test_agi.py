# kienzlefon tests
# Version: 1.6.2
# Changelog:
# - 1.6.2: AGI 511 als Hangup und andere Protokollfehler weiterhin als Fehler getestet.
# - 1.5: Administrativen Signalton bei unveraendert stillen Patientenaufnahmen getestet.
# - 1.1: Signaltonfreie Record-Option q abgesichert.
# - 1.0: AGI-Protokoll und Record-Optionen fuer Stille, DTMF und Hangup getestet.

from __future__ import annotations

import os
import struct
import wave
from contextlib import contextmanager
from io import StringIO
from pathlib import Path
from unittest.mock import patch

import pytest

from kienzlefon.agi import AgiChannel, AgiError, AgiHangup
from kienzlefon.worker import _commander_audio


# 100 ms of a 6 kHz tone. A narrowband intermediate step would discard it.
TONE = struct.pack("<8h", 0, 7071, -10000, 7071, 0, -7071, 10000, -7071) * 200
QUIET = bytes(len(TONE))


@contextmanager
def eagi_channel(blocks, read_format="slin16"):
    """Interleave real audio and response pipes without a running PBX."""
    incoming, responses = os.pipe()
    audio, voice = os.pipe()
    blocks = iter(blocks)

    class Asterisk(StringIO):
        def write(self, command):
            if command == "GET VARIABLE CHANNEL(audioreadformat)\n":
                result = f"1 ({read_format})"
            elif command.startswith("STREAM FILE "):
                os.write(voice, b"\x01\x02" * 320)
                result = "0"
            else:
                assert command.startswith("WAIT FOR DIGIT ")
                pcm, result = next(blocks)
                os.write(voice, pcm)
            os.write(responses, f"200 result={result}\n".encode())
            return len(command)

    with os.fdopen(incoming) as stdin:
        try:
            os.write(responses, b"agi_enhanced: 1.0\n\n")
            yield AgiChannel(stdin, Asterisk(), audio_fd=audio)
        finally:
            for fd in (audio, voice, responses):
                os.close(fd)


def read_wideband(path):
    with wave.open(str(path), "rb") as wav:
        assert (wav.getframerate(), wav.getnchannels(), wav.getsampwidth()) == (16000, 1, 2)
        data = wav.readframes(wav.getnframes())
        assert len(data) == wav.getnframes() * 2
        return data


def test_eagi_preserves_high_frequencies_and_excludes_prompt_audio(tmp_path):
    path = tmp_path / "grund.wav"
    blocks = [(TONE, 0)] * 4 + [(QUIET, 0)] * 15 + [(TONE, 0)] + [(QUIET, 0)] * 20
    with eagi_channel(blocks) as channel:
        channel.stream_file(tmp_path / "prompt")
        result = channel.record(path, silence_seconds=2, max_seconds=30)
    assert result.present and result.status == "SILENCE"
    assert read_wideband(path) == TONE * 4 + QUIET * 15 + TONE + QUIET * 10
    with patch("kienzlefon.worker.subprocess.run") as convert:
        assert _commander_audio(path) == path.read_bytes()
        convert.assert_not_called()


def test_eagi_finalizes_audio_received_with_hangup(tmp_path):
    path = tmp_path / "telefon.wav"
    with eagi_channel([(TONE, 0)] * 5 + [(TONE, -1)]) as channel:
        with pytest.raises(AgiHangup):
            channel.record(path, silence_seconds=3, max_seconds=30)
    assert read_wideband(path) == TONE * 6


def test_eagi_consumes_digit_and_separates_fields(tmp_path):
    first, second = tmp_path / "vorname.wav", tmp_path / "nachname.wav"
    with eagi_channel([(TONE, 0)] * 4 + [(TONE, ord("7")), (b"", ord("#"))]) as channel:
        result = channel.record(first, silence_seconds=3, max_seconds=30)
        assert result.status == "DTMF" and result.present
        result = channel.record(second, silence_seconds=3, max_seconds=30)
        assert result.status == "DTMF" and not result.present
    assert read_wideband(first) == (TONE * 5)[:8000]
    assert read_wideband(second) == b""


def test_eagi_timeout_keeps_last_samples(tmp_path):
    path = tmp_path / "grund.wav"
    with eagi_channel([(TONE, 0)]) as channel:
        with patch("kienzlefon.agi.time.monotonic", side_effect=[10, 10, 40]):
            result = channel.record(path, silence_seconds=3, max_seconds=30)
    assert result.status == "TIMEOUT" and read_wideband(path) == TONE


def test_eagi_does_not_label_narrowband_audio_as_wideband(tmp_path):
    path = tmp_path / "grund.wav"
    with eagi_channel([], read_format="slin") as channel:
        with pytest.raises(AgiError, match="16-kHz"):
            channel.record(path, silence_seconds=3, max_seconds=30)
    assert not path.exists()


def test_record_uses_keep_on_hangup_and_any_digit(tmp_path) -> None:
    stdin = StringIO("agi_callerid: +4923311234\n\n200 result=0\n200 result=1 (SILENCE)\n")
    stdout = StringIO()
    channel = AgiChannel(stdin, stdout)
    path = tmp_path / "vorname.wav"
    path.write_bytes(b"RIFF" + b"0" * 100)
    result = channel.record(path, silence_seconds=3, max_seconds=30)
    assert result.present is True
    assert result.status == "SILENCE"
    assert f'EXEC Record "{path},3,30,kqy"' in stdout.getvalue()


def test_stream_file_returns_pressed_digit(tmp_path) -> None:
    stdin = StringIO("agi_callerid: unknown\n\n200 result=54\n")
    stdout = StringIO()
    channel = AgiChannel(stdin, stdout)
    assert channel.stream_file(tmp_path / "menu", "12345689") == "6"


def test_record_can_enable_beep_for_announcement_recording(tmp_path) -> None:
    stdin = StringIO("agi_callerid: 201\n\n200 result=0\n200 result=1 (DTMF)\n")
    stdout = StringIO()
    channel = AgiChannel(stdin, stdout)
    path = tmp_path / "ansage.wav16"
    path.write_bytes(b"RIFF" + b"0" * 100)
    channel.record(path, silence_seconds=3, max_seconds=180, beep=True)
    assert f'EXEC Record "{path},3,180,ky"' in stdout.getvalue()


def test_dead_channel_response_is_a_regular_hangup() -> None:
    stdin = StringIO(
        "agi_callerid: +4923311234\n\n"
        "511 Command Not Permitted on a dead channel or intercept routine\n"
    )
    channel = AgiChannel(stdin, StringIO())

    with pytest.raises(AgiHangup, match="bereits beendet"):
        channel.stream_file(Path("completed"))


def test_other_unexpected_agi_response_remains_an_error() -> None:
    stdin = StringIO("agi_callerid: +4923311234\n\n510 Invalid or unknown command\n")
    channel = AgiChannel(stdin, StringIO())

    with pytest.raises(AgiError, match="Unerwartete AGI-Antwort"):
        channel.stream_file(Path("completed"))
