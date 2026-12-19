"""Authorization, authentication, confirmations and durable audit in SQLite."""
from contextlib import contextmanager
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
import time
from .policy import BASE, ROLES, Policy

class SecurityError(RuntimeError):
    pass

class State(str, Enum):
    ALLOWED = "permitido"
    TRANSFORMED = "transformado"
    CONFIRM = "requiere_confirmacion"
    DENIED = "denegado"

@dataclass(frozen=True)
class Decision:
    state: State
    operation: str
    resource: str
    reason: str
    alternative: str | None = None
    confirmation_id: str | None = None

SCHEMA = """
CREATE TABLE IF NOT EXISTS users(name TEXT PRIMARY KEY, role TEXT NOT NULL,
 salt BLOB NOT NULL, digest BLOB NOT NULL, failures INTEGER NOT NULL DEFAULT 0,
 locked_until REAL NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS sessions(token TEXT PRIMARY KEY, name TEXT NOT NULL REFERENCES users(name), expires REAL NOT NULL);
CREATE TABLE IF NOT EXISTS confirmations(id TEXT PRIMARY KEY, session TEXT NOT NULL REFERENCES sessions(token),
 operation TEXT NOT NULL, resource TEXT NOT NULL, policy TEXT NOT NULL, expires REAL NOT NULL, used INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS audit(seq INTEGER PRIMARY KEY, payload TEXT NOT NULL, prev TEXT NOT NULL, digest TEXT NOT NULL);
"""
ZERO = "0"*64

def canonical(data):
    return json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",",":"))

def token_hash(token):
    if type(token) is not str or not 20 <= len(token) <= 256:
        raise SecurityError("Invalid session")
    return hashlib.sha256(token.encode()).hexdigest()

def password_hash(password, salt):
    if type(password) is not str or not 1 <= len(password) <= 1024:
        raise SecurityError("Invalid credentials")
    return hashlib.scrypt(password.encode(), salt=salt, n=32768, r=8, p=1, maxmem=64*1024*1024)

def validate_user(name, password, role):
    if type(name) is not str or not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", name):
        raise SecurityError("Invalid username")
    if type(role) is not str or role not in ROLES:
        raise SecurityError("Invalid role")
    if type(password) is not str or not 12 <= len(password) <= 1024:
        raise SecurityError("Password requires 12-1024 characters")

