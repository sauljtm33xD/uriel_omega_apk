"""Conectores U.R.I.E.L. OMEGA v2.1.0: VM/SSH, MCP (HTTP) y APIs de modelos.

Seguridad:
- Secretos (contraseña SSH, clave privada, token MCP, API key) solo en
  connectors.json dentro del almacenamiento privado de la app (chmod 600),
  nunca en repo, logs ni respuestas de la API web.
- VM y MCP: solo loopback o IP LAN privada (igual que el host Ollama).
- API de modelos: URL que Saul escriba explícitamente; https para hosts
  públicos, http solo loopback/LAN privada.
- Nada se conecta por defecto: sin configuración, error real.
"""
from __future__ import annotations
import base64
import hashlib
import io
import ipaddress
import json
import os
import re
import shlex
import urllib.request
import urllib.error
from pathlib import Path
from urllib.parse import urlparse

from .vm_adapter import ALLOWED_COMMANDS, VMResult, _REMOTE_RUNNER, _UPLOAD_RUNNER, _DOWNLOAD_RUNNER

MAX_RESPONSE = 512 * 1024


class ConnectorError(RuntimeError):
    pass


def _private_host(host):
    if host == "localhost":
        return True
    try:
        addr = ipaddress.ip_address(host)
    except ValueError:
        return False
    return addr.is_loopback or addr.is_private


def validate_private_host(host):
    if type(host) is not str or not _private_host(host.strip()):
        raise ConnectorError("Host debe ser 127.0.0.1, localhost o IP LAN privada")
    return host.strip()


def validate_mcp_url(url):
    if type(url) is not str or len(url) > 300:
        raise ConnectorError("URL MCP inválida")
    p = urlparse(url.strip())
    if p.scheme not in {"http", "https"} or not p.hostname or p.username or p.password:
        raise ConnectorError("URL MCP inválida (usa http://IP:puerto/ruta)")
    if not _private_host(p.hostname):
        raise ConnectorError("MCP solo loopback o LAN privada")
    return url.strip()


def validate_api_url(url):
    if type(url) is not str or len(url) > 300:
        raise ConnectorError("URL de API inválida")
    p = urlparse(url.strip())
    if p.scheme not in {"http", "https"} or not p.hostname or p.username or p.password:
        raise ConnectorError("URL de API inválida")
    if p.scheme == "http" and not _private_host(p.hostname):
        raise ConnectorError("http solo para loopback/LAN; para API pública usa https")
    return url.strip().rstrip("/")


class ConnectorStore:
    """connectors.json privado. Nunca devuelve secretos a la UI."""
    def __init__(self, path):
        self.path = Path(path) if path else None
        self.data = {}
        if self.path and self.path.exists():
            try:
                loaded = json.loads(self.path.read_text())
                if isinstance(loaded, dict):
                    self.data = loaded
            except Exception:
                self.data = {}

    def get(self, section):
        value = self.data.get(section)
        return dict(value) if isinstance(value, dict) else {}

    def save(self, section, values):
        self.data[section] = values
        if self.path:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.data))
            try:
                os.chmod(tmp, 0o600)
            except OSError:
                pass
            tmp.replace(self.path)
            try:
                os.chmod(self.path, 0o600)
            except OSError:
                pass


