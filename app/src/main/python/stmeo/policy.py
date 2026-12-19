"""Strict YAML policy compiler; every layer may narrow the fixed baseline."""
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
import hashlib
import json
import yaml

BASE = MappingProxyType({
    "read": frozenset({"user","admin"}),
    "download": frozenset({"user"}),
    "install": frozenset({"user"}),
    "delete": frozenset({"admin"}),
    "uriel_list": frozenset({"user","admin"}),
    "uriel_read": frozenset({"user","admin"}),
    "uriel_write": frozenset({"admin"}),
    "uriel_vm_status": frozenset({"user","admin"}),
    "uriel_vm_execute": frozenset({"admin"}),
    "uriel_vm_upload": frozenset({"admin"}),
    "uriel_vm_download": frozenset({"admin"}),
})
ROLES = frozenset({"user", "admin"})
CRITICAL = frozenset({"install", "delete", "uriel_write", "uriel_vm_execute", "uriel_vm_upload", "uriel_vm_download"})
LAYERS = ("system", "security", "developer")

class PolicyError(ValueError):
    pass

class StrictLoader(yaml.SafeLoader):
    def compose_node(self, parent, index):
        if self.check_event(yaml.AliasEvent):
            raise PolicyError("YAML aliases not supported")
        return super().compose_node(parent, index)
    def construct_mapping(self, node, deep=False):
        result = {}
        for key, value in node.value:
            k = self.construct_object(key, deep=deep)
            if type(k) is not str or k in result:
                raise PolicyError("Invalid or duplicate YAML key")
            result[k] = self.construct_object(value, deep=deep)
        return result

@dataclass(frozen=True)
class Policy:
    grants: object
    critical: frozenset
    alternatives: object
    fingerprint: str

    @classmethod
    def load(cls, path=None):
        p = Path(path) if path is not None else Path(__file__).with_name("policy.yaml")
        with p.open("rb") as f:
            raw = f.read(65537)
        if len(raw) > 65536:
            raise PolicyError("Policy too large")
        try:
            data = yaml.load(raw, Loader=StrictLoader)
        except (yaml.YAMLError, RecursionError, UnicodeError) as exc:
            raise PolicyError("Invalid YAML") from exc
        if not isinstance(data, dict) or set(data) != {"version","layers","critical","alternatives"} or type(data["version"]) is not int or data["version"] != 2:
            raise PolicyError("Invalid policy schema")
        layers = data["layers"]
        if not isinstance(layers, dict) or set(layers) != set(LAYERS):
            raise PolicyError("Three named layers required")
        grants = dict(BASE)
        for name in LAYERS:
            layer = layers[name]
            if not isinstance(layer, dict) or set(layer) != set(BASE):
                raise PolicyError("Every operation must be declared in every layer")
            for op, roles in layer.items():
                if not isinstance(roles, list) or any(type(r) is not str or r not in ROLES for r in roles) or len(set(roles)) != len(roles):
                    raise PolicyError("Invalid role list")
                grants[op] &= frozenset(roles)
        critical = data["critical"]
        if not isinstance(critical, list) or any(type(o) is not str or o not in BASE for o in critical):
            raise PolicyError("Invalid critical list")
        alternatives = data["alternatives"]
        if not isinstance(alternatives, dict) or any(k not in BASE or type(v) is not str or v != "read" or k == v for k,v in alternatives.items()):
            raise PolicyError("Only non-executing read proposals supported")
        digest = hashlib.sha256(json.dumps(data,sort_keys=True,separators=(",",":")).encode()).hexdigest()
        return cls(MappingProxyType(grants), CRITICAL | frozenset(critical), MappingProxyType(alternatives), digest)
