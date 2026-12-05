# Security

- Studio binds `127.0.0.1` by default; random token required on every request (header `X-Access-Token` or cookie `dk_token`).
- Strict Host & Origin checks (DNS rebinding protection). No open CORS.
- Strict Content-Security-Policy header.
- Frontend escapes via `textContent`, never `innerHTML` with dynamic data.
- API keys never returned (masked only).
- Files served only by opaque IDs (no raw paths, traversal blocked).
- Uploads validated via ffprobe + size limit (500MB).
- LAN mode (`--lan`) still requires token, prints warning.
- Zero telemetry: only your LLM + asset-source calls.
- Python plugins cannot be sandboxed — install only trusted.

Publisher plugins: no auto-upload; verify platform API policy before building uploader.
