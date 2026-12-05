"""Scaffold generator for plugins and skill packs."""

from __future__ import annotations

from pathlib import Path
import textwrap


def scaffold_plugin(plugin_type: str, name: str, out_dir: Path) -> Path:
    """Create plugin scaffold with working test template."""
    dest = Path(out_dir) / name
    dest.mkdir(parents=True, exist_ok=True)
    plugin_yaml = textwrap.dedent(f"""\
        name: {name}
        type: {plugin_type}
        version: "0.1.0"
        description: "Scaffold for {name} ({plugin_type})"
        permissions:
          network_domains: []
          file_writes: ["workspace"]
          subprocess: false
    """)
    (dest / "plugin.yaml").write_text(plugin_yaml, encoding="utf-8")
    (dest / "plugin.py").write_text(textwrap.dedent(f"""\
        \"\"\"Plugin {name} ({plugin_type}).\"\"\"
        def register():
            return {{"name": "{name}", "type": "{plugin_type}"}}
    """), encoding="utf-8")
    (dest / "README.md").write_text(f"# {name}\n\nScaffold for {plugin_type} plugin.\n", encoding="utf-8")
    (dest / "test_plugin.py").write_text(textwrap.dedent("""\
        def test_scaffold():
            import pathlib
            assert (pathlib.Path(__file__).parent / "plugin.yaml").is_file()
    """), encoding="utf-8")
    return dest


def scaffold_skill_pack(name: str, out_dir: Path) -> Path:
    """Create .dkskill bundle (markdown skills)."""
    dest = Path(out_dir) / name
    dest.mkdir(parents=True, exist_ok=True)
    (dest / f"{name}.md").write_text(f"---\nname: {name}\n---\n\n# {name}\n\nSkill content here.\n", encoding="utf-8")
    return dest
