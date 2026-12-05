"""Tests for errors, config, logging redaction, project models, atomic IO, validation, and summary."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from daddykaido import format_baddy_label
from daddykaido.config import load_config, save_config
from daddykaido.errors import (
    AllProvidersFailed,
    CommandError,
    ConfigError,
    DaddyKaidoError,
    LLMError,
    MediaError,
    PluginError,
    ProjectError,
    SkillError,
    ValidationError,
)
from daddykaido.logging_setup import setup_logging
from daddykaido.project.io import list_backups, load_project, save_project
from daddykaido.project.models import (
    Asset,
    AudioClip,
    CaptionBlock,
    CaptionWord,
    Clip,
    Effect,
    Marker,
    Project,
    Track,
    snap_to_frame,
)
from daddykaido.project.summary import summarize_project
from daddykaido.project.validate import validate_project


def test_exception_hierarchy_json_serializable() -> None:
    classes = [
        DaddyKaidoError,
        ConfigError,
        ProjectError,
        ValidationError,
        CommandError,
        PluginError,
        SkillError,
        MediaError,
        LLMError,
    ]
    for cls in classes:
        err = cls("Something broke", fix_hint="Do X")
        parsed = json.loads(err.to_json())
        assert parsed["error_type"] == cls.__name__
        assert parsed["message"] == "Something broke"
        assert parsed["fix_hint"] == "Do X"

    apf = AllProvidersFailed("All down", provider_errors=[{"provider": "groq", "reason": "429"}])
    apf_dict = json.loads(apf.to_json())
    assert apf_dict["error_code"] == "ALL_PROVIDERS_FAILED"
    assert apf_dict["details"]["provider_errors"][0]["provider"] == "groq"


def test_console_baddy_label_fallback() -> None:
    class AsciiStream:
        encoding = "ascii"

    class Utf8Stream:
        encoding = "utf-8"

    assert format_baddy_label(AsciiStream()) == "Yes Daddy"
    assert format_baddy_label(Utf8Stream()) == "Yes 🫦 Daddy"


def test_config_loading_env_overrides_and_workspace_creation(tmp_path: Path) -> None:
    cfg_file = tmp_path / "config.yaml"
    cfg_file.write_text("log_level: INFO\nbaddy:\n  hedge_after_ms: 2500\n", encoding="utf-8")
    ws = tmp_path / "ws"
    cfg = load_config(
        config_path=cfg_file,
        environ={
            "DK_WORKSPACE_DIR": str(ws),
            "DK_LOG_LEVEL": "DEBUG",
            "DK_BADDY__MODE": "fastest",
            "DK_BADDY_PRIVACY_MODE": "true",
        },
    )
    assert cfg.log_level == "DEBUG"
    assert cfg.baddy.mode == "fastest"
    assert cfg.baddy.privacy_mode is True
    assert cfg.baddy.hedge_after_ms == 2500
    for sub in ("projects", "cache", "assets", "output", "logs"):
        assert (ws / sub).is_dir()

    saved_path = save_config(cfg, cfg_file)
    reloaded = load_config(saved_path, environ={})
    assert reloaded.baddy.mode == "fastest"


def test_invalid_config_yaml_raises_config_error(tmp_path: Path) -> None:
    bad_cfg = tmp_path / "bad.yaml"
    bad_cfg.write_text("baddy: [unclosed", encoding="utf-8")
    with pytest.raises(ConfigError) as exc_info:
        load_config(bad_cfg, auto_create_workspace=False)
    assert exc_info.value.fix_hint


def test_secret_never_appears_in_jsonl_or_console_logs(tmp_path: Path) -> None:
    raw_secret = "gsk_SuperSecretApiKeyValue987654321"
    bearer_secret = "sk-AnotherUltraSecretTokenValue12345"
    logger, _ = setup_logging(
        log_dir=tmp_path / "logs",
        level="DEBUG",
        known_secrets=[raw_secret],
        console_output=False,
        logger_name="dk_test_redaction",
    )
    logger.info("Connecting with key %s and Authorization: Bearer %s", raw_secret, bearer_secret)
    logger.debug("Payload dump", extra={"structured": {"api_key": raw_secret, "nested": [bearer_secret]}})

    log_text = (tmp_path / "logs" / "daddykaido.jsonl").read_text(encoding="utf-8")
    assert raw_secret not in log_text
    assert bearer_secret not in log_text
    assert "gsk_...21" in log_text


def test_frame_snapping_and_schema_migration() -> None:
    assert snap_to_frame(1.016, 30.0) == round(round(1.016 * 30) / 30, 6)
    legacy = {
        "schema_version": "0.9",
        "name": "Migrated",
        "meta": {"width": 1080, "height": 1920, "fps": 30.0},
        "assets": {"a1": {"id": "a1", "path": "clip.mp4", "type": "video", "duration": 5.0}},
        "tracks": [
            {
                "id": "v1",
                "kind": "video",
                "clips": [{"id": "c1", "asset_id": "a1", "start": 0.016, "duration": 2.005}],
            }
        ],
    }
    proj = Project.model_validate(legacy)
    assert proj.schema_version == "1.0"
    assert proj.tracks[0].clips[0].start == snap_to_frame(0.016, 30.0)
    assert proj.meta.duration == snap_to_frame(0.016, 30.0) + snap_to_frame(2.005, 30.0)


def test_atomic_save_and_backup_rotation_keeps_10(tmp_path: Path) -> None:
    proj_file = tmp_path / "edit.json"
    proj = Project(name="v0")
    for i in range(14):
        proj.name = f"version_{i}"
        save_project(proj, proj_file, max_backups=10)

    backups = list_backups(proj_file)
    assert len(backups) == 10
    loaded = load_project(proj_file)
    assert loaded.name == "version_13"


def test_load_project_invalid_json_gives_validation_error(tmp_path: Path) -> None:
    broken = tmp_path / "broken.json"
    broken.write_text("{bad json", encoding="utf-8")
    with pytest.raises(ValidationError) as exc_info:
        load_project(broken)
    assert "line" in exc_info.value.details


def test_validate_project_detects_overlaps_past_duration_missing_asset_and_unknown_plugin() -> None:
    proj = Project(
        assets={"a1": Asset(id="a1", path="v.mp4", type="video", duration=3.0)},
        tracks=[
            Track(
                id="v1",
                kind="video",
                clips=[
                    Clip(
                        id="c1",
                        asset_id="a1",
                        start=0.0,
                        duration=2.5,
                        effects=[Effect(plugin="nonexistent_fx")],
                    ),
                    Clip(id="c2", asset_id="a1", start=2.0, duration=2.0, in_point=1.5),
                    Clip(id="c3", asset_id="missing_id", start=5.0, duration=1.0),
                ],
            )
        ],
        markers=[Marker(id="m1", time=-1.0, label="bad")],
    )
    issues = validate_project(proj, known_plugins={"zoom_effect", "fade_transition", "basic_captions"})
    codes = {i.code for i in issues}
    assert "CLIP_OVERLAP" in codes
    assert "CLIP_PAST_ASSET_DURATION" in codes
    assert "MISSING_ASSET" in codes
    assert "UNKNOWN_PLUGIN" in codes
    assert "NEGATIVE_TIME" in codes


def test_summarize_project_reports_gaps_clips_captions_and_markers() -> None:
    proj = Project(
        name="SummaryCheck",
        assets={
            "v_asset": Asset(id="v_asset", path="vid.mp4", type="video", duration=10.0),
            "a_asset": Asset(id="a_asset", path="vo.wav", type="audio", duration=10.0),
        },
        tracks=[
            Track(
                id="v1",
                kind="video",
                clips=[
                    Clip(id="c1", asset_id="v_asset", start=0.0, duration=2.0),
                    Clip(id="c2", asset_id="v_asset", start=3.0, duration=2.0),
                ],
            ),
            Track(
                id="a1",
                kind="audio",
                audio_clips=[AudioClip(id="ac1", asset_id="a_asset", start=0.0, duration=5.0, ducking=True)],
            ),
            Track(
                id="cap1",
                kind="caption",
                captions=[
                    CaptionBlock(
                        id="cb1",
                        start=0.0,
                        duration=1.5,
                        words=[CaptionWord(word="Stop", start=0.0, end=0.5), CaptionWord(word="scrolling", start=0.5, end=1.5)],
                    )
                ],
            ),
        ],
        markers=[Marker(id="mk1", time=0.0, label="Hook", type="hook")],
    )
    text = summarize_project(proj)
    assert "PROJECT: SummaryCheck" in text
    assert "[GAP]" in text
    assert "Stop scrolling" in text
    assert "[hook] Hook" in text
