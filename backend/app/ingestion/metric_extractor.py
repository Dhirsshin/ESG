"""Deterministic ESG metric extraction and Pint-based unit normalization."""
import re
from typing import Any
import pint
from .parsers import ParsedBlock

ureg = pint.UnitRegistry()
ureg.define("tCO2e = 1000 * kilogram = tco2e")
ureg.define("kgCO2e = 1 * kilogram = kgco2e")
ureg.define("MtCO2e = 1000000 * tCO2e = mtco2e")
ureg.define("gCO2e = 0.001 * kilogram = gco2e")
ureg.define("kL = 1000 * liter = kl = KL")
ureg.define("ML = 1000000 * liter = ml_water")
ureg.define("MT = 1000 * kilogram = metric_ton_esg")

_UNIT_CANONICAL: dict[str, tuple[str, str]] = {
    # emissions -> tCO2e
    "tco2e": ("tCO2e", "tCO2e"),
    "tco2": ("tCO2e", "tCO2e"),
    "mtco2e": ("MtCO2e", "tCO2e"),
    "milliontonnes": ("MtCO2e", "tCO2e"),
    "milliontonnesco2e": ("MtCO2e", "tCO2e"),
    "kgco2e": ("kgCO2e", "tCO2e"),
    "kgco2": ("kgCO2e", "tCO2e"),
    "gco2e": ("gCO2e", "tCO2e"),
    # energy -> MWh
    "mwh": ("MWh", "MWh"),
    "kwh": ("kWh", "MWh"),
    "gwh": ("GWh", "MWh"),
    "gj": ("GJ", "MWh"),
    "tj": ("TJ", "MWh"),
    "mj": ("MJ", "MWh"),
    # water -> kL
    "kl": ("kL", "kL"),
    "kilolitres": ("kL", "kL"),
    "kiloliters": ("kL", "kL"),
    "ml": ("ML", "kL"),
    "megalitres": ("ML", "kL"),
    "m3": ("m**3", "kL"),
    "l": ("liter", "kL"),
    "liters": ("liter", "kL"),
    "litres": ("liter", "kL"),
    # mass/waste -> metric_ton
    "mt": ("metric_ton", "t"),
    "tonnes": ("metric_ton", "t"),
    "tonne": ("metric_ton", "t"),
    "t": ("metric_ton", "t"),
    "kg": ("kilogram", "t"),
}


def normalize_unit(value: float, unit: str) -> tuple[float, str]:
    key = re.sub(r"[^a-zA-Z0-9]", "", unit).lower()
    if key in _UNIT_CANONICAL:
        src_u, dst_u = _UNIT_CANONICAL[key]
        dst_pint = "metric_ton" if dst_u == "t" else dst_u
        q = (value * ureg(src_u)).to(dst_pint)
        return round(float(q.magnitude), 6), dst_u
    return float(value), unit.strip()


_PERIOD_RE = re.compile(r"\b(FY\s*20\d{2}\s*[-–]\s*\d{2,4}|20\d{2}\s*[-–]\s*\d{2,4}|20[12]\d)\b", re.I)
_NUM_UNIT_RE = re.compile(
    r"(?P<num>\d{1,3}(?:,\d{2,3})*(?:\.\d+)?|\d+(?:\.\d+)?)\s*"
    r"(?P<unit>Million\s+Tonnes(?:\s+CO2e)?|MtCO2e|tCO2e|tCO2|kgCO2e|kgCO2|gCO2e|MWh|kWh|GWh|GJ|TJ|MJ|KL|kL|ML|m3|kilolitres?|MT|tonnes?|kg|%|INR\s*Cr|Cr)?",
    re.I,
)

