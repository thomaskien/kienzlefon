# kienzlefon tests
# Version: 1.9.3
# Changelog:
# - 1.9.3: Vollstaendig leere Transkriptionen ohne Telepraxis-Ausgabe getestet.
# - 1.8.3: Leere Personentranskripte blockieren ein langes Anliegen nicht mehr.
# - 1.6: Feldbezogene Modellwahl, Mehrmodell-Ladung und Initial-Prompts getestet.
# - 1.1: Entfernung genau eines abschliessenden Whisper-Punkts getestet.
# - 1.0: Sequentielle Transkription und Medikament-Zeilenumbrueche getestet.

from __future__ import annotations

import io
import json
import shutil
import subprocess
import wave
from dataclasses import replace
from email import policy
from email.parser import BytesParser
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from kienzlefon.models import CallState, CallType, FieldName
from kienzlefon.crypto import EncryptionError
from kienzlefon.spool import Spool, WorkingCall
from kienzlefon.worker import CommanderTranscriber, FasterWhisperTranscriber, Worker, clean_transcript


class FakeTranscriber:
    def transcribe(self, path: Path, _field: FieldName | str) -> str:
        return {
            "vorname.wav": "Max.",
            "nachname.wav": "Muster.",
            "geburtsdatum.wav": "1. Januar 1970",
            "medikament-01.wav": "Ramipril 5 Milligramm N3.",
            "medikament-02.wav": "Metoprolol 47,5 Milligramm N3.",
            "grund.wav": "Termin am Montag",
        }[path.name]


def test_worker_keeps_medications_on_separate_lines(app_config) -> None:
    spool = Spool(app_config.paths.spool, app_config.practice.timezone)
    call = spool.create_call(CallType.PRESCRIPTION, "+4923311234", "rezept")
    entries = (
        (FieldName.FIRST_NAME, "vorname.wav", None),
        (FieldName.LAST_NAME, "nachname.wav", None),
        (FieldName.BIRTH_DATE, "geburtsdatum.wav", None),
        (FieldName.MEDICATION, "medikament-01.wav", 1),
        (FieldName.MEDICATION, "medikament-02.wav", 2),
    )
    for field, filename, index in entries:
        path = call.begin_audio(field, filename, index)
        path.write_bytes(b"RIFF" + b"0" * 100)
    queued = spool.finish_recording(call, "abgeschlossen")
    claimed = spool.claim_next()
    assert claimed is not None

    worker = Worker(app_config, transcriber=FakeTranscriber())
    worker.process(WorkingCall(claimed.path, app_config.practice.timezone))

    ready = next(iter(spool.calls(CallState.READY)))
    record = ready.load()
    assert record["vorname"] == "Max"
    assert record["medikamente"] == ("Ramipril 5 Milligramm N3\nMetoprolol 47,5 Milligramm N3")
    assert (app_config.telepraxis.output_directory / f"{queued.call_id}.json.enc").is_file()


def test_transcript_cleanup_preserves_internal_punctuation() -> None:
    assert clean_transcript(" Seit gestern. Husten. ") == "Seit gestern. Husten"
    assert clean_transcript("Max") == "Max"
    assert clean_transcript("Text...") == "Text.."


def test_worker_applies_transcripts_to_stable_concern_ids() -> None:
    first = {"anliegen_id": "a-001", "typ": "rezeptbestellung", "medikamente": ""}
    second = {"anliegen_id": "a-002", "typ": "rezeptbestellung", "medikamente": ""}
    record = {
        "typ": "mehrere_anliegen",
        "anliegen_schema_version": 1,
        "anliegen_liste": [second, first],
        "vorname": "",
        "_kienzlefon": {"audio": [
            {"feld": "medikamente", "index": 2, "anliegen_id": "a-001", "transkript": "Test B.", "status": "transcribed"},
            {"feld": "medikamente", "index": 1, "anliegen_id": "a-002", "transkript": "Test C.", "status": "transcribed"},
            {"feld": "medikamente", "index": 1, "anliegen_id": "a-001", "transkript": "Test A.", "status": "transcribed"},
            {"feld": "vorname", "transkript": "Beispiel.", "status": "transcribed"},
        ]},
    }

    Worker._apply_transcripts(record)

    assert first["medikamente"] == "Test A\nTest B"
    assert second["medikamente"] == "Test C"
    assert record["vorname"] == "Beispiel"
    assert "medikamente" not in record


