from fastapi.testclient import TestClient

from app import db
from app.agents.calculation import CalculationAgent
from app.core import registry
from app.engines.intensity import calc_intensity
from app.engines.scope1 import calc_scope1
from app.engines.scope2 import calc_scope2_location, calc_scope2_market
from app.engines.scope3 import calc_scope3
from app.main import app
from app.workflows import graph


def test_hand_computed_scope1_scope2_scope3_and_intensity():
    # 1. Scope 1: 10,000 litres diesel * 0.00268779 tCO2e/L = 26.8779 tCO2e
    s1 = calc_scope1(10_000, "L", "diesel_stationary")
    assert abs(s1["result"] - 26.8779) < 1e-6
    assert s1["ef_version"] == "2024.1"
    assert "DEFRA" in s1["ef_source"]

    # 2. Scope 1 natural gas with unit conversion: 360 GJ = 100 MWh * 0.18293 tCO2e/MWh = 18.293 tCO2e
    s1_gas = calc_scope1(360, "GJ", "natural_gas")
    assert abs(s1_gas["result"] - 18.293) < 1e-5

    # 3. Scope 2 location-based India: 500,000 kWh = 500 MWh * 0.716 tCO2e/MWh = 358.0 tCO2e
    s2_loc = calc_scope2_location(500_000, "kWh", region="India")
    assert abs(s2_loc["result"] - 358.0) < 1e-6
    assert "CEA India" in s2_loc["ef_source"]

    # 4. Scope 2 market-based India: 500 MWh total, 200 MWh renewable -> 300 MWh * 0.716 = 214.8 tCO2e
    s2_mkt = calc_scope2_market(500, 200, "MWh", region="India")
    assert abs(s2_mkt["result"] - 214.8) < 1e-6

    # 5. Scope 3 business travel: 100,000 pkm * 0.00015573 = 15.573 tCO2e
    s3 = calc_scope3(100_000, "pkm", "business_travel_air_short")
    assert abs(s3["result"] - 15.573) < 1e-6

    # 6. Intensity: 400 tCO2e / 200 INR Cr = 2.0 tCO2e/INR Cr
    kpi = calc_intensity(400.0, "tCO2e", 200.0, "INR Cr")
    assert kpi["result"] == 2.0


def test_calculation_agent_workflow_and_api():
    registry.register(CalculationAgent)
    registry.sync_to_db()

    activities = [
        {"type": "scope1", "value": 1000, "unit": "L", "fuel_type": "diesel_stationary"},
        {"type": "scope2_location", "value": 100, "unit": "MWh", "region": "India"},
        {"type": "scope2_market", "value": 100, "renewable_value": 40, "unit": "MWh", "region": "India"},
        {"type": "intensity", "numerator": 74.28779, "numerator_unit": "tCO2e", "denominator": 50, "denominator_unit": "INR Cr"},
    ]
    rid = graph.start_workflow("Compute GHG inventory", ["calculation"], {"activities": activities, "region": "India"})
    graph.execute(rid)
    wf = db.query_one("SELECT * FROM workflow_runs WHERE id=?", (rid,))
    assert wf["status"] == "completed"

    with TestClient(app) as client:
        calcs = client.get("/calculations", params={"run_id": rid}).json()
        assert len(calcs) == 4
        by_name = {c["name"]: c for c in calcs}
        assert abs(by_name["scope_1_diesel_stationary"]["result"] - 2.68779) < 1e-6
        assert abs(by_name["scope_2_location_based"]["result"] - 71.6) < 1e-6
        assert abs(by_name["scope_2_market_based"]["result"] - 42.96) < 1e-6
        assert len(client.get("/emission-factors").json()) >= 8
