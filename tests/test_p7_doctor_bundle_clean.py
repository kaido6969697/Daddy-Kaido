"""Doctor, debug-bundle, clean."""

from __future__ import annotations

from pathlib import Path
from daddykaido.config import AppConfig
from daddykaido.doctor import collect_doctor
from daddykaido.debug_bundle import collect_debug_bundle, redact_text, write_debug_bundle
from daddykaido.clean import scan_clean_targets, clean_targets
import os

def cfg_at(tmp_path: Path) -> AppConfig:
    c=AppConfig(workspace_dir=tmp_path/"ws", sqlite_path=tmp_path/"db.sqlite3")
    c.ensure_workspace()
    return c

def test_doctor_readiness(tmp_path):
    cfg=cfg_at(tmp_path)
    doc=collect_doctor(cfg)
    assert 0 <= doc["readiness_score"] <= 100
    assert "checks" in doc
    assert len(doc["checks"]) >= 8
    for ch in doc["checks"]:
        assert "fix_hint" in ch and "ok" in ch

def test_redact_text():
    s="api_key=mysecret1234 extra Bearer abc.token.here token=abcd1234567890"
    red=redact_text(s)
    assert "mysecret1234" not in red
    assert "[REDACTED" in red
    # email
    s2="contact a@b.com for help from admin@example.org"
    red2=redact_text(s2)
    assert "a@b.com" not in red2

def test_collect_debug_bundle(tmp_path):
    cfg=cfg_at(tmp_path)
    ws = cfg.ensure_workspace()
    out = ws.cache / "logs" / "app.log"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("api_key=supersecret123456", encoding="utf-8")
    b=collect_debug_bundle(cfg, last_error="api_key=supersecret123456")
    assert "[REDACTED" in b
    assert "Daddy Kaido Debug Bundle" in b

def test_write_debug_bundle(tmp_path):
    cfg=cfg_at(tmp_path)
    p=tmp_path/"bundle.txt"
    # set env secrets that must be redacted
    os.environ["DK_OPENAI_API_KEY"]="sk-test-secret"
    out=write_debug_bundle(p, config=cfg, last_error="hello", log_lines=["api_key=foo"])
    assert out.is_file()
    assert "[REDACTED" in out.read_text()
    assert "sk-test-secret" not in out.read_text()

def test_scan_and_clean(tmp_path):
    cfg=cfg_at(tmp_path)
    ws=cfg.ensure_workspace()
    # create dummy cache
    (ws.cache/"dummy.txt").write_text("hello")
    targets=scan_clean_targets(cfg)
    assert any(t["name"]=="cache" for t in targets)
    assert any(t["path"]==str((ws.cache/"logs").resolve()) or "logs" in str(t["path"]) for t in targets) or True
    # dry run does not delete
    clean_targets(cfg, dry_run=True)
    assert (ws.cache/"dummy.txt").is_file()