def test_failed_person_field_does_not_block_fallback_text(app_config) -> None:
    class FallbackTranscriber:
        def transcribe(self, path: Path, _field: FieldName | str) -> str:
            return "Langer Inhalt mit allen Angaben"

    spool = Spool(app_config.paths.spool, app_config.practice.timezone)
    call = spool.create_call(CallType.APPOINTMENT, None, "termin")
    missing = call.begin_audio(FieldName.FIRST_NAME, "vorname.wav")
    assert not missing.exists()
    call.set_audio_record_status("vorname.wav", "ERROR", False)
    call.add_error("RECORDING_FAILED", "aufnahme", "Vorname fehlt")
    fallback = call.begin_audio(FieldName.REASON, "fallback.wav")
    fallback.write_bytes(b"RIFF" + b"0" * 100)
    spool.finish_recording(call, "abgeschlossen")
    claimed = spool.claim_next()
    assert claimed is not None

    Worker(app_config, transcriber=FallbackTranscriber()).process(
        WorkingCall(claimed.path, app_config.practice.timezone)
    )
    ready = next(iter(spool.calls(CallState.READY)))
    assert ready.load()["grund"] == "Langer Inhalt mit allen Angaben"
    error_outputs = list(app_config.telepraxis.output_directory.glob("*_error_*.json.enc"))
    assert len(error_outputs) == 1


def test_silent_personal_transcripts_do_not_block_reason_or_report_errors(app_config) -> None:
    transcribed: list[str] = []

    class PartialTranscriber:
        def transcribe(self, path: Path, _field: FieldName | str) -> str:
            transcribed.append(path.name)
            if path.name == "grund.wav":
                return "Seit gestern bestehen starke Beschwerden mit weiteren Einzelheiten."
            return ""

    spool = Spool(app_config.paths.spool, app_config.practice.timezone)
    call = spool.create_call(CallType.APPOINTMENT, None, "termin")
    for field, filename in (
        (FieldName.FIRST_NAME, "vorname.wav"),
        (FieldName.LAST_NAME, "nachname.wav"),
        (FieldName.BIRTH_DATE, "geburtsdatum.wav"),
        (FieldName.CALLBACK_NUMBER, "telefon.wav"),
        (FieldName.REASON, "grund.wav"),
    ):
        audio = call.begin_audio(field, filename)
        audio.write_bytes(b"RIFF" + b"0" * 100)
    spool.finish_recording(call, "abgeschlossen")
    claimed = spool.claim_next()
    assert claimed is not None

    Worker(app_config, transcriber=PartialTranscriber()).process(
        WorkingCall(claimed.path, app_config.practice.timezone)
    )

    ready = next(iter(spool.calls(CallState.READY)))
    record = ready.load()
    assert transcribed == [
        "vorname.wav",
        "nachname.wav",
        "geburtsdatum.wav",
        "telefon.wav",
        "grund.wav",
    ]
    assert record["vorname"] == ""
    assert record["nachname"] == ""
    assert record["geburtsdatum"] == ""
    assert record["telefon"] == "unbekannt"
    assert record["grund"] == "Seit gestern bestehen starke Beschwerden mit weiteren Einzelheiten"
    assert record["_kienzlefon"]["errors"] == []
    assert [entry["status"] for entry in record["_kienzlefon"]["audio"]] == [
        "empty",
        "empty",
        "empty",
        "empty",
        "transcribed",
    ]
    assert (app_config.telepraxis.output_directory / f"{call.call_id}.json.enc").is_file()
    assert not list(app_config.telepraxis.output_directory.glob("*_error_*.json.enc"))


