"""Linux bubblewrap sandbox for a fixed trusted text worker.
Fails closed: never runs a worker outside the requested namespace.
"""
import json
import os
import shutil
import subprocess
import sys

class IsolationError(RuntimeError):
    pass

WORKER = """import json,sys
text=json.loads(sys.stdin.read())
assert isinstance(text,str) and len(text)<=800
print(json.dumps({'characters':len(text),'words':len(text.split()),'lines':len(text.splitlines())}))
"""

class IsolatedStats:
    def __init__(self):
        self.executable=shutil.which("bwrap")
    def run(self,text):
        if type(text) is not str or len(text)>800:
            raise ValueError("Invalid sandbox input")
        if not sys.platform.startswith("linux") or not self.executable or not os.path.isfile("/usr/bin/python3"):
            raise IsolationError("Linux bubblewrap and system Python required")
        args=[self.executable,"--unshare-all","--die-with-parent","--new-session",
              "--clearenv","--ro-bind","/usr","/usr","--ro-bind-try","/lib","/lib",
              "--ro-bind-try","/lib64","/lib64","--proc","/proc","--dev","/dev",
              "--tmpfs","/tmp","--chdir","/tmp","/usr/bin/python3","-I","-c",WORKER]
        try:
            p=subprocess.run(args,input=json.dumps(text),text=True,capture_output=True,timeout=5,
                             env={"PATH":"/usr/bin:/bin"},check=True)
            data=json.loads(p.stdout)
            if type(data) is not dict or set(data)!={"characters","words","lines"}:
                raise ValueError("Bad worker result")
            return data
        except (OSError,subprocess.SubprocessError,ValueError) as exc:
            raise IsolationError("Sandbox unavailable or failed; no fallback executed") from exc
