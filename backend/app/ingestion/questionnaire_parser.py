"""Column-agnostic questionnaire parser for JSON, CSV, and Excel workbooks."""
import csv
import json
from pathlib import Path
from typing import Any
import openpyxl

_REF_ALIASES = ("q_ref", "ref", "id", "code", "question_id", "q_no", "no", "s_no", "sr_no")
_TEXT_ALIASES = ("text", "question", "indicator", "disclosure", "prompt", "requirement", "metric", "description")
_SECTION_ALIASES = ("section", "principle", "category", "pillar", "topic", "theme", "domain")
_TYPE_ALIASES = ("expected_type", "type", "data_type", "answer_type")
_UNIT_ALIASES = ("unit", "uom", "units", "measurement_unit")


def _match_col(headers: list[str], aliases: tuple[str, ...]) -> int | None:
    norm = [h.strip().lower().replace(" ", "_").replace("-", "_") for h in headers]
    for alias in aliases:
        for i, h in enumerate(norm):
            if h == alias or alias in h:
                return i
    return None


def parse_questionnaire_file(path: Path, framework: str = "BRSR") -> dict[str, Any]:
    ext = path.suffix.lower()
    if ext == ".json":
        data = json.loads(path.read_text(encoding="utf-8"))
        return {
            "name": data.get("name", path.stem),
            "framework": data.get("framework", framework),
            "source_file": str(path),
            "questions": data["questions"],
        }

    rows: list[list[str]] = []
    if ext == ".csv":
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            rows = [[c.strip() for c in r] for r in csv.reader(f) if any(c.strip() for c in r)]
    elif ext in (".xlsx", ".xlsm", ".xls"):
        wb = openpyxl.load_workbook(str(path), data_only=True)
        try:
            ws = wb.active
            for r in ws.iter_rows(values_only=True):
                vals = [str(v).strip() if v is not None else "" for v in r]
                if any(vals):
                    rows.append(vals)
        finally:
            wb.close()
    else:
        raise ValueError(f"Unsupported questionnaire format: {ext}")

    if len(rows) < 2:
        raise ValueError("Questionnaire file must have a header row and at least one question row")

    headers = rows[0]
    i_ref = _match_col(headers, _REF_ALIASES)
    i_txt = _match_col(headers, _TEXT_ALIASES)
    if i_txt is None:
        # Fallback: pick the column with longest average cell text
        i_txt = max(range(len(headers)), key=lambda c: sum(len(r[c]) for r in rows[1:] if c < len(r)))
    i_sec = _match_col(headers, _SECTION_ALIASES)
    i_typ = _match_col(headers, _TYPE_ALIASES)
    i_uni = _match_col(headers, _UNIT_ALIASES)

    questions: list[dict[str, str]] = []
    for idx, r in enumerate(rows[1:], start=1):
        q_text = r[i_txt] if i_txt < len(r) else ""
        if not q_text:
            continue
        questions.append(
            {
                "q_ref": (r[i_ref] if i_ref is not None and i_ref < len(r) and r[i_ref] else f"Q-{idx}"),
                "text": q_text,
                "section": (r[i_sec] if i_sec is not None and i_sec < len(r) else "General"),
                "expected_type": (r[i_typ] if i_typ is not None and i_typ < len(r) and r[i_typ] else "text"),
                "unit": (r[i_uni] if i_uni is not None and i_uni < len(r) else ""),
            }
        )

    return {
        "name": path.stem,
        "framework": framework,
        "source_file": str(path),
        "questions": questions,
    }
