import pytest
from pydantic import BaseModel
from app import config, db
from app.core import faults, registry
from app.core.base_agent import BaseAgent


class NumOut(BaseModel):
    metrics: list


class Alpha(BaseAgent):
    name = "alpha"; description = "test agent A (real code, test-only)"
    output_schema = NumOut
    def run(self, inputs, state):
        return {"metrics": [{"name": "energy", "value": 10}]}


class Beta(BaseAgent):
    name = "beta"; description = "test agent B"
    def run(self, inputs, state):
        total = sum(m["value"] for m in state["metrics"])
        return {"calculations": [{"name": "double", "result": total * 2}]}


class Gamma(BaseAgent):
    name = "gamma"; description = "test agent C"
    def run(self, inputs, state):
        return {"report": {"summary_value": state["calculations"][0]["result"]}}


class BadOut(BaseAgent):
    name = "badout"; description = "returns invalid output"
    output_schema = NumOut
    def run(self, inputs, state):
        return {"metrics": "not-a-list"}


@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", str(tmp_path / "t.db"))
    monkeypatch.setattr(config, "BACKOFF_BASE_S", 0)
    faults.clear()
    registry.REGISTRY.clear()
    for c in (Alpha, Beta, Gamma, BadOut):
        registry.register(c)
    db.init_db()
    registry.sync_to_db()
    yield
    faults.clear()