def test_fully_silent_call_does_not_create_telepraxis_output(app_config) -> None:
    class SilentTranscriber:
        def transcribe(self, _path: Path, _field: FieldName | str) -> str:
            return ""

    spool = Spool(app_config.paths.spool, app_config.practice.timezone)
    call = spool.create_call(CallType.PRESCRIPTION, "+4923311234", "rezept")
    for field, filename, present in (
        (FieldName.FIRST_NAME, "vorname.wav", False),
        (FieldName.LAST_NAME, "nachname.wav", True),
        (FieldName.BIRTH_DATE, "geburtsdatum.wav", False),
        (FieldName.MEDICATION, "medikament-01.wav", True),
    ):
        audio = call.begin_audio(field, filename)
        if present:
            audio.write_bytes(b"RIFF" + b"0" * 100)
        call.set_audio_record_status(filename, "DTMF", present)
    queued = spool.finish_recording(call, "aufgelegt_oder_abgebrochen")
    claimed = spool.claim_next()
    assert claimed is not None

    Worker(app_config, transcriber=SilentTranscriber()).process(
        WorkingCall(claimed.path, app_config.practice.timezone)
    )

    ready = next(iter(spool.calls(CallState.READY)))
    record = ready.load()
    assert ready.call_id == queued.call_id
    assert record["_kienzlefon"]["errors"] == []
    assert record["_kienzlefon"]["status"] == CallState.READY.value
    assert [entry["status"] for entry in record["_kienzlefon"]["audio"]] == [
        "empty",
        "empty",
        "empty",
        "empty",
    ]
    assert not app_config.telepraxis.output_directory.exists()


def test_fully_silent_call_with_technical_error_is_still_reported(app_config) -> None:
    class SilentTranscriber:
        def transcribe(self, _path: Path, _field: FieldName | str) -> str:
            return ""

    spool = Spool(app_config.paths.spool, app_config.practice.timezone)
    call = spool.create_call(CallType.PRESCRIPTION, "+4923311234", "rezept")
    audio = call.begin_audio(FieldName.MEDICATION, "medikament-01.wav")
    audio.write_bytes(b"RIFF" + b"0" * 100)
    call.set_audio_record_status("medikament-01.wav", "DTMF", True)
    call.add_error("TEST_ERROR", "test", "Technischer Testfehler")
    spool.finish_recording(call, "aufgelegt_oder_abgebrochen")
    claimed = spool.claim_next()
    assert claimed is not None

    Worker(app_config, transcriber=SilentTranscriber()).process(
        WorkingCall(claimed.path, app_config.practice.timezone)
    )

    assert len(list(app_config.telepraxis.output_directory.glob("*_error_*.json.enc"))) == 1


def test_output_failure_marks_worker_unready_and_keeps_call(app_config) -> None:
    spool = Spool(app_config.paths.spool, app_config.practice.timezone)
    call = spool.create_call(CallType.APPOINTMENT, "+4923311234", "termin")
    reason = call.begin_audio(FieldName.REASON, "grund.wav")
    reason.write_bytes(b"RIFF" + b"0" * 100)
    spool.finish_recording(call, "abgeschlossen")
    claimed = spool.claim_next()
    assert claimed is not None
    worker = Worker(app_config, transcriber=FakeTranscriber())

    def fail_output(_payload, _basename):
        raise EncryptionError("Ausgabeverzeichnis nicht erreichbar")

    worker.encryptor.write_payload = fail_output
    worker.process(WorkingCall(claimed.path, app_config.practice.timezone))
    assert len(tuple(spool.calls(CallState.QUEUE))) == 1
    health = (app_config.paths.runtime / "whisper-health.json").read_text(encoding="utf-8")
    assert '"ready": false' in health


