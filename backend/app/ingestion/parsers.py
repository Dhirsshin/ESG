"""Universal document parsers for PDF, Excel (hidden sheets, merged cells, formulas), and Word."""
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass
class ParsedBlock:
    text: str
    page_or_cell: str
    meta: dict[str, Any] = field(default_factory=dict)


_TABLE_KEYWORDS = (
    "scope", "emission", "energy", "electricity", "water", "waste",
    "brsr", "ltifr", "fatalit", "women", "female", "ghg", "intensity",
)


def parse_pdf(path: Path) -> list[ParsedBlock]:
    import pdfplumber

    blocks: list[ParsedBlock] = []
    with pdfplumber.open(str(path)) as pdf:
        for idx, page in enumerate(pdf.pages, start=1):
            parts: list[str] = []
            txt = (page.extract_text() or "").strip()
            if txt:
                parts.append(txt)
            low = txt.lower()
            if any(k in low for k in _TABLE_KEYWORDS):
                tables = page.extract_tables() or []
                for t_idx, table in enumerate(tables, start=1):
                    rows_fmt = []
                    for row in table:
                        cells = [str(c).replace("\n", " ").strip() if c is not None else "" for c in row]
                        if any(cells):
                            rows_fmt.append(" | ".join(cells))
                    if rows_fmt:
                        parts.append(f"[Table {t_idx}]\n" + "\n".join(rows_fmt))
            combined = "\n\n".join(parts).strip()
            if combined:
                blocks.append(ParsedBlock(text=combined, page_or_cell=f"p.{idx}", meta={"page": idx}))
    return blocks


def _merged_lookup(ws) -> dict[tuple[int, int], Any]:
    lookup: dict[tuple[int, int], Any] = {}
    for rng in ws.merged_cells.ranges:
        top_val = ws.cell(rng.min_row, rng.min_col).value
        for r in range(rng.min_row, rng.max_row + 1):
            for c in range(rng.min_col, rng.max_col + 1):
                lookup[(r, c)] = top_val
    return lookup


def parse_excel(path: Path) -> list[ParsedBlock]:
    import openpyxl

    wb_f = openpyxl.load_workbook(str(path), data_only=False)
    wb_v = openpyxl.load_workbook(str(path), data_only=True)
    blocks: list[ParsedBlock] = []

    try:
        for sheet_name in wb_f.sheetnames:
            ws_f = wb_f[sheet_name]
            ws_v = wb_v[sheet_name]
            hidden = ws_f.sheet_state != "visible"
            merged_f = _merged_lookup(ws_f)
            merged_v = _merged_lookup(ws_v)

            max_row = ws_f.max_row or 0
            max_col = ws_f.max_column or 0
            if max_row == 0 or max_col == 0:
                continue

            headers: list[str] = []
            for c in range(1, max_col + 1):
                hv = merged_v.get((1, c), ws_v.cell(1, c).value)
                headers.append(str(hv).strip() if hv is not None else f"Col{c}")

            for r in range(1, max_row + 1):
                row_parts: list[str] = []
                formulas: dict[str, str] = {}
                for c in range(1, max_col + 1):
                    col_letter = openpyxl.utils.get_column_letter(c)
                    coord = f"{col_letter}{r}"
                    raw_f = merged_f.get((r, c), ws_f.cell(r, c).value)
                    raw_v = merged_v.get((r, c), ws_v.cell(r, c).value)
                    if raw_f is None and raw_v is None:
                        continue
                    if isinstance(raw_f, str) and raw_f.startswith("="):
                        formulas[coord] = raw_f
                        val_str = str(raw_v) if raw_v is not None else "None"
                        row_parts.append(f"{headers[c - 1]} ({coord})={val_str} [formula: {raw_f}]")
                    else:
                        val = raw_v if raw_v is not None else raw_f
                        row_parts.append(f"{headers[c - 1]} ({coord})={val}")
                if row_parts:
                    blocks.append(
                        ParsedBlock(
                            text=" | ".join(row_parts),
                            page_or_cell=f"{sheet_name}!R{r}",
                            meta={"sheet": sheet_name, "row": r, "hidden": hidden, "formulas": formulas},
                        )
                    )
    finally:
        wb_f.close()
        wb_v.close()
    return blocks


def parse_docx(path: Path) -> list[ParsedBlock]:
    from docx import Document

    doc = Document(str(path))
    blocks: list[ParsedBlock] = []
    for idx, p in enumerate(doc.paragraphs, start=1):
        txt = p.text.strip()
        if txt:
            blocks.append(ParsedBlock(text=txt, page_or_cell=f"para.{idx}", meta={"paragraph": idx}))
    for t_idx, table in enumerate(doc.tables, start=1):
        for r_idx, row in enumerate(table.rows, start=1):
            cells = [c.text.replace("\n", " ").strip() for c in row.cells]
            if any(cells):
                blocks.append(
                    ParsedBlock(
                        text=" | ".join(cells),
                        page_or_cell=f"table.{t_idx}!R{r_idx}",
                        meta={"table": t_idx, "row": r_idx},
                    )
                )
    return blocks


def parse_document(path: Path, doc_type: str | None = None) -> list[ParsedBlock]:
    ext = (doc_type or path.suffix.lstrip(".")).lower()
    if ext == "pdf":
        return parse_pdf(path)
    if ext in ("xlsx", "xlsm", "xls"):
        return parse_excel(path)
    if ext in ("docx", "doc"):
        return parse_docx(path)
    if ext in ("txt", "md", "csv"):
        text = path.read_text(encoding="utf-8", errors="replace").strip()
        return [ParsedBlock(text=text, page_or_cell="line.1", meta={"ext": ext})] if text else []
    raise ValueError(f"Unsupported document type: {ext}")
