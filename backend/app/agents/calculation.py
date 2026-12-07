"""Calculation Agent: deterministic Scope 1, 2 (location & market), 3, and intensity KPIs."""
import json
from typing import ClassVar
from pydantic import BaseModel, ConfigDict, Field
from .. import db
from ..core.base_agent import BaseAgent
from ..core.registry import register
from ..core.tracing import traced_tool
from ..engines.emission_factors import seed_emission_factors
from ..engines.intensity import calc_intensity
from ..engines.scope1 import calc_scope1
from ..engines.scope2 import calc_scope2_location, calc_scope2_market
from ..engines.scope3 import calc_scope3


class CalcIn(BaseModel):
    model_config = ConfigDict(extra="allow")
    run_id: str
    params: dict = Field(default_factory=dict)


class CalcOut(BaseModel):
    calculations: list[dict]


def _save_calc(run_id: str, c: dict) -> dict:
    cid = db.execute(
        "INSERT INTO calculations(run_id,name,inputs,formula,ef_id,ef_version,result,unit,at) "
        "VALUES(?,?,?,?,?,?,?,?,?)",
        (
            run_id,
            c["name"],
            json.dumps(c["inputs"]),
            c["formula"],
            c.get("ef_id"),
            c.get("ef_version"),
            c["result"],
            c["unit"],
            db.now(),
        ),
    )
    return {**c, "id": cid}


@register
class CalculationAgent(BaseAgent):
    name: ClassVar[str] = "calculation"
    description: ClassVar[str] = (
        "Computes Scope 1, Scope 2 (location & market-based), Scope 3, and intensity KPIs "
        "deterministically in Python using versioned, referenced emission factors."
    )
    version: ClassVar[str] = "1.0"
    input_schema: ClassVar[type[BaseModel]] = CalcIn
    output_schema: ClassVar[type[BaseModel]] = CalcOut
    tools: ClassVar[list[str]] = [
        "seed_emission_factors",
        "calc_scope1",
        "calc_scope2_location",
        "calc_scope2_market",
        "calc_scope3",
        "calc_intensity",
    ]

    def run(self, inputs: CalcIn, state: dict) -> dict:
        with traced_tool("seed_emission_factors"):
            seed_emission_factors()

        params = inputs.params or {}
        region = params.get("region", "India")
        results: list[dict] = []

        # 1. Explicit activities passed in params
        for act in params.get("activities", []):
            kind = act.get("type")
            if kind == "scope1":
                with traced_tool("calc_scope1", **act):
                    c = calc_scope1(act["value"], act["unit"], act.get("fuel_type", "diesel_stationary"))
                    results.append(_save_calc(inputs.run_id, c))
            elif kind == "scope2_location":
                with traced_tool("calc_scope2_location", **act):
                    c = calc_scope2_location(act["value"], act.get("unit", "MWh"), act.get("region", region))
                    results.append(_save_calc(inputs.run_id, c))
            elif kind == "scope2_market":
                with traced_tool("calc_scope2_market", **act):
                    c = calc_scope2_market(
                        act["value"],
                        act.get("renewable_value", 0.0),
                        act.get("unit", "MWh"),
                        act.get("region", region),
                        act.get("supplier_ef"),
                    )
                    results.append(_save_calc(inputs.run_id, c))
            elif kind == "scope3":
                with traced_tool("calc_scope3", **act):
                    c = calc_scope3(act["value"], act.get("unit", "pkm"), act.get("category", "business_travel_air_short"))
                    results.append(_save_calc(inputs.run_id, c))
            elif kind == "intensity":
                with traced_tool("calc_intensity", **act):
                    c = calc_intensity(
                        act["numerator"],
                        act["numerator_unit"],
                        act["denominator"],
                        act["denominator_unit"],
                        act.get("name", "ghg_intensity"),
                    )
                    results.append(_save_calc(inputs.run_id, c))

        # 2. Auto-derive Scope 2 from extracted electricity metrics if not already calculated
        if not any(r["name"] == "scope_2_location_based" for r in results):
            metrics = state.get("metrics") or db.query("SELECT * FROM metrics WHERE run_id=?", (inputs.run_id,))
            elec = next((m for m in metrics if m["name"] == "electricity_consumption"), None)
            ren = next((m for m in metrics if m["name"] == "renewable_energy"), None)
            if elec:
                with traced_tool("calc_scope2_location", metric_id=elec.get("id")):
                    c_loc = calc_scope2_location(elec["normalized_value"], elec["normalized_unit"], region=region)
                    results.append(_save_calc(inputs.run_id, c_loc))
                with traced_tool("calc_scope2_market", metric_id=elec.get("id")):
                    ren_val = ren["normalized_value"] if ren else 0.0
                    c_mkt = calc_scope2_market(elec["normalized_value"], ren_val, elec["normalized_unit"], region=region)
                    results.append(_save_calc(inputs.run_id, c_mkt))

        return {"calculations": results}