@pytest.mark.parametrize("commander_ip", ["", "192.0.2.1"])
@pytest.mark.parametrize("outcome", ["Text", "", TypeError("metadata_errors")])
def test_worker_checks_local_speech_before_accepting_calls(app_config, monkeypatch, commander_ip, outcome):
    config = replace(app_config, whisper=replace(app_config.whisper, commander_ip=commander_ip))
    worker = Worker(config)
    events = []

    def transcribe(path, field):
        assert field == FieldName.REASON
        with wave.open(str(path), "rb") as wav:
            assert wav.getnframes() > wav.getframerate()
        assert not worker.heartbeat.ready
        events.append("local")
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    def poll():
        assert worker.heartbeat.ready
        events.append("ready")
        worker.stop_event.set()
        return None

    monkeypatch.setattr("kienzlefon.worker.FasterWhisperTranscriber",
                        lambda config: SimpleNamespace(transcribe=transcribe))
    monkeypatch.setattr(worker, "_install_signal_handlers", lambda: None)
    monkeypatch.setattr(worker, "_claim_next_if_admitted", poll)
    if outcome == "Text":
        worker.run()
        assert events == ["local", "ready"]
    else:
        with pytest.raises((TypeError, RuntimeError), match="metadata_errors|Selbsttest"):
            worker.run()
        assert events == ["local"]
        health = json.loads(worker.heartbeat.path.read_text())
        assert health["ready"] is False and health["last_error"]


def test_faster_whisper_routes_fields_and_loads_unique_models_once(app_config) -> None:
    created: list[FakeWhisperModel] = []

    class FakeWhisperModel:
        def __init__(self, model_name: str, **options) -> None:
            self.model_name = model_name
            self.options = options
            self.calls: list[dict] = []
            created.append(self)

        def transcribe(self, path: str, **options):
            self.calls.append({"path": path, **options})
            return [SimpleNamespace(text=" Ergebnis. ")], None

    transcriber = FasterWhisperTranscriber(app_config, model_factory=FakeWhisperModel)
    audio = app_config.paths.spool / "feld.wav"

    assert transcriber.transcribe(audio, FieldName.FIRST_NAME) == "Ergebnis."
    assert transcriber.transcribe(audio, FieldName.LAST_NAME) == "Ergebnis."
    assert transcriber.transcribe(audio, FieldName.MEDICATION) == "Ergebnis."
    assert transcriber.transcribe(audio, FieldName.CONCERN) == "Ergebnis."

    assert [model.model_name for model in created] == ["large-v3-turbo", "large-v3"]
    models = {model.model_name: model for model in created}
    assert len(models["large-v3"].calls) == 2
    assert len(models["large-v3-turbo"].calls) == 2
    first_name_call = models["large-v3"].calls[0]
    last_name_call = models["large-v3"].calls[1]
    medication_call = models["large-v3-turbo"].calls[0]
    assert first_name_call["language"] == "de"
    assert first_name_call["task"] == "transcribe"
    assert first_name_call["beam_size"] == 5
    assert first_name_call["initial_prompt"] == (
        "Es folgt ausschließlich der Vorname einer Person."
    )
    assert last_name_call["initial_prompt"] == (
        "Es folgt ausschließlich der Familienname einer Person."
    )
    assert medication_call["initial_prompt"] == (
        "Es folgt eine Medikamentenangabe mit Medikamentenname oder Wirkstoff, "
        "Wirkstärke und Packungsgröße."
    )
    assert models["large-v3-turbo"].calls[1]["initial_prompt"] is None


