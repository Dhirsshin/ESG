"""Deterministic Scope 3 value chain emissions calculations."""
from .emission_factors import get_factor


def calc_scope3(activity_value: float, unit: str, category: str = "business_travel_air_short") -> dict:
    ef = get_factor(category)
    result = round(float(activity_value) * float(ef["value"]), 6)
    return {
        "name": f"scope_3_{category}",
        "inputs": {
            "activity_value": activity_value,
            "unit": unit,
            "category": category,
        },
        "formula": f"{activity_value} {unit} * {ef['value']} {ef['unit']}",
        "ef_id": ef["id"],
        "ef_version": ef["version"],
        "ef_source": ef["source"],
        "result": result,
        "unit": "tCO2e",
    }
