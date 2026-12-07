"""Deterministic intensity KPI calculations."""


def calc_intensity(
    numerator_value: float,
    numerator_unit: str,
    denominator_value: float,
    denominator_unit: str,
    name: str = "ghg_intensity",
) -> dict:
    if denominator_value <= 0:
        raise ValueError("Denominator must be positive for intensity calculation")
    result = round(float(numerator_value) / float(denominator_value), 6)
    return {
        "name": name,
        "inputs": {
            "numerator_value": numerator_value,
            "numerator_unit": numerator_unit,
            "denominator_value": denominator_value,
            "denominator_unit": denominator_unit,
        },
        "formula": f"{numerator_value} {numerator_unit} / {denominator_value} {denominator_unit}",
        "ef_id": None,
        "ef_version": "N/A",
        "ef_source": "Direct ratio",
        "result": result,
        "unit": f"{numerator_unit}/{denominator_unit}",
    }