# (metric_name, regex_label, default_unit, base_confidence)
METRIC_PATTERNS: list[tuple[str, re.Pattern[str], str, float]] = [
    ("scope_1_emissions", re.compile(r"\b(?:total\s+)?scope[\s\-]*1(?:\s+ghg)?(?:\s+emissions?)?\b", re.I), "tCO2e", 0.9),
    ("scope_2_emissions", re.compile(r"\b(?:total\s+)?scope[\s\-]*2(?:\s+ghg)?(?:\s+emissions?)?\b", re.I), "tCO2e", 0.9),
    ("scope_3_emissions", re.compile(r"\b(?:total\s+)?scope[\s\-]*3(?:\s+ghg)?(?:\s+emissions?)?\b", re.I), "tCO2e", 0.88),
    ("electricity_consumption", re.compile(r"\b(?:total\s+)?electricity\s+(?:consumption|consumed|purchased)\b", re.I), "MWh", 0.85),
    ("renewable_energy", re.compile(r"\b(?:total\s+)?renewable\s+energy(?:\s+consumption)?\b", re.I), "MWh", 0.85),
    ("total_energy_consumption", re.compile(r"\btotal\s+energy\s+(?:consumption|consumed)\b", re.I), "GJ", 0.85),
    ("water_withdrawal", re.compile(r"\b(?:total\s+)?water\s+withdrawal\b", re.I), "kL", 0.85),
    ("water_consumption", re.compile(r"\b(?:total\s+)?water\s+consumption\b", re.I), "kL", 0.85),
    ("water_discharged", re.compile(r"\b(?:total\s+)?water\s+(?:discharge|discharged)\b", re.I), "kL", 0.82),
    ("hazardous_waste", re.compile(r"\bhazardous\s+waste\b", re.I), "MT", 0.82),
    ("non_hazardous_waste", re.compile(r"\bnon[\-\s]?hazardous\s+waste\b", re.I), "MT", 0.82),
    ("total_waste_generated", re.compile(r"\btotal\s+waste\s+generated\b", re.I), "MT", 0.85),
    ("ltifr", re.compile(r"\b(?:ltifr|lost\s+time\s+injury\s+frequency\s+rate)\b", re.I), "rate", 0.85),
    ("fatalities", re.compile(r"\b(?:work[\-\s]?related\s+)?fatalities\b", re.I), "count", 0.85),
    ("women_employees_pct", re.compile(r"\b(?:women|female)\s+(?:employees|workforce)\b", re.I), "%", 0.8),
]


def _parse_number(s: str) -> float | None:
    try:
        return float(s.replace(",", ""))
    except ValueError:
        return None


def _detect_period(line: str, default_period: str) -> str:
    m = _PERIOD_RE.search(line)
    return re.sub(r"\s+", "", m.group(1)) if m else default_period


def _detect_actual(line: str) -> str:
    low = line.lower()
    if any(tok in low for tok in ("estimated", "approx", "extrapolat", "(est")):
        return "estimated"
    return "actual"


def extract_metrics_from_blocks(
    blocks: list[ParsedBlock],
    doc_id: int,
    run_id: str | None = None,
    default_period: str = "",
    default_facility: str = "consolidated",
) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    seen_keys: set[tuple[str, str, float, str]] = set()

    for block in blocks:
        lines = block.text.splitlines()
        block_period = _detect_period(block.text[:300], default_period)
        for line in lines:
            clean = line.strip()
            if not clean:
                continue
            for metric_name, pat, default_unit, conf in METRIC_PATTERNS:
                m_lbl = pat.search(clean)
                if not m_lbl:
                    continue
                tail = clean[m_lbl.end():]
                # Look for first realistic numeric value after the label on the same line
                for m_num in _NUM_UNIT_RE.finditer(tail):
                    prefix = tail[max(0, m_num.start() - 12):m_num.start()].lower()
                    if re.search(r"(?:scope\s*|1\+|2\+|fy\s*)$", prefix):
                        continue
                    val = _parse_number(m_num.group("num"))
                    if val is None:
                        continue
                    # Skip bare years like 2024 or 2025 when no unit is attached and it looks like a header year
                    raw_unit = (m_num.group("unit") or "").strip()
                    if not raw_unit and 1990 <= val <= 2035 and float(val).is_integer():
                        continue
                    unit = raw_unit or default_unit
                    norm_val, norm_unit = normalize_unit(val, unit)
                    period = _detect_period(clean, block_period)
                    facility = block.meta.get("facility", default_facility)
                    dedup_key = (metric_name, block.page_or_cell, val, period)
                    if dedup_key in seen_keys:
                        continue
                    seen_keys.add(dedup_key)

                    snippet_start = max(0, m_lbl.start() - 20)
                    snippet_end = min(len(clean), m_lbl.end() + m_num.end() + 40)
                    quote = clean[snippet_start:snippet_end].strip()

                    results.append(
                        {
                            "doc_id": doc_id,
                            "run_id": run_id,
                            "name": metric_name,
                            "value": val,
                            "unit": unit,
                            "normalized_value": norm_val,
                            "normalized_unit": norm_unit,
                            "period": period,
                            "facility": facility,
                            "boundary": "operational_control",
                            "actual_or_estimated": _detect_actual(clean),
                            "ref": block.page_or_cell,
                            "quote_snippet": quote,
                            "confidence": conf if raw_unit else round(conf - 0.1, 2),
                        }
                    )
                    break  # one metric per pattern per line
    return results
