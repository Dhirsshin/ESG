"""Pint-based unit conversion helpers for deterministic ESG calculations."""
from ..ingestion.metric_extractor import normalize_unit, ureg


def convert(value: float, from_unit: str, to_unit: str) -> float:
    if from_unit.strip().lower() == to_unit.strip().lower():
        return float(value)
    src = "metric_ton" if from_unit.strip().lower() in ("t", "mt", "tonne", "tonnes") else from_unit
    dst = "metric_ton" if to_unit.strip().lower() in ("t", "mt", "tonne", "tonnes") else to_unit
    q = (value * ureg(src)).to(dst)
    return float(q.magnitude)


__all__ = ["ureg", "normalize_unit", "convert"]
