# kienzlefon tests
# Version: 2.4.0
# Changelog:
# - 2.4.0: Deaktivierte Ansagen bleiben fuer Vorschauen generierbar.
# - 2.3.2: Obsolete Hauptserver-Assistentenansage aus Katalog und Rendering entfernt.
# - 2.3: Assistentenansage und stabile Erweiterung des Ansagenkatalogs getestet.
# - 1.8.2: Notrufnummern als Woerter und Geburtstag in Fallbacks getestet.
# - 1.5: Zweistufige Normalisierung und 16-kHz-Masterqualitaet getestet.
# - 1.4: PIN-freien Katalog und Bereinigung entfernter Audiodateien getestet.
# - 1.3: Stabile Nummerierung und gemeinsame Telefonzeit am Wochenende getestet.
# - 1.2: Zusammengefasste Werktags- und Wochenendansagen getestet.
# - 1.1: Piper-Parameter, Pausenmarker und Praxisnamen-Ersetzung abgesichert.
# - 1.0: Dynamische Wochen- und Freigabetexte abgesichert.

from __future__ import annotations

import fcntl
import json
import math
import shutil
import struct
import subprocess
import wave
from dataclasses import replace
from datetime import time
from pathlib import Path

import pytest

from kienzlefon.config import (
    ConfigError,
    OverrideConfig,
    PromptConfig,
    TimeWindow,
    WeeklySchedule,
    load_config,
)
from kienzlefon.prompts import PROMPT_CATALOG, PromptGenerator, rendered_prompts, split_pause_markers


def test_disabling_five_keeps_practice_wording_for_rot_and_unrelated_prompts(app_config):
    custom = "Ärztliche KollegInnen drücken die 9."
    config = replace(app_config, prompts=replace(
        app_config.prompts, values={**app_config.prompts.values, "specialist_access": custom}
    ))
    original = rendered_prompts(config)
    keys = {**config.ivr_keys, "weitere": ""}
    current = rendered_prompts(replace(config, ivr_keys=keys))
    changed = {name for name in current if current[name] != original[name]}
    assert changed == {"menu_open", "menu_closed", "concern_types"}
    assert all("5" not in current[name] for name in changed)
    assert current["specialist_access"] == custom
    moved = rendered_prompts(replace(config, ivr_keys={**keys, "rot": "7"}))
    assert moved["specialist_access"].endswith("drücken Sie 7.")
    assert rendered_prompts(replace(config, ivr_keys=keys))["specialist_access"] == custom


def test_reorder_only_changes_the_menu_where_choices_move(app_config):
    order = app_config.menu_choices
    original = rendered_prompts(app_config)
    moved = rendered_prompts(replace(app_config, menu_choices=order[1:] + order[:1]))
    assert {name for name in original if moved[name] != original[name]} == {"menu_open"}


@pytest.mark.parametrize("explicit", [True, False])
def test_manual_rot_recording_only_blocks_changes_to_its_own_key(app_config, explicit):
    recording = app_config.tts.upload_directory / "specialist_access.wav16"
    recording.parent.mkdir(parents=True, exist_ok=True)
    recording.write_bytes(b"recording")
    text = app_config.source.read_text().replace('weitere = "5"', 'weitere = ""')
    if explicit:
        text += '\n[ansagen_quellen]\nspecialist_access = "manuell"\n'
    app_config.source.write_text(text)
    config = load_config(app_config.source)
    assert config.ivr_keys["weitere"] == ""
    assert PromptGenerator(config)._manual_source("specialist_access") == recording
    app_config.source.write_text(text.replace('rot = "9"', 'rot = "7"'))
    with pytest.raises(ConfigError, match="Tastenansage specialist_access"):
        load_config(app_config.source)


