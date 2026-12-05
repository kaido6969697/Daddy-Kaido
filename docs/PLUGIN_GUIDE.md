# Plugin Guide

Plugin = zip `.dkplugin` with `plugin.yaml`, code, `checksums.sha256`, `permissions` block.

Permissions: `network_domains`, `file_writes`, `subprocess`.

Package: `daddykaido plugin package ./my_plugin ./my_plugin.dkplugin`
Install: `daddykaido plugin install ./my_plugin.dkplugin` (shows perms, requires --yes)
Scaffold: `daddykaido plugin new source my_source --out ./plugins_builtin`
Search: `daddykaido plugin search my_term --index https://example.com/index.json`

**Security**: Python plugins cannot be truly sandboxed — install only trusted plugins. See SECURITY.md.

Skill packs: `.dkskill` markdown bundles, same flow.
