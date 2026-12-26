"""单机对话存储。按会话串行处理，模型请求期间不持有数据库连接。"""
import hashlib
import json
import sqlite3
import time
from contextlib import closing, contextmanager
from dataclasses import dataclass, asdict, field
from pathlib import Path
from secrets import token_urlsafe
from threading import Lock
from typing import Optional

from fastapi import HTTPException

DB_PATH = Path(__file__).resolve().parents[1] / ".chat_memory" / "sessions.sqlite3"
LOCKS = [Lock() for _ in range(128)]
RETENTION = 30 * 86400


@dataclass
class Conversation:
    history: list = field(default_factory=list)
    evidence: str = ""
    notes: str = ""
    preview_id: str = ""
    focus: str = ""
    preview: Optional[dict] = None
    preview_turn: int = -1

    def append(self, user, reply, **info):
        self.history.append({"user": user, "reply": reply, **info})
        if len(self.history) > 50:
            self.history.pop(0)
            self.preview_turn -= 1

    def messages(self):
        return [msg for turn in self.history[-10:] for msg in (
            {"role": "user", "content": turn["user"]},
            {"role": "assistant", "content": turn["reply"][:4000]}
        )]

    def public(self):
        turns = self.history.copy()
        if self.preview and self.preview_turn >= 0:
            turns[self.preview_turn] = dict(turns[self.preview_turn], preview=self.preview["llm_result"],
                                            focus=self.focus, preview_id=self.preview_id)
        return {"turns": turns, "notes": self.notes}


def design_id(case):
    # 上游用每次请求生成的 request_id 作为 caseId，重启后可能变化。
    design = {k: case.get(k) for k in ("projectName", "raw_text", "functions", "relations", "events")}
    if not case.get("request_id") or case.get("caseId") != case["request_id"]:
        design["caseId"] = case.get("caseId")
    return hashlib.sha256(json.dumps(design, sort_keys=True).encode()).hexdigest()


@contextmanager
def database():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(DB_PATH, timeout=10)) as db, db:
        db.execute("""CREATE TABLE IF NOT EXISTS sessions (
            id TEXT PRIMARY KEY, design TEXT NOT NULL, updated REAL NOT NULL, body TEXT NOT NULL
        )""")
        db.execute("DELETE FROM sessions WHERE updated < ?", (time.time() - RETENTION,))
        yield db


@contextmanager
def conversation(key, case, *, write=True):
    new = key is None
    key = token_urlsafe(24) if new else key
    design = design_id(case)
    with LOCKS[hash(key) % len(LOCKS)]:
        if new:
            session = Conversation()
        else:
            with database() as db:
                row = db.execute("SELECT body FROM sessions WHERE id=? AND design=?", (key, design)).fetchone()
            if not row:
                raise HTTPException(409, "会话已过期或当前设计已变化，请新建对话")
            session = Conversation(**json.loads(row[0]))
        yield key, session
        if write:
            with database() as db:
                db.execute("INSERT OR REPLACE INTO sessions VALUES (?,?,?,?)",
                           (key, design, time.time(), json.dumps(asdict(session), ensure_ascii=False)))


def forget(key, case):
    with LOCKS[hash(key) % len(LOCKS)], database() as db:
        db.execute("DELETE FROM sessions WHERE id=? AND design=?", (key, design_id(case)))