def test_rendered_prompts_contain_released_texts(app_config) -> None:
    prompts = rendered_prompts(app_config)
    assert "Praxisname" in prompts["greeting_closed"]
    assert "eins eins zwei" in prompts["emergency"]
    assert "112" not in prompts["emergency"]
    assert "eins eins sechs, eins eins sieben" in prompts["urgent_help"]
    assert "116117" not in prompts["urgent_help"]
    assert "drücken Sie 6" in prompts["opening_hours_choice"]
    assert prompts["menu_intro"].startswith("Bitte wählen Sie nun durch Tastendruck")
    assert "An Wochenenden ist die Praxis geschlossen" in prompts["opening_hours"]
    assert prompts["completed"] == "Vielen Dank und bis bald!"
    assert "Geburtstag" in prompts["no_selection_closed"]
    assert "Geburtstag" in prompts["personal_data_fallback"]
    assert "Geburtsdatum" not in prompts["no_selection_closed"]
    assert "Geburtsdatum" not in prompts["personal_data_fallback"]
    assert "ai_assistant_intro" not in prompts


def test_additional_phone_hours_text_is_part_of_rendered_prompt(app_config) -> None:
    text = app_config.source.read_text(encoding="utf-8")
    text = text.replace(
        'phone_hours = ""',
        'phone_hours = "Bitte versuchen Sie es später erneut."',
        1,
    )
    app_config.source.write_text(text, encoding="utf-8")

    prompt = rendered_prompts(load_config(app_config.source))["phone_hours"]

    assert prompt.endswith("Bitte versuchen Sie es später erneut.")


def test_practice_name_is_replaced_in_every_prompt(app_config) -> None:
    values = dict(app_config.prompts.values)
    values["invalid"] = "Bitte melden Sie sich bei {praxisname}."
    config = replace(app_config, prompts=PromptConfig(values))
    assert rendered_prompts(config)["invalid"] == "Bitte melden Sie sich bei Praxisname."


def test_common_weekday_times_and_closed_weekend_are_summarized(app_config) -> None:
    morning = TimeWindow(time(8), time(12))
    monday_afternoon = TimeWindow(time(14), time(17))
    wednesday_afternoon = TimeWindow(time(15), time(18))
    opening = WeeklySchedule(
        (
            (morning, monday_afternoon),
            (morning,),
            (morning, wednesday_afternoon),
            (morning,),
            (morning,),
            (),
            (),
        )
    )
    phone_window = (TimeWindow(time(8), time(10)),)
    phone = WeeklySchedule((phone_window,) * 5 + ((), ()))
    config = replace(app_config, opening_hours=opening, phone_hours=phone)
    prompts = rendered_prompts(config)

    assert "Jeden Werktag vormittags von 8 Uhr bis 12 Uhr." in prompts["opening_hours"]
    assert "Montag nachmittags von 14 Uhr bis 17 Uhr." in prompts["opening_hours"]
    assert "Dienstag nachmittags" not in prompts["opening_hours"]
    assert "An Wochenenden ist die Praxis geschlossen." in prompts["opening_hours"]
    assert "Unsere Telefonzeiten sind werktäglich von 8 Uhr bis 10 Uhr." in prompts["phone_hours"]
    assert "Am Wochenende sind wir telefonisch nicht erreichbar." in prompts["phone_hours"]


def test_prompt_catalog_keeps_released_numbers(app_config) -> None:
    assert PROMPT_CATALOG[0] == "appointment"
    assert PROMPT_CATALOG[35] == "whisper_failure"
    assert PROMPT_CATALOG[36] == "blocked_destination"
    assert PROMPT_CATALOG[37] == "admin_main"
    assert PROMPT_CATALOG[57] == "webadmin_record_discarded"
    assert PROMPT_CATALOG[61] == "queue_callswaiting"
    assert PROMPT_CATALOG[-3:] == ("callback_direct", "callback_full", "callback_timeout")
    assert PROMPT_CATALOG[-6:-3] == ("queue_digit_milliards", "more_concern", "concern_types")
    assert "ai_assistant_intro" not in PROMPT_CATALOG
    assert "admin_pin" not in PROMPT_CATALOG
    assert "Override" not in rendered_prompts(app_config)["admin_special_menu"]


