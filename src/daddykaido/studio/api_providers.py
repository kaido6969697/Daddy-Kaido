"""Provider endpoints: list, set key, test, enable, order, custom provider."""

from __future__ import annotations

from fastapi import APIRouter
from pydantic import BaseModel

from daddykaido.config import AppConfig, load_config
from daddykaido.llm.registry import load_provider_registry
from daddykaido.llm.vault import KeyVault

router = APIRouter(prefix="/api/providers", tags=["providers"])


def _masked(val: str) -> str:
    if not val:
        return ""
    return val[:3] + "****" + val[-2:] if len(val) > 6 else "****"


@router.get("")
def list_providers() -> dict:
    cfg = load_config()
    reg = load_provider_registry(providers_path=cfg.providers_file, custom_providers=cfg.custom_providers)
    vault = KeyVault(secrets_path=cfg.secrets_file)
    out = []
    for p in reg.list_all():
        keys = vault.get_keys(p.id) or []
        key = keys[0] if keys else ""
        out.append({"id": p.id, "name": getattr(p, "name", p.id), "enabled": p.id not in getattr(cfg, "disabled_providers", []), "has_key": bool(key), "key_masked": _masked(key) if key else "****" if False else "****", "masked": "****", "trains_on_data": getattr(p, "trains_on_data", "unknown"), "requires_card": getattr(p, "requires_card", "unknown"), "signup_url": getattr(p, "signup_url", ""), "local": getattr(p, "local", False)})
    return {"ok": True, "providers": out, "priority_order": cfg.baddy.priority_order, "baddy_label": __import__("daddykaido").format_baddy_label() if hasattr(__import__("daddykaido"), "format_baddy_label") else "Yes Daddy", "baddy_enabled": cfg.baddy.enabled}


class SetKeyBody(BaseModel):
    provider_id: str
    api_key: str


@router.post("/key")
def set_key(body: SetKeyBody) -> dict:
    cfg = load_config()
    vault = KeyVault(secrets_path=cfg.secrets_file)
    vault.add_key(body.provider_id, body.api_key)
    return {"ok": True}


@router.post("/order")
def set_order(body: dict) -> dict:
    cfg = load_config()
    order = body.get("order") or []
    if isinstance(order, list):
        cfg.baddy.priority_order = [str(x) for x in order]
        from daddykaido.config import save_config
        save_config(cfg)
    return {"ok": True, "priority_order": cfg.baddy.priority_order}


class ToggleBody(BaseModel):
    provider_id: str
    enabled: bool


@router.post("/toggle")
def toggle(body: ToggleBody) -> dict:
    cfg = load_config()
    if body.enabled:
        cfg.disabled_providers = [p for p in cfg.disabled_providers if p != body.provider_id]
    else:
        if body.provider_id not in cfg.disabled_providers:
            cfg.disabled_providers.append(body.provider_id)
    from daddykaido.config import save_config
    save_config(cfg)
    return {"ok": True}


@router.post("/baddy-toggle")
def baddy_toggle(body: dict) -> dict:
    cfg = load_config()
    enabled = bool(body.get("enabled", True))
    cfg.baddy.enabled = enabled
    from daddykaido.config import save_config
    save_config(cfg)
    # publish switch log
    try:
        from daddykaido.studio.sse import event_bus
        event_bus.publish("baddy_switch", {"msg": f"Baddy {'enabled' if enabled else 'disabled'}", "ts": __import__("time").time()})
    except Exception:
        pass
    return {"ok": True, "baddy_enabled": enabled}
