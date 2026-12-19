"""Local/LAN-only HTTP adapters. No credentials or remote fallback."""
from dataclasses import dataclass
import ipaddress
import json
import http.client

MAX_RESPONSE = 256 * 1024

class ModelError(RuntimeError):
    pass

@dataclass(frozen=True)
class LocalModel:
    provider: str
    model: str
    port: int
    timeout: float = 20
    host: str = "127.0.0.1"

    def __post_init__(self):
        if self.provider not in {"ollama","llama_cpp"}:
            raise ValueError("Unsupported provider")
        if not isinstance(self.model,str) or not 1 <= len(self.model) <= 160:
            raise ValueError("Invalid model")
        if type(self.port) is not int or not 1 <= self.port <= 65535 or not 1 <= self.timeout <= 120:
            raise ValueError("Invalid port or timeout")
        try:
            addr = ipaddress.ip_address(self.host)
        except ValueError:
            raise ValueError("Invalid host")
        if not (addr.is_loopback or addr.is_private):
            raise ValueError("Host must be loopback or private LAN")

    def complete(self, messages):
        return self._request(messages, structured=True)

    def chat_text(self, messages):
        return self._request(messages, structured=False)

    def _request(self, messages, *, structured):
        path = "/api/chat" if self.provider == "ollama" else "/v1/chat/completions"
        payload = {"model":self.model, "messages":messages, "stream":False}
        if self.provider == "ollama":
            payload["options"]={"num_predict":768 if structured else 512,"temperature":0 if structured else 0.2}
            if structured: payload["format"]="json"
        else:
            payload.update({"max_tokens":768 if structured else 512,"temperature":0 if structured else 0.2})
        body=json.dumps(payload,ensure_ascii=False).encode()
        if len(body)>256*1024:
            raise ModelError("Request too large")
        conn=http.client.HTTPConnection(self.host,self.port,timeout=self.timeout)
        try:
            conn.request("POST",path,body,{"Content-Type":"application/json"})
            resp=conn.getresponse()
            if resp.status != 200:
                raise ModelError(f"Local HTTP status {resp.status}")
            raw=resp.read(MAX_RESPONSE+1)
            if len(raw)>MAX_RESPONSE:
                raise ModelError("Model response too large")
            data=json.loads(raw)
            content=data["message"]["content"] if self.provider=="ollama" else data["choices"][0]["message"]["content"]
            if type(content) is not str or len(content)>8192:
                raise ModelError("Invalid model output")
            return content
        except (OSError,http.client.HTTPException,ValueError,KeyError,IndexError,TypeError) as exc:
            raise ModelError("Local model unavailable or invalid response") from exc
        finally:
            conn.close()

class Router:
    """Ordered host-configured failover; never invents a response."""
    def __init__(self, models):
        self.models=tuple(models)
        if not 1<=len(self.models)<=3:
            raise ValueError("Configure one to three providers")
    def complete(self,messages):
        for model in self.models:
            try:
                return model.complete(messages)
            except ModelError:
                continue
        raise ModelError("All configured local models failed")
    def chat_text(self,messages):
        for model in self.models:
            try:
                return model.chat_text(messages)
            except ModelError:
                continue
        raise ModelError("All configured local models failed")