def test_removed_prompt_outputs_are_cleaned(app_config, monkeypatch) -> None:
    generator = PromptGenerator(app_config)
    generator.manifest_path.parent.mkdir(parents=True, exist_ok=True)
    current_text = "Aktuelles Menue"
    current_digest = generator._digest("admin_main", current_text)
    generator.manifest_path.write_text(
        json.dumps(
            {
                "prompts": {
                    "admin_main": {"sha256": current_digest},
                    "admin_pin": {"sha256": "alt"},
                }
            }
        ),
        encoding="utf-8",
    )
    obsolete = [app_config.paths.prompt_masters / "admin_pin.wav"] + [
        app_config.paths.prompts / f"admin_pin.{suffix}"
        for suffix in ("sln16", "g722", "alaw", "ulaw")
    ]
    for path in obsolete:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"alt")
    monkeypatch.setattr("kienzlefon.prompts.rendered_prompts", lambda _config: {"admin_main": current_text})
    monkeypatch.setattr(generator, "_outputs_exist", lambda _name: True)

    assert generator.generate() == (0, 1)
    assert not any(path.exists() for path in obsolete)
    manifest = json.loads(generator.manifest_path.read_text(encoding="utf-8"))
    assert "admin_pin" not in manifest["prompts"]


def test_piper_receives_configured_length_scale(app_config, tmp_path: Path) -> None:
    generator = PromptGenerator(replace(app_config, tts=replace(app_config.tts, engine="piper")))
    commands: list[list[str]] = []

    def capture_first_command(command: list[str], _message: str) -> None:
        commands.append(command)
        raise RuntimeError("Piper-Aufruf erfasst")

    generator._run = capture_first_command  # type: ignore[method-assign]
    staging = tmp_path / "staging"
    staging.mkdir()

    with pytest.raises(RuntimeError, match="Piper-Aufruf erfasst"):
        generator._generate_one("test", "Testansage", staging)

    index = commands[0].index("--length-scale")
    assert commands[0][index + 1] == "1.3"
    index = commands[0].index("--sentence-silence")
    assert commands[0][index + 1] == "0.8"


def test_qwen_receives_allowlisted_global_voice_and_language(app_config, tmp_path: Path) -> None:
    generator_path = tmp_path / "kienzlefon-qwen3-tts-generate"
    generator_path.write_text("#!/bin/sh\n# kienzlefon-worker.service\n", encoding="utf-8")
    generator_path.chmod(0o755)
    config = replace(
        app_config,
        tts=replace(
            app_config.tts,
            engine="qwen",
            qwen_voice="serena",
            qwen_generator=generator_path,
        ),
    )
    command = PromptGenerator(config)._qwen_command("Testansage", tmp_path / "test.wav")

    assert command == [
        str(generator_path),
        "--text",
        "Testansage",
        "--speaker",
        "serena",
        "--language",
        "German",
        "--seed",
        "42",
        "--output",
        str(tmp_path / "test.wav"),
    ]


