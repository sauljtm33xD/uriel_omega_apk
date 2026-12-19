import requests

class OllamaAdapter:
    def __init__(self, base_url: str, timeout: int = 180):
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

    def chat(self, model: str, messages: list[dict], temperature: float = 0.2) -> str:
        response = requests.post(self.base_url + "/api/chat", json={
            "model": model, "messages": messages, "stream": False,
            "options": {"temperature": temperature}
        }, timeout=self.timeout)
        response.raise_for_status()
        data = response.json()
        content = data.get("message", {}).get("content")
        if not isinstance(content, str):
            raise ValueError("Respuesta Ollama sin message.content de texto")
        return content.strip()

    def list_models(self) -> list[str]:
        response = requests.get(self.base_url + "/api/tags", timeout=min(self.timeout, 15))
        response.raise_for_status()
        return [m.get("name", "") for m in response.json().get("models", []) if m.get("name")]
