"""Private, per-account memory in the existing ST-MEO database."""
from .util import bounded_text
import time

class Memory:
    def __init__(self, engine, token):
        self.engine,self.token=engine,token
        with engine.tx() as c:
            engine._identity(c,token)
            c.execute("""CREATE TABLE IF NOT EXISTS omega_memory(
                id INTEGER PRIMARY KEY, owner TEXT NOT NULL REFERENCES users(name),
                created REAL NOT NULL, note TEXT NOT NULL)""")
    def add(self,note):
        bounded_text(note,2000)
        with self.engine.tx() as c:
            actor=self.engine._identity(c,self.token)
            c.execute("INSERT INTO omega_memory(owner,created,note) VALUES(?,?,?)",(actor["name"],time.time(),note))
            c.execute("""DELETE FROM omega_memory WHERE owner=? AND id NOT IN
                (SELECT id FROM omega_memory WHERE owner=? ORDER BY id DESC LIMIT 100)""",(actor["name"],actor["name"]))
            self.engine._audit(c,"omega_memory_add",actor=actor["name"])
    def search(self,query="",limit=5):
        bounded_text(query,2000,allow_empty=True)
        if type(limit) is not int or not 1<=limit<=10: raise ValueError("Invalid limit")
        with self.engine.tx() as c:
            actor=self.engine._identity(c,self.token)
            rows=c.execute("""SELECT note FROM omega_memory WHERE owner=?
                AND instr(lower(note),lower(?))>0 ORDER BY id DESC LIMIT ?""",(actor["name"],query,limit))
            return [r["note"] for r in rows]
    def clear(self):
        with self.engine.tx() as c:
            actor=self.engine._identity(c,self.token)
            count=c.execute("DELETE FROM omega_memory WHERE owner=?",(actor["name"],)).rowcount
            self.engine._audit(c,"omega_memory_clear",actor=actor["name"],count=count)
            return count