def test_unchanged_qwen_prompts_are_not_synthesized(app_config, monkeypatch) -> None:
    generator_path = app_config.source.parent / "kienzlefon-qwen3-tts-generate"
    generator_path.write_text("#!/bin/sh\n# kienzlefon-worker.service\n", encoding="utf-8")
    generator_path.chmod(0o755)
    config = replace(
        app_config,
        tts=replace(app_config.tts, engine="qwen", qwen_generator=generator_path),
    )
    generator = PromptGenerator(config)
    rendered = {"greeting_open": "Unverändert"}
    digest = generator._digest("greeting_open", rendered["greeting_open"])
    generator.manifest_path.parent.mkdir(parents=True, exist_ok=True)
    generator.manifest_path.write_text(
        json.dumps(
            {
                "tts_identity": generator._tts_identity(),
                "prompts": {"greeting_open": {"sha256": digest}},
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr("kienzlefon.prompts.rendered_prompts", lambda _config: rendered)
    monkeypatch.setattr(generator, "_outputs_exist", lambda _name: True)
    monkeypatch.setattr(
        generator,
        "_generate_one",
        lambda *_args: (_ for _ in ()).throw(AssertionError("Qwen darf nicht starten")),
    )

    assert generator.generate() == (0, 1)


def test_targeted_qwen_regeneration_advances_only_selected_variant(
    app_config, monkeypatch
) -> None:
    generator_path = app_config.source.parent / "kienzlefon-qwen3-tts-generate"
    generator_path.write_text("#!/bin/sh\n# kienzlefon-worker.service\n", encoding="utf-8")
    generator_path.chmod(0o755)
    config = replace(
        app_config,
        tts=replace(app_config.tts, engine="qwen", qwen_generator=generator_path),
    )
    generator = PromptGenerator(config)
    rendered = {
        "first_name": "Bitte nennen Sie Ihren Vornamen.",
        "specialist_agent": "Anruf von Fachstelle.",
    }
    generator.manifest_path.parent.mkdir(parents=True, exist_ok=True)
    generator.manifest_path.write_text(
        json.dumps(
            {
                "tts_identity": generator._tts_identity(),
                "prompts": {
                    name: {"sha256": generator._digest(name, text), "text": text}
                    for name, text in rendered.items()
                },
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr("kienzlefon.prompts.rendered_prompts", lambda _config: rendered)
    monkeypatch.setattr(generator, "_outputs_exist", lambda _name: True)
    generated: list[tuple[str, int | None]] = []

    def generate_one(
        name: str,
        _text: str,
        staging: Path,
        *,
        qwen_seed: int | None = None,
    ) -> None:
        generated.append((name, qwen_seed))
        master = staging / "masters" / f"{name}.wav"
        master.parent.mkdir(parents=True, exist_ok=True)
        master.write_bytes(b"wav")
        for suffix in ("sln16", "g722", "alaw", "ulaw"):
            prompt = staging / "prompts" / f"{name}.{suffix}"
            prompt.parent.mkdir(parents=True, exist_ok=True)
            prompt.write_bytes(suffix.encode("ascii"))

    monkeypatch.setattr(generator, "_generate_one", generate_one)

    assert generator.generate(
        force=True,
        only={"first_name"},
        new_qwen_variant=True,
    ) == (1, 0)
    assert generated == [("first_name", 43)]
    first_manifest = json.loads(generator.manifest_path.read_text(encoding="utf-8"))
    assert first_manifest["prompts"]["first_name"]["qwen_variant"] == 1
    assert "qwen_variant" not in first_manifest["prompts"]["specialist_agent"]

    assert generator.generate(
        force=True,
        only={"first_name"},
        new_qwen_variant=True,
    ) == (1, 0)
    assert generated[-1] == ("first_name", 44)
    second_manifest = json.loads(generator.manifest_path.read_text(encoding="utf-8"))
    assert second_manifest["prompts"]["first_name"]["qwen_variant"] == 2

    assert generator.generate() == (0, 2)
    assert generated == [("first_name", 43), ("first_name", 44)]


def test_targeted_scheduled_qwen_regeneration_uses_new_variant(
    app_config, monkeypatch
) -> None:
    generator_path = app_config.source.parent / "kienzlefon-qwen3-tts-generate"
    generator_path.write_text("#!/bin/sh\n# kienzlefon-worker.service\n", encoding="utf-8")
    generator_path.chmod(0o755)
    preset_id = "1" * 32
    preset_directory = app_config.paths.prompt_masters / "sonderansagen" / preset_id
    preset_directory.mkdir(parents=True)
    tts_path = preset_directory / "tts.wav"
    tts_path.write_bytes(b"old-tts")
    scheduled = OverrideConfig(
        active=True,
        announcement="Geplante Ansage.",
        block_phone_hours=False,
        expires_at=None,
        position="statt_begruessung",
        identifier=preset_id,
        name="Planung",
        source="tts",
        tts_path=tts_path,
    )
    config = replace(
        app_config,
        scheduled_overrides=(scheduled,),
        tts=replace(app_config.tts, engine="qwen", qwen_generator=generator_path),
    )
    generator = PromptGenerator(config)
    rendered = {scheduled.prompt_name: scheduled.announcement}
    generator.manifest_path.parent.mkdir(parents=True, exist_ok=True)
    generator.manifest_path.write_text(
        json.dumps(
            {
                "tts_identity": generator._tts_identity(),
                "prompts": {
                    scheduled.prompt_name: {
                        "sha256": generator._digest(
                            scheduled.prompt_name, scheduled.announcement
                        ),
                        "text": scheduled.announcement,
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr("kienzlefon.prompts.rendered_prompts", lambda _config: rendered)
    monkeypatch.setattr(generator, "_outputs_exist", lambda _name: True)
    seeds: list[int | None] = []

    def synthesize(
        _text: str,
        output: Path,
        _name: str,
        *,
        qwen_seed: int | None = None,
    ) -> None:
        seeds.append(qwen_seed)
        output.write_bytes(b"new-tts")

    def generate_one(
        name: str,
        _text: str,
        staging: Path,
        *,
        qwen_seed: int | None = None,
    ) -> None:
        assert qwen_seed == 43
        master = staging / "masters" / f"{name}.wav"
        master.parent.mkdir(parents=True, exist_ok=True)
        master.write_bytes(b"wav")
        for suffix in ("sln16", "g722", "alaw", "ulaw"):
            prompt = staging / "prompts" / f"{name}.{suffix}"
            prompt.parent.mkdir(parents=True, exist_ok=True)
            prompt.write_bytes(suffix.encode("ascii"))

    monkeypatch.setattr(generator, "synthesize_text_file", synthesize)
    monkeypatch.setattr(generator, "_generate_one", generate_one)

    assert generator.generate(
        force=True,
        only={scheduled.prompt_name},
        new_qwen_variant=True,
    ) == (1, 0)
    assert seeds == [43]
    assert tts_path.read_bytes() == b"new-tts"
    manifest = json.loads(generator.manifest_path.read_text(encoding="utf-8"))
    assert manifest["prompts"][scheduled.prompt_name]["qwen_variant"] == 1
    assert generator.generate() == (0, 1)


def test_parallel_prompt_generation_is_rejected(app_config) -> None:
    app_config.paths.prompt_masters.mkdir(parents=True, exist_ok=True)
    lock_path = app_config.paths.prompt_masters / ".generation.lock"
    with lock_path.open("a+b") as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        with pytest.raises(RuntimeError, match="andere Ansagenerzeugung"):
            PromptGenerator(app_config).generate()


def test_prompt_generation_reports_plan_and_current_announcement(
    app_config, monkeypatch
) -> None:
    events: list[dict[str, object]] = []
    generator = PromptGenerator(app_config, progress=events.append)
    monkeypatch.setattr(
        "kienzlefon.prompts.rendered_prompts",
        lambda _config: {"greeting_open": "Neue Begrüßung"},
    )

    def generate_one(name: str, _text: str, staging: Path) -> None:
        master = staging / "masters" / f"{name}.wav"
        master.parent.mkdir(parents=True, exist_ok=True)
        master.write_bytes(b"wav")
        for suffix in ("sln16", "g722", "alaw", "ulaw"):
            prompt = staging / "prompts" / f"{name}.{suffix}"
            prompt.parent.mkdir(parents=True, exist_ok=True)
            prompt.write_bytes(suffix.encode("ascii"))

    monkeypatch.setattr(generator, "_generate_one", generate_one)

    assert generator.generate() == (1, 0)
    assert [(event["phase"], event["current"], event["total"]) for event in events] == [
        ("plan", 0, 1),
        ("generate", 1, 1),
        ("complete", 1, 1),
    ]
    assert events[1]["name"] == "greeting_open"


def test_qwen_batch_stops_and_restores_worker_only_once(
    app_config, monkeypatch
) -> None:
    config = replace(app_config, tts=replace(app_config.tts, engine="qwen"))
    generator = PromptGenerator(config)
    actions: list[str] = []
    monkeypatch.setattr("kienzlefon.prompts.shutil.which", lambda _name: "/bin/systemctl")
    monkeypatch.setattr("kienzlefon.prompts.os.geteuid", lambda: 0)
    monkeypatch.setattr(
        "kienzlefon.prompts.subprocess.run",
        lambda *_args, **_kwargs: subprocess.CompletedProcess([], 0, b"", b""),
    )
    monkeypatch.setattr("kienzlefon.prompts.worker_is_healthy", lambda *_args: True)
    monkeypatch.setattr(generator, "_worker_heartbeat_matches_service", lambda _path: True)

    def systemctl(action: str, *, timeout: int):
        assert timeout == 90
        actions.append(action)
        return subprocess.CompletedProcess([], 0, b"", b"")

    monkeypatch.setattr(generator, "_run_systemctl", systemctl)

    with generator._qwen_maintenance(True):
        assert (config.paths.runtime / "tts-maintenance").is_file()
        with generator._qwen_maintenance(True):
            assert (config.paths.runtime / "tts-maintenance").is_file()

    assert actions == ["stop", "start"]
    assert not (config.paths.runtime / "tts-maintenance").exists()


def test_normalization_creates_loud_wav16_without_clipping(app_config, tmp_path: Path) -> None:
    if shutil.which("ffmpeg") is None:
        pytest.skip("ffmpeg fehlt")
    source = tmp_path / "quiet.wav"
    output = tmp_path / "normalized.wav16"
    sample_rate = 16000
    frames = b"".join(
        struct.pack("<h", int(300 * math.sin(2 * math.pi * 440 * index / sample_rate)))
        for index in range(sample_rate * 2)
    )
    with wave.open(str(source), "wb") as wav_file:
        wav_file.setnchannels(1)
        wav_file.setsampwidth(2)
        wav_file.setframerate(sample_rate)
        wav_file.writeframes(frames)

    generator = PromptGenerator(app_config)
    generator.normalize_audio(source, output, "normalisierungstest")
    with wave.open(str(output), "rb") as wav_file:
        assert wav_file.getframerate() == 16000
        assert wav_file.getnchannels() == 1
        assert wav_file.getsampwidth() == 2
    analysis = generator._run_capture(
        [
            "ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "info", "-i", str(output),
            "-af", "loudnorm=I=-19:LRA=7:TP=-2:print_format=json", "-f", "null", "-",
        ],
        "Kontrollmessung fehlgeschlagen",
    )
    measured = generator._parse_loudnorm(analysis.stderr, "normalisierungstest")
    assert -19.5 <= float(measured["input_i"]) <= -18.5
    assert float(measured["input_tp"]) <= -1.8


def test_wav16_manual_source_has_precedence(app_config) -> None:
    app_config.tts.upload_directory.mkdir(parents=True, exist_ok=True)
    wav = app_config.tts.upload_directory / "greeting_open.wav"
    wav16 = app_config.tts.upload_directory / "greeting_open.wav16"
    wav.write_bytes(b"alt")
    wav16.write_bytes(b"neu")
    assert PromptGenerator(app_config)._manual_source("greeting_open") == wav16


def test_pause_marker_parser_rejects_malformed_marker() -> None:
    assert split_pause_markers("Guten Tag.{pause:800}Bitte wählen Sie.") == [
        "Guten Tag.",
        800,
        "Bitte wählen Sie.",
    ]
    with pytest.raises(ValueError, match="Ungueltiger Pausenmarker"):
        split_pause_markers("Guten Tag.{pause:abc}Weiter.")


def test_pause_marker_inserts_exact_silence(tmp_path: Path) -> None:
    first = tmp_path / "first.wav"
    second = tmp_path / "second.wav"
    output = tmp_path / "joined.wav"
    for path in (first, second):
        with wave.open(str(path), "wb") as wav_file:
            wav_file.setnchannels(1)
            wav_file.setsampwidth(2)
            wav_file.setframerate(8000)
            wav_file.writeframes(b"\x01\x00" * 80)

    PromptGenerator._join_with_pauses(
        ["Erster Satz.", 1000, "Zweiter Satz."],
        {0: first, 2: second},
        output,
        "test",
    )

    with wave.open(str(output), "rb") as result:
        assert result.getnframes() == 80 + 8000 + 80