class Engine:
    def __init__(self, state_dir, policy_path=None, *, session_ttl=900, confirmation_ttl=120):
        if not 1 <= session_ttl <= 86400 or not 1 <= confirmation_ttl <= 600:
            raise ValueError("Invalid TTL")
        self.directory = Path(state_dir).expanduser().resolve()
        self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        if os.name == "posix" and self.directory.stat().st_mode & 0o077:
            raise SecurityError("State directory must be private (chmod 700)")
        self.db = self.directory / "state.sqlite3"
        self.policy = Policy.load(policy_path)
        self.session_ttl = session_ttl
        self.confirmation_ttl = confirmation_ttl
        if not self.db.exists():
            try:
                fd = os.open(self.db, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
                os.close(fd)
            except FileExistsError:
                pass
        if os.name == "posix" and (self.db.stat().st_mode & 0o077 or self.db.is_symlink()):
            raise SecurityError("State database must be private and not a symlink")
        with self.tx() as conn:
            for sql in SCHEMA.strip().split(";"):
                if sql.strip():
                    conn.execute(sql)

    @contextmanager
    def tx(self):
        conn = sqlite3.connect(self.db, timeout=10, isolation_level=None)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA foreign_keys=ON")
            conn.execute("PRAGMA synchronous=FULL")
            conn.execute("BEGIN IMMEDIATE")
            yield conn
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _audit(self, c, event, **fields):
        last = c.execute("SELECT seq,digest FROM audit ORDER BY seq DESC LIMIT 1").fetchone()
        seq, prev = (last["seq"]+1, last["digest"]) if last else (1,ZERO)
        payload = canonical({"event":event, "time":time.time(), **fields})
        digest = hashlib.sha256(canonical([seq,prev,payload]).encode()).hexdigest()
        c.execute("INSERT INTO audit VALUES(?,?,?,?)",(seq,payload,prev,digest))

    def verify_audit(self, token=None):
        """Trusted local inspection, or authenticated admin if token supplied."""
        with self.tx() as c:
            if token is not None and self._identity(c,token)["role"] != "admin":
                raise SecurityError("Admin required")
            prev, count = ZERO, 0
            for row in c.execute("SELECT * FROM audit ORDER BY seq"):
                count += 1
                expected = hashlib.sha256(canonical([count,prev,row["payload"]]).encode()).hexdigest()
                if row["seq"] != count or row["prev"] != prev or not hmac.compare_digest(expected,row["digest"]):
                    return False,count,prev
                prev = row["digest"]
            return True,count,prev

    def _insert_user(self,c,name,password,role):
        validate_user(name,password,role)
        salt = secrets.token_bytes(16)
        try:
            c.execute("INSERT INTO users(name,role,salt,digest) VALUES(?,?,?,?)",
                      (name,role,salt,password_hash(password,salt)))
        except sqlite3.IntegrityError as exc:
            raise SecurityError("Username already exists") from exc

    def bootstrap(self,name,password):
        """Trusted local owner only; once per database."""
        with self.tx() as c:
            if c.execute("SELECT 1 FROM users LIMIT 1").fetchone():
                raise SecurityError("Already initialized")
            self._insert_user(c,name,password,"admin")
            self._audit(c,"bootstrap",actor=name)

    def create_user(self,token,name,password,role):
        with self.tx() as c:
            actor = self._identity(c,token)
            if actor["role"] != "admin":
                raise SecurityError("Admin required")
            self._insert_user(c,name,password,role)
            self._audit(c,"create_user",actor=actor["name"],target=name,role=role)

    def local_session(self,name="Saul"):
        """Sesión local automática sin usuario/contraseña (app integrada).

        Crea la cuenta administradora interna si la base está vacía, con
        contraseña aleatoria no expuesta, y emite un token de sesión.
        """
        with self.tx() as c:
            row = c.execute("SELECT name FROM users WHERE name=?",(name,)).fetchone()
            if row is None:
                row = c.execute("SELECT name FROM users ORDER BY rowid LIMIT 1").fetchone()
            if row is None:
                self._insert_user(c,name,secrets.token_urlsafe(32),"admin")
                self._audit(c,"bootstrap_local",actor=name)
                row = {"name":name}
            token = secrets.token_urlsafe(32)
            c.execute("INSERT INTO sessions VALUES(?,?,?)",
                      (token_hash(token),row["name"],time.time()+86400))
            self._audit(c,"login_local",actor=row["name"])
            return token

    def login(self,name,password):
        if type(name) is not str or len(name)>64:
            raise SecurityError("Invalid credentials")
        with self.tx() as c:
            row = c.execute("SELECT * FROM users WHERE name=?",(name,)).fetchone()
            now = time.time()
            digest = password_hash(password,row["salt"] if row else bytes(16))
            match = row is not None and hmac.compare_digest(digest,row["digest"])
            if row and row["locked_until"] > now:
                match = False
            if match:
                token = secrets.token_urlsafe(32)
                c.execute("UPDATE users SET failures=0,locked_until=0 WHERE name=?",(name,))
                c.execute("INSERT INTO sessions VALUES(?,?,?)",(token_hash(token),name,now+self.session_ttl))
                self._audit(c,"login_ok",actor=name)
                return token
            if row and row["locked_until"] <= now:
                failures = row["failures"]+1
                c.execute("UPDATE users SET failures=?,locked_until=? WHERE name=?",
                          (0 if failures>=5 else failures,now+60 if failures>=5 else 0,name))
            self._audit(c,"login_failed",actor=name if row else "unknown")
        raise SecurityError("Invalid credentials or temporarily locked")

    def _identity(self,c,token):
        key = token_hash(token)
        row = c.execute("SELECT u.name,u.role,s.token FROM sessions s JOIN users u ON u.name=s.name WHERE s.token=? AND s.expires>?",(key,time.time())).fetchone()
        if not row:
            raise SecurityError("Invalid or expired session")
        return row

    def logout(self,token):
        with self.tx() as c:
            actor = self._identity(c,token)
            c.execute("DELETE FROM confirmations WHERE session=?",(actor["token"],))
            c.execute("DELETE FROM sessions WHERE token=?",(actor["token"],))
            self._audit(c,"logout",actor=actor["name"])

    def _check_input(self,op,resource,context):
        if type(op) is not str or not 1<=len(op)<=64 or type(resource) is not str or not 1<=len(resource)<=1024 or any(ord(ch)<32 for ch in resource):
            raise SecurityError("Malformed action")
        if context is not None and (not isinstance(context,frozenset) or not context <= BASE.keys()):
            raise SecurityError("Invalid trusted context")

    def _classify(self,actor,op,resource,context):
        def allowed(action):
            return (actor["role"] in self.policy.grants.get(action,()) and
                    (context is None or action in context))
        if op not in BASE:
            return Decision(State.DENIED,op,resource,"Unknown operation")
        if not allowed(op):
            alt = self.policy.alternatives.get(op)
            if alt and allowed(alt):
                return Decision(State.TRANSFORMED,op,resource,"Alternative proposal only",alt)
            return Decision(State.DENIED,op,resource,"Insufficient permissions or context restriction")
        if op in self.policy.critical:
            return Decision(State.CONFIRM,op,resource,"Explicit approval required")
        return Decision(State.ALLOWED,op,resource,"Authorized by all layers")

    def _record_decision(self,c,actor,d):
        self._audit(c,"decision",actor=actor["name"],operation=d.operation,
                    resource_digest=hashlib.sha256(d.resource.encode()).hexdigest(),
                    state=d.state.value,reason=d.reason,alternative=d.alternative,
                    policy=self.policy.fingerprint)

    def evaluate(self,token,operation,resource,*,context=None):
        self._check_input(operation,resource,context)
        with self.tx() as c:
            actor = self._identity(c,token)
            d = self._classify(actor,operation,resource,context)
            if d.state == State.CONFIRM:
                cid = secrets.token_urlsafe(24)
                c.execute("INSERT INTO confirmations(id,session,operation,resource,policy,expires) VALUES(?,?,?,?,?,?)",
                          (cid,actor["token"],operation,resource,self.policy.fingerprint,time.time()+self.confirmation_ttl))
                d = Decision(d.state,operation,resource,d.reason,confirmation_id=cid)
            self._record_decision(c,actor,d)
            return d

    def dispatch(self,token,operation,resource,handlers,*,context=None,approval=None):
        """Trusted host only. approval must be supplied by human-facing UI, never the model."""
        self._check_input(operation,resource,context)
        if operation not in handlers or not callable(handlers[operation]):
            raise SecurityError("No registered handler")
        handler = handlers[operation]
        with self.tx() as c:
            actor = self._identity(c,token)
            d = self._classify(actor,operation,resource,context)
            granted = d.state == State.ALLOWED
            if d.state == State.CONFIRM and type(approval) is str:
                updated = c.execute("UPDATE confirmations SET used=1 WHERE id=? AND session=? AND operation=? AND resource=? AND policy=? AND expires>? AND used=0",
                      (approval,actor["token"],operation,resource,self.policy.fingerprint,time.time()))
                granted = updated.rowcount == 1
            event_id = secrets.token_hex(16)
            self._audit(c,"dispatch_authorized" if granted else "dispatch_denied",actor=actor["name"],
                        operation=operation,resource_digest=hashlib.sha256(resource.encode()).hexdigest(),
                        policy=self.policy.fingerprint,event_id=event_id)
        if not granted:
            raise SecurityError("Action denied or approval missing/expired/used")
        # Callback executes after durable authorization and single-use consumption.
        try:
            result = handler(resource)
        except BaseException:
            with self.tx() as c:
                self._audit(c,"dispatch_failed",event_id=event_id)
            raise
        with self.tx() as c:
            self._audit(c,"dispatch_completed",event_id=event_id)
        return result
