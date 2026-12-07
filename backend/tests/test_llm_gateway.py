from types import SimpleNamespace as NS
from pydantic import BaseModel
from app import config, db
from app.core.base_agent import BaseAgent
from app.core.llm_gateway import LLMGateway
from app.core import registry
from app.workflows import graph


class FakeClient:
    """Test double for the Anthropic SDK client (tests only)."""
    def __init__(self, texts): self.texts = list(texts); self.messages = self
    def create(self, **kw):
        return NS(content=[NS(type="text", text=self.texts.pop(0))], usage=NS(input_tokens=100, output_tokens=40))


class Ans(BaseModel):
    value: float


def test_gateway_logs_tokens_cost_and_links_to_agent_run(monkeypatch):
    monkeypatch.setattr(config, "PRICE_IN_PER_MTOK", 3.0)
    monkeypatch.setattr(config, "PRICE_OUT_PER_MTOK", 15.0)
    gw = LLMGateway(client=FakeClient(['```json\n{"value": 4.2}\n```']))

    class Llm(BaseAgent):
        name = "llm_agent"; description = "uses the gateway"
        def run(self, inputs, state):
            return {"report": {"v": gw.complete_json("q", Ans).value}}

    registry.register(Llm); registry.sync_to_db()
    rid = graph.start_workflow("o", ["llm_agent"]); graph.execute(rid)
    call = db.query_one("SELECT * FROM llm_calls WHERE run_id=?", (rid,))
    assert call["tokens_in"] == 100 and call["tokens_out"] == 40
    assert abs(call["cost"] - (100 * 3 + 40 * 15) / 1e6) < 1e-12
    ar = db.query_one("SELECT * FROM agent_runs WHERE run_id=?", (rid,))
    assert ar["tokens_in"] == 100 and ar["cost"] == call["cost"] and call["agent_run_id"] == ar["id"]


def test_complete_json_retries_on_invalid_json():
    gw = LLMGateway(client=FakeClient(["not json", '{"value": 1}']))
    assert gw.complete_json("q", Ans).value == 1
