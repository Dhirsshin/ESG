"""Deterministic Scope 2 indirect electricity emissions (location-based & market-based)."""
from .emission_factors import get_factor
from .units import convert


def calc_scope2_location(electricity_value: float, unit: str = "MWh", region: str = "India") -> dict:
    ef_name = "grid_electricity_india" if region.lower() == "india" else "grid_electricity_us"
    ef = get_factor(ef_name, region=region)
    mwh = convert(electricity_value, unit, "MWh")
    result = round(mwh * float(ef["value"]), 6)
    return {
        "name": "scope_2_location_based",
        "inputs": {
            "electricity_value": electricity_value,
            "unit": unit,
            "mwh": round(mwh, 6),
            "region": region,
        },
        "formula": f"{round(mwh, 6)} MWh * {ef['value']} {ef['unit']}",
        "ef_id": ef["id"],
        "ef_version": ef["version"],
        "ef_source": ef["source"],
        "result": result,
        "unit": "tCO2e",
    }


def calc_scope2_market(
    total_electricity_value: float,
    renewable_electricity_value: float = 0.0,
    unit: str = "MWh",
    region: str = "India",
    supplier_ef_tco2e_per_mwh: float | None = None,
) -> dict:
    total_mwh = convert(total_electricity_value, unit, "MWh")
    ren_mwh = min(total_mwh, max(0.0, convert(renewable_electricity_value, unit, "MWh")))
    grid_mwh = max(0.0, total_mwh - ren_mwh)

    ef_name = "grid_electricity_india" if region.lower() == "india" else "grid_electricity_us"
    ef = get_factor(ef_name, region=region)
    eff_factor = float(supplier_ef_tco2e_per_mwh) if supplier_ef_tco2e_per_mwh is not None else float(ef["value"])
    result = round(grid_mwh * eff_factor, 6)

    return {
        "name": "scope_2_market_based",
        "inputs": {
            "total_mwh": round(total_mwh, 6),
            "renewable_mwh": round(ren_mwh, 6),
            "residual_grid_mwh": round(grid_mwh, 6),
            "region": region,
            "supplier_ef_override": supplier_ef_tco2e_per_mwh,
        },
        "formula": f"({round(total_mwh, 6)} - {round(ren_mwh, 6)}) MWh * {eff_factor} tCO2e/MWh",
        "ef_id": ef["id"],
        "ef_version": ef["version"],
        "ef_source": ef["source"],
        "result": result,
        "unit": "tCO2e",
    }
