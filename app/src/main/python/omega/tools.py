"""Trusted host registry. Model supplies only tool name and bounded data."""
from dataclasses import dataclass
from .util import bounded_text, strict_json
from .sandbox import IsolatedStats
from stmeo.policy import BASE
import json
import re

@dataclass(frozen=True)
class Tool:
    name: str
    operation: str
    description: str
    handler: object

class Registry:
    def __init__(self,tools):
        self._tools={}
        for tool in tools:
            if not isinstance(tool,Tool) or not re.fullmatch(r"[a-z][a-z0-9_]{0,31}",tool.name) or tool.name in self._tools or tool.operation not in BASE or not callable(tool.handler):
                raise ValueError("Invalid/duplicate tool registration")
            self._tools[tool.name]=tool
        if not 1<=len(self._tools)<=32: raise ValueError("Invalid registry size")
    def registered(self):
        return tuple(self._tools.values())
    def catalog(self):
        return [{"name":t.name,"operation":t.operation,"description":t.description} for t in self._tools.values()]
    def resolve(self,name,text):
        bounded_text(name,32); bounded_text(text,800,allow_empty=True)
        if name not in self._tools: raise ValueError("Unknown tool")
        resource=json.dumps({"tool":name,"text":text},ensure_ascii=False,separators=(",",":"))
        bounded_text(resource,1024)
        return {"operation":self._tools[name].operation,"resource":resource}
    def handlers(self):
        def bind(operation):
            def invoke(resource):
                params=strict_json(resource)
                if type(params) is not dict or set(params)!={"tool","text"}: raise ValueError("Invalid resource")
                expected=self.resolve(params["tool"],params["text"])
                if expected["operation"]!=operation or expected["resource"]!=resource: raise ValueError("Resource mismatch")
                return self._tools[params["tool"]].handler(params["text"])
            return invoke
        return {operation:bind(operation) for operation in {t.operation for t in self._tools.values()}}

def default_registry(memory):
    return Registry([
        Tool("text_stats","read","Count characters, words and lines in supplied text",lambda s:{"characters":len(s),"words":len(s.split()),"lines":len(s.splitlines())}),
        Tool("memory_search","read","Read matching notes belonging to the current account",lambda s:memory.search(s)),
        Tool("isolated_stats","read","Text statistics inside Linux bubblewrap; fails if unavailable",IsolatedStats().run),
    ])
