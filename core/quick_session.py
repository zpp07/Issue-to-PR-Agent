"""Short local conversation history with optimistic concurrency and durable charge guards."""
import json
import sqlite3
import uuid

from core.client import resolve_model


class Session:
    def __init__(self, root):
        self.root = root.resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(self.root / "sessions.sqlite3", isolation_level=None)
        self.db.execute("CREATE TABLE IF NOT EXISTS sessions(id TEXT PRIMARY KEY, version INTEGER, data TEXT, updated TEXT)")
        self.new()

    def new(self):
        self.id = uuid.uuid4().hex[:12]
        self.rev = 0
        self.s = dict(repo="", number=None, items=[], job="", batch="", model=resolve_model(),
                      budget=2., keep=False, history=[], pending="", chat={}, repair={})
        self.db.execute("INSERT INTO sessions VALUES (?,0,?,datetime('now'))", (self.id, json.dumps(self.s)))

    def save(self):
        cur = self.db.execute("UPDATE sessions SET data=?,version=version+1,updated=datetime('now') "
                              "WHERE id=? AND version=?", (json.dumps(self.s), self.id, self.rev))
        if not cur.rowcount:
            raise RuntimeError("会话已被其他终端更新，请 /resume " + self.id)
        self.rev += 1

    def resume(self, sid):
        row = self.db.execute("SELECT version,data FROM sessions WHERE id=?", (sid,)).fetchone()
        if not row:
            raise ValueError("找不到会话，请 /history")
        self.id, self.rev, self.s = sid, row[0], json.loads(row[1])

    def sessions(self):
        for sid, raw in self.db.execute("SELECT id,data FROM sessions ORDER BY updated DESC,rowid DESC LIMIT 30"):
            s = json.loads(raw)
            yield f"{sid}  {s['repo']} #{s['number'] or '-'}  {s['job'] or s['batch']}  {s['pending']}"

    def available(self):
        return self.s["budget"] - self.s.get("background", {}).get("reserve", 0) - sum(self.s[k].get("estimated_rmb", 0) for k in ("chat","repair"))

    def begin(self, action):
        if self.s["pending"] or any(self.s[k].get("unknown") for k in ("chat","repair")):
            raise ValueError("上次操作未结算或用量未知。请核对账本，当前会话仅允许免费操作")
        if self.available() <= 0:
            raise ValueError("本会话已达预算")
        self.s["pending"] = action
        self.save()

    def finish(self, kind, usage):
        bucket = self.s[kind]
        for k in ("tokens","calls","estimated_rmb","unknown"):
            bucket[k] = bucket.get(k,0) + usage.get(k,0)
        self.s["pending"] = ""
        self.save()

    def cost(self):
        lines = []
        for key, name in [("chat","对话"),("repair","修复")]:
            u = self.s[key]
            lines.append(f"{name} {u.get('calls',0)} 次 · {u.get('tokens',0)} tokens · "
                         f"估算 ¥{u.get('estimated_rmb',0):.5f} · 未知 {u.get('unknown',0)} 次")
        if self.s.get("background"):
            lines.append(f"后台任务 {self.s['background']['key']} 预留 ¥{self.s['background']['reserve']:.5f}")
        lines.append(f"会话余额估算 ¥{self.available():.5f} / {self.s['budget']} · 输入/输出 ¥2/8 每百万 tokens")
        if self.s["pending"]:
            lines.append("未结算 " + self.s["pending"])
        return "\n".join(lines)
