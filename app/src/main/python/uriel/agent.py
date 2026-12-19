import json
from .config import Config
from .model_router import ModelRouter
from .ollama_adapter import OllamaAdapter
from .tools import ToolRegistry
from .memory import Memory

SYSTEM_PROMPT = """Eres U.R.I.E.L. v8 APEX, un agente técnico local. Sé preciso y distingue hechos, inferencias y dudas.
Si necesitas una herramienta, responde SOLO con JSON exacto: {\"herramienta\":\"nombre\",\"argumentos\":{...}}. Herramientas válidas: listar_directorio, leer_archivo, escribir_archivo, estado_vm, ejecutar_vm, subir_vm, descargar_vm.
Herramientas: listar_directorio {ruta}; leer_archivo {ruta}; escribir_archivo {ruta,contenido}; estado_vm {}; ejecutar_vm {argv:[...]}; subir_vm {ruta_local,ruta_remota}; descargar_vm {ruta_remota,ruta_local}. Subir, descargar y ejecutar requieren ADMIN y aprobación. La VM es una Linux remota aislada; solo se permiten comandos de una lista segura y cada ejecución requiere autorización ADMIN. Nunca uses shell, pipes, redirecciones, sudo ni comandos encadenados. Todas las rutas locales son relativas al workspace.
No afirmes que una operación ocurrió hasta recibir su resultado. No intentes evadir permisos ni pedir secretos al usuario."""

class Agent:
    def __init__(self, config: Config, adapter: OllamaAdapter, router: ModelRouter, tools: ToolRegistry, memory: Memory):
        self.config, self.adapter, self.router, self.tools, self.memory = config, adapter, router, tools, memory
        self.messages = [{"role": "system", "content": SYSTEM_PROMPT}]

    def _trim_context(self):
        max_messages = max(4, self.config.max_context_messages)
        if len(self.messages) > max_messages:
            self.messages = [self.messages[0]] + self.messages[-(max_messages - 1):]

    def run(self, user_input: str, preferred_model: str | None = None) -> str:
        self.messages.append({"role": "user", "content": user_input})
        self._trim_context()
        for step in range(1, self.config.max_steps + 1):
            choice = self.router.choose(user_input, preferred_model if step == 1 else None)
            answer = self.adapter.chat(choice.name, self.messages)
            self.messages.append({"role": "assistant", "content": answer})
            command = self.tools.parse(answer)
            if command is None:
                self.memory.record("assistant", answer[:1000])
                return answer
            result = self.tools.execute(command)
            self.messages.append({"role": "user", "content": "[RESULTADO DE HERRAMIENTA]\n" + result.output + "\nContinúa o responde al usuario."})
            self._trim_context()
        return f"Límite de seguridad alcanzado: {self.config.max_steps} pasos. La tarea quedó sin confirmación de finalización."