@pytest.fixture
def commander_call(app_config, tmp_path, monkeypatch):
    app_config.source.write_text(
        app_config.source.read_text().replace('commander_ip = ""', 'commander_ip = "192.0.2.42"')
    )
    path = tmp_path / "grund.wav"
    with wave.open(str(path), "wb") as wav:
        wav.setparams((1, 2, 8000, 0, "NONE", ""))
        wav.writeframes(b"\x00\x00\x00\x20\x00\x00\x00\xe0" * 200)
    local = MagicMock()
    local.transcribe.return_value = "lokal"
    connect = MagicMock()
    monkeypatch.setattr("kienzlefon.worker.http.client.HTTPConnection", connect)
    return CommanderTranscriber(app_config, local), path, connect


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg fehlt")
def test_commander_resamples_only_the_upload_and_keeps_original_for_fallback(commander_call):
    transcriber, path, connect = commander_call
    original = path.read_bytes()
    response = connect.return_value.getresponse.return_value.__enter__.return_value
    response.status = 200
    response.read.return_value = b'{"text":"vom Commander"}'
    assert transcriber.transcribe(path, FieldName.REASON) == "vom Commander"
    transcriber.fallback.transcribe.assert_not_called()
    method, url, body, headers = connect.return_value.request.call_args.args
    assert (method, url) == ("POST", "/v1/asr/final-block")
    message = BytesParser(policy=policy.default).parsebytes(
        f"Content-Type: {headers['Content-Type']}\r\n\r\n".encode() + body
    )
    language, upload = message.iter_parts()
    assert language.get_payload(decode=True) == b"de"
    assert upload.get_filename() == "audio.wav"
    with wave.open(io.BytesIO(upload.get_payload(decode=True)), "rb") as wav:
        assert (wav.getframerate(), wav.getnchannels(), wav.getsampwidth()) == (16000, 1, 2)
        assert wav.getnframes() == 1600
        samples = wav.readframes(wav.getnframes())
        assert len(samples) == 3200 and any(samples)
    assert path.read_bytes() == original

    response.status = 502
    assert transcriber.transcribe(path, FieldName.REASON) == "lokal"
    transcriber.fallback.transcribe.assert_called_once_with(path, FieldName.REASON)
    assert path.read_bytes() == original


def test_commander_conversion_timeout_uses_original_without_upload(commander_call, monkeypatch):
    transcriber, path, connect = commander_call
    original = path.read_bytes()
    monkeypatch.setattr(
        "subprocess.run", MagicMock(side_effect=subprocess.TimeoutExpired("ffmpeg", 5))
    )
    assert transcriber.transcribe(path, FieldName.REASON) == "lokal"
    connect.assert_not_called()
    transcriber.fallback.transcribe.assert_called_once_with(path, FieldName.REASON)
    assert path.read_bytes() == original


def test_commander_size_limit_includes_resampled_audio(commander_call, monkeypatch):
    transcriber, path, connect = commander_call
    # The input fits, but the resampled PCM plus its WAV header is one byte too large.
    monkeypatch.setattr("kienzlefon.worker.COMMANDER_AUDIO_LIMIT", 44 + 1600 * 2 - 1)
    convert = MagicMock()
    monkeypatch.setattr("subprocess.run", convert)
    assert transcriber.transcribe(path, FieldName.REASON) == "lokal"
    convert.assert_not_called()
    connect.assert_not_called()
    transcriber.fallback.transcribe.assert_called_once_with(path, FieldName.REASON)


def test_commander_outage_falls_back_with_the_original_audio_and_field(app_config, tmp_path, monkeypatch):
    app_config.source.write_text(app_config.source.read_text().replace('commander_ip = ""', 'commander_ip = "192.0.2.42"'))
    wav = tmp_path / "namen.wav"
    wav.write_bytes(b"synthetischer test")
    local = SimpleNamespace(transcribe=lambda path, field: f"{path.name}:{field.value}")
    transcriber = CommanderTranscriber(app_config, local)
    monkeypatch.setattr(transcriber, "_transcribe", lambda path: "Commander-Text")
    assert transcriber.transcribe(wav, FieldName.FIRST_NAME) == "Commander-Text"

    def timeout(path):
        raise TimeoutError

    monkeypatch.setattr(transcriber, "_transcribe", timeout)
    assert transcriber.transcribe(wav, FieldName.FIRST_NAME) == "namen.wav:vorname"
