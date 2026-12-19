"""Host integration for U.R.I.E.L. APEX: explicit session and tool registry."""
from .memory import Memory
from .tools import default_registry, Registry
from .runtime import Runtime

def build_uriel_runtime(engine,session_token,router,*,approve=None,
                        tools=None,max_steps=5,auto_read=False,max_seconds=90):
    memory=Memory(engine,session_token)
    registry=default_registry(memory) if tools is None else Registry(tools)
    return Runtime(engine,session_token,router,registry,memory,
                   approve=approve,max_steps=max_steps,auto_read=auto_read,max_seconds=max_seconds)
