import json, sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from . import config

SCHEMA = Path(__file__).with_name("schema.sql")


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@contextmanager
def conn():
    Path(config.DB_PATH).parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(config.DB_PATH, timeout=30)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA journal_mode=WAL")
    try:
        yield c
        c.commit()
    finally:
        c.close()


def init_db():
    with conn() as c:
        c.executescript(SCHEMA.read_text())


def execute(sql: str, params: tuple = ()) -> int:
    with conn() as c:
        return c.execute(sql, params).lastrowid


def query(sql: str, params: tuple = ()) -> list[dict]:
    with conn() as c:
        return [dict(r) for r in c.execute(sql, params).fetchall()]


def query_one(sql: str, params: tuple = ()) -> dict | None:
    rows = query(sql, params)
    return rows[0] if rows else None


def dumps(obj, limit: int = 20000) -> str:
    s = json.dumps(obj, default=str)
    return s if len(s) <= limit else s[:limit] + "...[truncated]"


def audit(run_id, entity, entity_id, action, actor="system", detail=None):
    execute("INSERT INTO audit_log(run_id,entity,entity_id,action,actor,detail,at) VALUES(?,?,?,?,?,?,?)",
            (run_id, entity, str(entity_id), action, actor, dumps(detail) if detail else None, now()))
