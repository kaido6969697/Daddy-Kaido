"""Agent manifest, MCP permissions/workspace guard, pluginkit package/verify/scaffold."""

from __future__ import annotations

from pathlib import Path

from daddykaido.agent.manifest import build_agent_manifest
from daddykaido.agent.permissions import is_path_allowed, secrets_check, check_tool_allowed
from daddykaido.agent.mcp_server import mcp_tools, handle_tool
from daddykaido.config import AppConfig
from daddykaido.pluginkit.scaffold import scaffold_plugin, scaffold_skill_pack
from daddykaido.pluginkit.package import package_plugin
from daddykaido.pluginkit.install import verify_and_install

def cfg_at(tmp_path: Path) -> AppConfig:
    c=AppConfig(workspace_dir=tmp_path/"ws", sqlite_path=tmp_path/"db.sqlite3")
    c.ensure_workspace()
    return c

def test_manifest_structure():
    m=build_agent_manifest()
    assert "version" in m and "commands" in m and "cli" in m and "workflows" in m and "error_codes" in m
    assert "agent_loop" in m

def test_mcp_tools_readonly_default():
    tools=mcp_tools(allow_write=False)
    names=[t["name"] for t in tools]
    assert "providers_status" in names and "describe_commands" in names
    assert "make_video" not in names
    tools2=mcp_tools(allow_write=True)
    assert "make_video" in [t["name"] for t in tools2]

def test_mcp_workspace_guard(tmp_path):
    cfg=cfg_at(tmp_path)
    ok,msg=check_tool_allowed("make_video", allow_write=False)
    assert not ok
    ok2,_=check_tool_allowed("make_video", allow_write=True)
    assert ok2
    # path outside workspace blocked
    res=handle_tool("make_video", {"project": "/etc/passwd"}, allow_write=True)
    assert res["ok"] is False

def test_mcp_no_secrets_leak():
    payload=secrets_check({"api_key":"sk-secret","name":"foo"})
    assert payload["api_key"]=="[REDACTED]"
    assert payload["name"]=="foo"

def test_mcp_handle_providers_status(tmp_path):
    cfg=cfg_at(tmp_path)
    res=handle_tool("providers_status", {}, allow_write=False)
    assert res["ok"] is True

def test_scaffold_and_package(tmp_path):
    cfg=cfg_at(tmp_path)
    dest=scaffold_plugin("source", "test_plugin_synth", tmp_path/"plugins")
    assert (dest/"plugin.yaml").is_file() and (dest/"plugin.py").is_file()
    # skill pack
    sp=scaffold_skill_pack("skill_demo", tmp_path/"skills")
    assert (sp/"skill_demo.md").is_file()
    # package
    out=tmp_path/"pkg.dkplugin"
    p=package_plugin(dest, out)
    assert p.is_file()
    # verify without confirm needs explicit
    res=verify_and_install(p, config=cfg, confirm=False)
    assert res["needs_confirm"] is True and "manifest" in res
    # with confirm installs
    res2=verify_and_install(p, config=cfg, confirm=True)
    assert res2["ok"] is True and "installed_to" in res2

def test_package_checksum_validation(tmp_path):
    import zipfile
    cfg=cfg_at(tmp_path)
    dest=scaffold_plugin("source","chk_plugin", tmp_path/"pl")
    out=tmp_path/"chk.dkplugin"
    package_plugin(dest, out)
    # corrupt checksums
    with zipfile.ZipFile(out,'a') as z:
        z.writestr("checksums.sha256", "badhash  plugin.yaml\n")
    try:
        verify_and_install(out, config=cfg, confirm=True)
        assert False, "should have failed checksum"
    except ValueError as e:
        assert "Checksum" in str(e)
