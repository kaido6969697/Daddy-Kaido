# Troubleshooting — 25 Fixes

1. **FFmpeg missing** → install via `apt install ffmpeg` or `brew install ffmpeg`
2. **No LLM key** → open `daddykaido studio` → Providers Hub
3. **Host rejected** → use tokenized URL from console
4. **Rate limit 429** → wait or enable fallback sources
5. **Disk full** → `daddykaido clean --dry-run` then clean
6. **Black frames** → check source footage, try `draft` preset
7. **Audio drift** → re-run hear with correct sample rate
8. **Watermark** → QA will flag; swap asset
9. **Credits missing** → check hunt sources enabled
10. **QC fail loudness** → re-render with `-14 LUFS`
11. **Thumbnail blur** → ensure 1280x720 source
12. **PWA not installing** → use Chrome, check manifest
13. **MCP not found** → `pip install "daddykaido[mcp]"`
14. **Termux FFmpeg slow** → use `draft_540` preset
15. **Windows path error** → use forward slashes or quoted paths
16. **Plugin checksum fail** → re-download plugin
17. **Studio token invalid** → copy fresh URL
18. **Origin rejected** → access via `127.0.0.1:8765` not file://
19. **Upload too large** → limit 500MB, compress voice
20. **Vision off** → enable LLM key, disable privacy
21. **Channel not applied** → `daddykaido channel use NAME`
22. **Taste not learning** → need 3 evidences, check `taste show`
23. **Frozen taste** → `daddykaido taste unfreeze`
24. **Batch one failure** → isolated, check `make_report.md` per job
25. **Debug bundle has secrets?** → report bug, bundle is tested to redact `api_key=...`
