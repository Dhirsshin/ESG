"""Tool-call tracing: wrap any tool use so it shows up in the dashboard."""
import time
from contextlib import contextmanager
from .. import db
from .context import current


@contextmanager
def traced_tool(tool: str, **args):
    ctx = current.get() or {}
    t0 = time.perf_counter()
    status, err = "ok", None
    try:
        yield
    except Exception as e:
        status, err = "error", repr(e)
        raise
    finally:
        db.execute(
            "INSERT INTO tool_calls(agent_run_id,run_id,agent,tool,args,latency_ms,status,error,at) VALUES(?,?,?,?,?,?,?,?,?)",
            (ctx.get("agent_run_id"), ctx.get("run_id"), ctx.get("agent"), tool, db.dumps(args, 2000),
             int((time.perf_counter() - t0) * 1000), status, err, db.now()))