# ---------------------------------------------------------------- VM / SSH
class ParamikoVM:
    """Misma interfaz que SSHVirtualMachine pero con paramiko (sin binario ssh,
    que no existe dentro de la APK). Allowlist y runners remotos reutilizados."""
    def __init__(self, cfg, store=None):
        self.host = validate_private_host(cfg.get("host", ""))
        self.user = cfg.get("user", "")
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_.-]*[$]?", self.user or ""):
            raise ConnectorError("Usuario SSH inválido")
        self.port = int(cfg.get("port", 22))
        if not 1 <= self.port <= 65535:
            raise ConnectorError("Puerto SSH inválido")
        self.workspace = cfg.get("workspace") or f"/home/{self.user}"
        if not self.workspace.startswith("/") or ".." in Path(self.workspace).parts:
            raise ConnectorError("Workspace remoto debe ser ruta absoluta sin '..'")
        self.password = cfg.get("password") or None
        self.key_text = cfg.get("key") or None
        self.host_key_fp = cfg.get("host_key_fp") or None
        self.store = store
        self.timeout = 15
        self.command_timeout = 120

    def _connect(self):
        try:
            import paramiko
        except ImportError as exc:
            raise ConnectorError("paramiko no disponible en esta APK") from exc
        client = paramiko.SSHClient()
        client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        pkey = None
        if self.key_text:
            last = None
            for cls in (paramiko.Ed25519Key, paramiko.RSAKey, paramiko.ECDSAKey):
                try:
                    pkey = cls.from_private_key(io.StringIO(self.key_text),
                                                password=self.password)
                    break
                except Exception as exc:  # prueba siguiente tipo de clave
                    last = exc
            if pkey is None:
                raise ConnectorError(f"Clave privada no válida: {type(last).__name__}")
        try:
            client.connect(self.host, port=self.port, username=self.user,
                           password=None if pkey else self.password, pkey=pkey,
                           timeout=self.timeout, banner_timeout=self.timeout,
                           auth_timeout=self.timeout, look_for_keys=False,
                           allow_agent=False)
        except Exception as exc:
            raise ConnectorError(f"SSH {self.user}@{self.host}:{self.port}: "
                                 f"{type(exc).__name__}: {exc}") from exc
        # TOFU: primera conexión guarda la huella; después debe coincidir.
        key = client.get_transport().get_remote_server_key()
        fp = "SHA256:" + base64.b64encode(
            hashlib.sha256(key.asbytes()).digest()).decode().rstrip("=")
        if self.host_key_fp and self.host_key_fp != fp:
            client.close()
            raise ConnectorError("La clave de host SSH cambió respecto a la guardada; "
                                 "conexión rechazada")
        if not self.host_key_fp and self.store is not None:
            cfg = self.store.get("vm")
            cfg["host_key_fp"] = fp
            self.store.save("vm", cfg)
            self.host_key_fp = fp
        return client

    def _exec_remote(self, client, script, payload, timeout, stdin_json=False):
        if stdin_json:
            command = "python3 -c " + shlex.quote(script)
            stdin, stdout, stderr = client.exec_command(command, timeout=timeout)
            stdin.write(json.dumps(payload))
            stdin.channel.shutdown_write()
        else:
            encoded = base64.b64encode(json.dumps(payload).encode()).decode("ascii")
            command = "python3 -c " + shlex.quote(script) + " " + shlex.quote(encoded)
            stdin, stdout, stderr = client.exec_command(command, timeout=timeout)
        out = stdout.read(MAX_RESPONSE + 1).decode("utf-8", "replace")
        err = stderr.read(64 * 1024).decode("utf-8", "replace")
        code = stdout.channel.recv_exit_status()
        return code, out, err

    def _invoke(self, argv):
        payload = {"argv": argv, "workspace": self.workspace,
                   "timeout": self.command_timeout}
        try:
            client = self._connect()
            try:
                code, out, err = self._exec_remote(
                    client, _REMOTE_RUNNER, payload,
                    self.command_timeout + self.timeout + 5)
            finally:
                client.close()
            text = (out + ("\n[stderr]\n" + err if err else "")).strip()
            return VMResult(code == 0, text[:8000] or "(sin salida)", code)
        except ConnectorError as exc:
            return VMResult(False, str(exc))
        except Exception as exc:
            return VMResult(False, f"{type(exc).__name__}: {exc}")

    def status(self):
        return self._invoke(["pwd"])

    def run_allowed(self, argv):
        if not isinstance(argv, list) or not argv or not all(
                isinstance(x, str) and x and "\x00" not in x for x in argv):
            return VMResult(False, "argv debe ser una lista no vacía de cadenas")
        if tuple(argv) not in ALLOWED_COMMANDS:
            return VMResult(False, "Comando no permitido por la lista segura de U.R.I.E.L.")
        return self._invoke(argv)

    def _safe_relative(self, relative):
        from pathlib import PurePosixPath
        if not isinstance(relative, str) or not relative or relative.startswith("/"):
            raise ConnectorError("La ruta remota debe ser relativa al workspace VM")
        path = PurePosixPath(relative)
        if str(path) in ("", ".") or ".." in path.parts or "\\" in relative or "\x00" in relative:
            raise ConnectorError("Ruta remota no permitida")
        return str(path)

    def upload_bytes(self, relative, content, max_bytes=2_000_000):
        if not isinstance(content, bytes) or len(content) > max_bytes:
            return VMResult(False, "Contenido inválido o supera el límite de transferencia")
        try:
            rel = self._safe_relative(relative)
            payload = {"workspace": self.workspace, "relative": rel,
                       "data": base64.b64encode(content).decode("ascii"),
                       "max_bytes": max_bytes}
            client = self._connect()
            try:
                code, out, err = self._exec_remote(client, _UPLOAD_RUNNER, payload,
                                                   self.timeout + 60, stdin_json=True)
            finally:
                client.close()
            return VMResult(code == 0, (out + err).strip()[:2000] or "(sin salida)", code)
        except ConnectorError as exc:
            return VMResult(False, str(exc))
        except Exception as exc:
            return VMResult(False, f"{type(exc).__name__}: {exc}")

    def download_bytes(self, relative, max_bytes=2_000_000):
        try:
            rel = self._safe_relative(relative)
            payload = {"workspace": self.workspace, "relative": rel,
                       "max_bytes": max_bytes}
            client = self._connect()
            try:
                code, out, err = self._exec_remote(client, _DOWNLOAD_RUNNER, payload,
                                                   self.timeout + 60, stdin_json=True)
            finally:
                client.close()
            if code != 0:
                return VMResult(False, err.strip()[:2000] or "Descarga remota fallida", code), None
            data = base64.b64decode(out.strip(), validate=True)
            if len(data) > max_bytes:
                return VMResult(False, "Descarga supera el límite local"), None
            return VMResult(True, f"Descargado {rel} ({len(data)} bytes)", 0), data
        except ConnectorError as exc:
            return VMResult(False, str(exc)), None
        except Exception as exc:
            return VMResult(False, f"{type(exc).__name__}: {exc}"), None


