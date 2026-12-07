"""BaseAgent: every agent subclasses this. The __call__ wrapper owns logging, schema
validation, retries, checkpointing and status, so no agent can skip observability."""
import time
from typing import ClassVar
from pydantic import BaseModel, ConfigDict, ValidationError
from .. import config, db
from . import faults
from .context import current


class Open(BaseModel):
    model_config = ConfigDict(extra="allow")


class AgentFailure(RuntimeError):
    def __init__(self, agent: str, cause: Exception):
        super().__init__(f"Agent '{agent}' failed: {cause!r}")
        self.agent, self.cause = agent, cause


class BaseAgent:
    name: ClassVar[str] = "base"
    description: ClassVar[str] = ""
    version: ClassVar[str] = "1.0"
    input_schema: ClassVar[type[BaseModel]] = Open
    output_schema: ClassVar[type[BaseModel]] = Open
    tools: ClassVar[list[str]] = []

    def run(self, inputs: BaseModel, state: dict) -> dict:
        raise NotImplementedError

    # -- wrapper -----------------------------------------------------------
    def __call__(self, state: dict) -> dict:
        run_id = state["run_id"]
        done = list(state.get("completed", []))
        if self.name in done or state.get("paused"):  # resume or paused: skip
            return {}
        last_exc: Exception | None = None
        for attempt in range(1, config.MAX_RETRIES + 1):
            t0 = time.perf_counter()
            rid = db.execute(
                "INSERT INTO agent_runs(run_id,agent,attempt,status,retries,started_at) VALUES(?,?,?,?,?,?)",
                (run_id, self.name, attempt, "running", attempt - 1, db.now()))
            db.execute("UPDATE agents SET status='running', last_run_at=? WHERE name=?", (db.now(), self.name))
            token = current.set({"run_id": run_id, "agent": self.name, "agent_run_id": rid})
            retryable = True
            try:
                faults.check(self.name)
                try:
                    inputs = self.input_schema.model_validate(state)
                except ValidationError:
                    retryable = False
                    raise
                db.execute("UPDATE agent_runs SET input=? WHERE id=?", (db.dumps(inputs.model_dump()), rid))
                result = self.run(inputs, state) or {}
                try:
                    out = self.output_schema.model_validate(result).model_dump()
                except ValidationError:
                    retryable = False
                    raise
                self._finish(rid, t0, "success", out=out)
                update = {**out, "completed": done + [self.name]}
                self._checkpoint(run_id, {**state, **update})
                db.execute("UPDATE agents SET status='idle', last_error=NULL WHERE name=?", (self.name,))
                db.audit(run_id, "agent", self.name, "completed", self.name, {"attempt": attempt})
                return update
            except Exception as e:
                last_exc = e
                self._finish(rid, t0, "failed", err=repr(e))
                db.audit(run_id, "agent", self.name, "attempt_failed", self.name,
                         {"attempt": attempt, "error": repr(e)})
                if not retryable:
                    break
                if attempt < config.MAX_RETRIES:
                    time.sleep(config.BACKOFF_BASE_S * 2 ** (attempt - 1))
            finally:
                current.reset(token)
        db.execute("UPDATE agents SET status='failed', last_error=? WHERE name=?", (repr(last_exc), self.name))
        raise AgentFailure(self.name, last_exc)

    def _finish(self, rid, t0, status, out=None, err=None):
        agg = db.query_one("SELECT COALESCE(SUM(tokens_in),0) ti, COALESCE(SUM(tokens_out),0) to_, "
                           "COALESCE(SUM(cost),0) c FROM llm_calls WHERE agent_run_id=?", (rid,))
        db.execute("UPDATE agent_runs SET status=?,output=?,error=?,tokens_in=?,tokens_out=?,cost=?,"
                   "latency_ms=?,ended_at=? WHERE id=?",
                   (status, db.dumps(out) if out is not None else None, err, agg["ti"], agg["to_"], agg["c"],
                    int((time.perf_counter() - t0) * 1000), db.now(), rid))

    @staticmethod
    def _checkpoint(run_id, merged_state):
        db.execute("UPDATE workflow_runs SET checkpoint=? WHERE id=?", (db.dumps(merged_state, 5_000_000), run_id))
