"""Versioned emission factor registry backed by SQLite."""
import json
from pathlib import Path
from ... import db

FACTORS_FILE = Path(__file__).with_name("factors_v2024.json")


def seed_emission_factors() -> list[dict]:
    factors = json.loads(FACTORS_FILE.read_text(encoding="utf-8"))
    for ef in factors:
        existing = db.query_one(
            "SELECT id FROM emission_factors WHERE name=? AND region=? AND version=?",
            (ef["name"], ef["region"], ef["version"]),
        )
        if not existing:
            db.execute(
                "INSERT INTO emission_factors(name,value,unit,region,source,year,version) VALUES(?,?,?,?,?,?,?)",
                (ef["name"], ef["value"], ef["unit"], ef["region"], ef["source"], ef["year"], ef["version"]),
            )
    return db.query("SELECT * FROM emission_factors ORDER BY id")


def get_factor(name: str, region: str = "Global") -> dict:
    seed_emission_factors()
    row = db.query_one(
        "SELECT * FROM emission_factors WHERE name=? AND LOWER(region)=LOWER(?) ORDER BY year DESC, id DESC LIMIT 1",
        (name, region),
    )
    if not row:
        row = db.query_one(
            "SELECT * FROM emission_factors WHERE name=? ORDER BY year DESC, id DESC LIMIT 1",
            (name,),
        )
    if not row:
        raise KeyError(f"Emission factor '{name}' not found")
    return row
