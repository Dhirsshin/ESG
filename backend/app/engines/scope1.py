"""Deterministic Scope 1 direct emissions calculations."""
from .emission_factors import get_factor
from .units import convert


def calc_scope1(activity_value: float, activity_unit: str, fuel_type: str = "diesel_stationary") -> dict:
    ef = get_factor(fuel_type)
    ef_denom = ef["unit"].split("/")[-1]  # e.g. 'L' or 'MWh'
    conv_val = convert(activity_value, activity_unit, ef_denom)
    result = round(conv_val * float(ef["value"]), 6)
    return {
        "name": f"scope_1_{fuel_type}",
        "inputs": {
            "activity_value": activity_value,
            "activity_unit": activity_unit,
            "converted_value": round(conv_val, 6),
            "converted_unit": ef_denom,
            "fuel_type": fuel_type,
        },
        "formula": f"{round(conv_val, 6)} {ef_denom} * {ef['value']} {ef['unit']}",
        "ef_id": ef["id"],
        "ef_version": ef["version"],
        "ef_source": ef["source"],
        "result": result,
        "unit": "tCO2e",
    }
