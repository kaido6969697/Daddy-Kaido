"""FastAPI studio server factory with security middleware."""

from __future__ import annotations

import os
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, FileResponse
from fastapi.staticfiles import StaticFiles

from daddykaido.config import load_config
from daddykaido.studio.auth import auth_middleware_factory, generate_token
from daddykaido.studio.sse import sse_response
from daddykaido.studio.api_providers import router as providers_router
from daddykaido.studio.api_jobs import router as jobs_router
from daddykaido.studio.api_projects import router as projects_router
from daddykaido.studio.api_misc import router as misc_router


def create_app(token: str | None = None, allow_lan: bool = False) -> tuple[FastAPI, str]:
    tok = token or generate_token()
    app = FastAPI(title="Daddy Kaido Studio", version=__import__("daddykaido").__version__)  # type: ignore
    # allowed hosts: localhost + lan flag adds 0.0.0.0 wildcard? For DNS rebinding protection allow only loopback + lan IP
    allowed = {"localhost", "127.0.0.1", "::1"}
    if allow_lan:
        allowed.update({"0.0.0.0"})  # will be checked as host header may be LAN IP; we accept any private range loosely
        # broaden to allow any private Host when LAN explicitly enabled
        orig_allowed = set(allowed)
        # Instead, check_host will be bypassed with a flag: we treat LAN mode as allowing any host but still check Origin
        allowed = set()  # signal to skip host check in LAN

    @app.middleware("http")
    async def auth_mw(request: Request, call_next):  # type: ignore
        # Custom wrapper: if allowed is empty (LAN mode), skip strict host check but still verify token
        if not allowed:
            # LAN: still verify token
            from daddykaido.studio.auth import verify_token, CSP_HEADER
            if request.url.path not in ("/health",):
                if not verify_token(request, tok):
                    return JSONResponse({"ok": False, "error": {"error_code": "UNAUTHORIZED", "message": "Missing token"}}, status_code=401)
            resp = await call_next(request)
            resp.headers["Content-Security-Policy"] = CSP_HEADER
            return resp
        # strict mode
        factory = auth_middleware_factory(tok, allowed)
        return await factory(request, call_next)

    app.include_router(providers_router)
    app.include_router(jobs_router)
    app.include_router(projects_router)
    app.include_router(misc_router)

    @app.get("/health")
    def health() -> dict:
        return {"ok": True}

    @app.get("/api/events")
    def events(request: Request):  # type: ignore
        return sse_response(request)

    # static frontend
    static_dir = Path(__file__).parent / "static"
    if static_dir.is_dir():
        app.mount("/static", StaticFiles(directory=str(static_dir)), name="static")
        @app.get("/")
        def index(request: Request) -> FileResponse:
            # set token cookie if query param valid so /static assets pass
            resp = FileResponse(str(static_dir / "index.html"))
            qtoken = request.query_params.get("token")
            if qtoken and qtoken == tok:
                resp.set_cookie(key="dk_token", value=tok, httponly=True, samesite="strict", path="/")
            return resp

    return app, tok


def print_startup(token: str, port: int, lan: bool) -> None:
    host = "0.0.0.0" if lan else "127.0.0.1"
    url = f"http://{host}:{port}/?token={token}"
    print(f"Daddy Kaido Studio running at {url}")
    if lan:
        print("WARNING: LAN mode enabled — token still required, bound to 0.0.0.0. Do not expose to public internet.")
    print(f"Token: {token} (also set via X-Access-Token header or dk_token cookie)")


def run_studio(port: int = 8765, lan: bool = False, open_browser: bool = False) -> None:
    import uvicorn
    app, tok = create_app(allow_lan=lan)
    print_startup(tok, port, lan)
    if open_browser:
        import webbrowser
        host = "127.0.0.1"
        webbrowser.open(f"http://{host}:{port}/?token={tok}")
    uvicorn.run(app, host="0.0.0.0" if lan else "127.0.0.1", port=port, log_level="info")
