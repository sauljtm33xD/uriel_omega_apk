"""Arranque integrado U.R.I.E.L. OMEGA dentro de la APK (Chaquopy).

El servidor web local corre en 127.0.0.1:8765 dentro del proceso de la app.
El proveedor de modelo (Ollama) es externo y configurable en Ajustes
(host loopback o LAN privada, default 127.0.0.1:11434).
"""
import json
import os
from pathlib import Path


def _dirs(base):
    state = Path(base) / "uriel-state"
    workspace = Path(base) / "uriel-workspace"
    workspace.mkdir(parents=True, exist_ok=True)
    return str(state), str(workspace)


def is_initialized(base):
    return (Path(base) / "uriel-state" / "state.sqlite3").exists()


def serve(base):
    """Bloqueante: sirve la interfaz web local hasta que muera el proceso."""
    from stmeo import Engine
    from webapp.server import App, make_server
    state, workspace = _dirs(base)
    engine = Engine(state)
    engine.local_session()  # cuenta interna automática, sin contraseña
    cfg = {}
    cfg_path = Path(base) / "model.json"
    if cfg_path.exists():
        try: cfg = json.loads(cfg_path.read_text())
        except Exception: cfg = {}
    try:
        app = App(engine, workspace, cfg.get("provider", "ollama"),
                  cfg.get("model", "qwen2.5-coder:7b"),
                  int(cfg.get("port", 11434)), host=cfg.get("host", "127.0.0.1"),
                  config_path=str(cfg_path),
                  connectors_path=str(Path(base) / "connectors.json"))
    except Exception:
        app = App(engine, workspace, "ollama", "qwen2.5-coder:7b", 11434,
                  config_path=str(cfg_path),
                  connectors_path=str(Path(base) / "connectors.json"))
    server = make_server(app, 8765)
    print("U.R.I.E.L. OMEGA integrado en http://127.0.0.1:8765/", flush=True)
    server.serve_forever()