# ---------------------------------------------------------------- MCP HTTP
class MCPClient:
    """Cliente MCP streamable HTTP (JSON-RPC 2.0). stdio no es viable en APK:
    no hay procesos externos que lanzar dentro de la app."""
    def __init__(self, url, token=None, timeout=20):
        self.url = validate_mcp_url(url)
        self.token = token or None
        self.timeout = timeout
        self.session_id = None
        self._id = 0

    def _post(self, payload):
        self._id += 1
        body = json.dumps(payload).encode()
        headers = {"Content-Type": "application/json",
                   "Accept": "application/json, text/event-stream"}
        if self.token:
            headers["Authorization"] = "Bearer " + self.token
        if self.session_id:
            headers["Mcp-Session-Id"] = self.session_id
        req = urllib.request.Request(self.url, data=body, headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                sid = resp.headers.get("Mcp-Session-Id")
                if sid:
                    self.session_id = sid
                raw = resp.read(MAX_RESPONSE + 1)
                ctype = resp.headers.get("Content-Type", "")
        except urllib.error.HTTPError as exc:
            detail = exc.read(2048).decode("utf-8", "replace")
            raise ConnectorError(f"MCP HTTP {exc.code}: {detail[:300]}") from exc
        except OSError as exc:
            raise ConnectorError(f"MCP sin conexión a {self.url}: {exc}") from exc
        if len(raw) > MAX_RESPONSE:
            raise ConnectorError("Respuesta MCP demasiado grande")
        if not raw.strip():
            return None
        if "text/event-stream" in ctype:
            for line in raw.decode("utf-8", "replace").splitlines():
                if line.startswith("data:"):
                    try:
                        msg = json.loads(line[5:].strip())
                    except ValueError:
                        continue
                    if isinstance(msg, dict) and ("result" in msg or "error" in msg):
                        return msg
            raise ConnectorError("Respuesta SSE MCP sin resultado")
        try:
            return json.loads(raw)
        except ValueError as exc:
            raise ConnectorError("Respuesta MCP no es JSON válido") from exc

    def _rpc(self, method, params=None):
        msg = self._post({"jsonrpc": "2.0", "id": self._id + 1,
                          "method": method, "params": params or {}})
        if not isinstance(msg, dict):
            raise ConnectorError(f"MCP {method}: respuesta vacía")
        if "error" in msg:
            err = msg["error"]
            raise ConnectorError(f"MCP {method}: {err.get('message', err) if isinstance(err, dict) else err}")
        return msg.get("result")

    def initialize(self):
        result = self._rpc("initialize", {
            "protocolVersion": "2025-03-26",
            "capabilities": {},
            "clientInfo": {"name": "uriel-omega", "version": "2.1.0"}})
        self._post({"jsonrpc": "2.0", "method": "notifications/initialized"})
        return result

    def list_tools(self):
        self.initialize()
        result = self._rpc("tools/list") or {}
        tools = result.get("tools", [])
        if type(tools) is not list:
            raise ConnectorError("tools/list inválido")
        return [{"name": t.get("name"), "description": (t.get("description") or "")[:300]}
                for t in tools if isinstance(t, dict) and isinstance(t.get("name"), str)][:100]

    def call_tool(self, name, arguments):
        if type(name) is not str or not name or type(arguments) is not dict:
            raise ConnectorError("Herramienta MCP o argumentos inválidos")
        self.initialize()
        result = self._rpc("tools/call", {"name": name, "arguments": arguments})
        return result


# ------------------------------------------------------- API OpenAI-compatible
class ApiModel:
    """Proveedor OpenAI-compatible (OpenAI, OpenRouter, Groq, LM Studio, etc.).
    Misma interfaz complete/chat_text que LocalModel."""
    def __init__(self, base_url, api_key, model, timeout=60):
        self.base_url = validate_api_url(base_url)
        self.api_key = api_key or ""
        if type(model) is not str or not 1 <= len(model) <= 160:
            raise ConnectorError("Modelo API inválido")
        self.model = model
        self.timeout = timeout

    def _headers(self):
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = "Bearer " + self.api_key
        return headers

    def list_models(self):
        req = urllib.request.Request(self.base_url + "/models",
                                     headers=self._headers(), method="GET")
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                raw = resp.read(MAX_RESPONSE + 1)
        except urllib.error.HTTPError as exc:
            detail = exc.read(1024).decode("utf-8", "replace")
            raise ConnectorError(f"API HTTP {exc.code}: {detail[:300]}") from exc
        except OSError as exc:
            raise ConnectorError(f"API sin conexión a {self.base_url}: {exc}") from exc
        if len(raw) > MAX_RESPONSE:
            raise ConnectorError("Respuesta API demasiado grande")
        data = json.loads(raw)
        listing = data.get("data", []) if isinstance(data, dict) else []
        return [x["id"] for x in listing
                if isinstance(x, dict) and isinstance(x.get("id"), str)][:50]

    def complete(self, messages):
        return self._request(messages, structured=True)

    def chat_text(self, messages):
        return self._request(messages, structured=False)

    def _request(self, messages, *, structured):
        from omega.models import ModelError
        payload = {"model": self.model, "messages": messages,
                   "max_tokens": 768 if structured else 512,
                   "temperature": 0 if structured else 0.2}
        if structured:
            payload["response_format"] = {"type": "json_object"}
        body = json.dumps(payload, ensure_ascii=False).encode()
        if len(body) > 256 * 1024:
            raise ModelError("Request too large")
        req = urllib.request.Request(self.base_url + "/chat/completions",
                                     data=body, headers=self._headers(), method="POST")
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                raw = resp.read(MAX_RESPONSE + 1)
        except urllib.error.HTTPError as exc:
            detail = exc.read(1024).decode("utf-8", "replace")
            raise ModelError(f"API HTTP {exc.code}: {detail[:300]}") from exc
        except OSError as exc:
            raise ModelError(f"API sin conexión: {exc}") from exc
        if len(raw) > MAX_RESPONSE:
            raise ModelError("Model response too large")
        try:
            data = json.loads(raw)
            content = data["choices"][0]["message"]["content"]
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise ModelError("Respuesta API inválida") from exc
        if type(content) is not str or len(content) > 8192:
            raise ModelError("Invalid model output")
        return content
