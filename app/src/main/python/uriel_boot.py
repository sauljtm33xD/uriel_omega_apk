"""Arranque integrado U.R.I.E.L. OMEGA dentro de la APK (Chaquopy).

El servidor web local corre en 127.0.0.1:8765 dentro del proceso de la app.
El proveedor de modelo (Ollama) sigue siendo externo: 127.0.0.1:11434.
"""
import os
from pathlib import Path


def _dirs(base):
    state = Path(base) / "uriel-state"
    workspace = Path(base) / "uriel-workspace"
    workspace.mkdir(parents=True, exist_ok=True)
    return str(state), str(workspace)


def is_initialized(base):
    return (Path(base) / "uriel-state" / "state.sqlite3").exists()


def setup(base, password):
    """Primer arranque: crea la cuenta administradora Saul."""
    from stmeo import Engine
    state, _ = _dirs(base)
    engine = Engine(state)
    engine.bootstrap("Saul", password)
    return True


def serve(base):
    """Bloqueante: sirve la interfaz web local hasta que muera el proceso."""
    from stmeo import Engine
    from webapp.server import App, make_server
    state, workspace = _dirs(base)
    engine = Engine(state)
    app = App(engine, workspace, "ollama", "qwen2.5-coder:7b", 11434)
    server = make_server(app, 8765)
    print("U.R.I.E.L. OMEGA integrado en http://127.0.0.1:8765/", flush=True)
    server.serve_forever()
