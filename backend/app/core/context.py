from contextvars import ContextVar
# {"run_id":..., "agent":..., "agent_run_id":...} for the agent attempt currently executing
current: ContextVar[dict | None] = ContextVar("agent_ctx", default=None)
