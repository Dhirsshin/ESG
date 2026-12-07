"""Central config. Read at call time (not import time) so tests can override."""
import os
from pathlib import Path

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:  # dotenv is optional
    pass

ROOT = Path(__file__).resolve().parents[2]
DB_PATH = os.getenv("DATABASE_PATH", str(ROOT / "data" / "esg.db"))
UPLOAD_DIR = os.getenv("UPLOAD_DIR", str(ROOT / "data" / "uploads"))

# Agent retry policy
MAX_RETRIES = int(os.getenv("AGENT_MAX_RETRIES", "3"))
BACKOFF_BASE_S = float(os.getenv("AGENT_BACKOFF_S", "0.5"))

# LLM gateway
LLM_MODEL = os.getenv("LLM_MODEL", "claude-sonnet-5-5")
LLM_MAX_RETRIES = int(os.getenv("LLM_MAX_RETRIES", "3"))
# USD per million tokens. Set these from your model's published pricing page;
# they default to 0 so the dashboard never shows a made-up cost.
PRICE_IN_PER_MTOK = float(os.getenv("LLM_PRICE_IN_PER_MTOK", "0"))
PRICE_OUT_PER_MTOK = float(os.getenv("LLM_PRICE_OUT_PER_MTOK", "0"))

# Demo-only fault injection, e.g. FAIL_AGENT=calculation
FAIL_AGENT = os.getenv("FAIL_AGENT", "")
