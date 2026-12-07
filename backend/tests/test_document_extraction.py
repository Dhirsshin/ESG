import openpyxl
from docx import Document
from fastapi.testclient import TestClient

from app import config, db
from app.agents.document_extraction import DocumentExtractionAgent
from app.core import registry
from app.ingestion.metric_extractor import normalize_unit
from app.ingestion.parsers import parse_docx, parse_excel
from app.main import app
from app.workflows import graph


def test_unit_normalization_with_pint():
    val, u = normalize_unit(2500, "kWh")
    assert u == "MWh" and abs(val - 2.5) < 1e-6

    val, u = normalize_unit(3.6, "GJ")
    assert u == "MWh" and abs(val - 1.0) < 1e-6

    val, u = normalize_unit(5000, "kgCO2e")
    assert u == "tCO2e" and abs(val - 5.0) < 1e-6

    val, u = normalize_unit(2000, "liters")
    assert u == "kL" and abs(val - 2.0) < 1e-6


def test_excel_hidden_sheets_merged_cells_and_formulas(tmp_path):
    xlsx_path = tmp_path / "esg_workbook.xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Emissions"
    ws.append(["Metric", "FY2024-25", "Unit"])
    ws.append(["Scope 1 emissions", 1200, "tCO2e"])
    ws.append(["Scope 2 emissions", 3400, "tCO2e"])
    ws.append(["Total", "=B2+B3", "tCO2e"])
    ws.merge_cells("A5:B5")
    ws["A5"] = "Electricity consumption"
    ws["C5"] = "500000 kWh"

    hidden = wb.create_sheet("Hidden_Water")
    hidden.sheet_state = "hidden"
    hidden.append(["Metric", "Value", "Unit"])
    hidden.append(["Water withdrawal", 45000, "KL"])
    wb.save(xlsx_path)

    blocks = parse_excel(xlsx_path)
    texts = "\n".join(b.text for b in blocks)
    assert "Scope 1 emissions" in texts
    assert "[formula: =B2+B3]" in texts
    assert any(b.meta.get("hidden") is True and "Water withdrawal" in b.text for b in blocks)
    assert any("Electricity consumption" in b.text and "(B5)=Electricity consumption" in b.text for b in blocks)


def test_docx_extraction_and_workflow_execution(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "UPLOAD_DIR", str(tmp_path / "uploads"))
    registry.register(DocumentExtractionAgent)
    registry.sync_to_db()

    docx_path = tmp_path / "brsr_summary.docx"
    doc = Document()
    doc.add_paragraph("BRSR Sustainability Report FY2024-25")
    doc.add_paragraph("Total Scope 1 GHG emissions were 12,450 tCO2e (actual).")
    tbl = doc.add_table(rows=2, cols=3)
    tbl.cell(0, 0).text = "Indicator"
    tbl.cell(0, 1).text = "FY2024-25"
    tbl.cell(0, 2).text = "Unit"
    tbl.cell(1, 0).text = "Total Scope 2 emissions"
    tbl.cell(1, 1).text = "8,320"
    tbl.cell(1, 2).text = "tCO2e"
    doc.save(docx_path)

    blocks = parse_docx(docx_path)
    assert len(blocks) >= 3

    with TestClient(app) as client:
        with open(docx_path, "rb") as f:
            up = client.post(
                "/documents/upload",
                files={"file": ("brsr_summary.docx", f, "application/vnd.openxmlformats-officedocument.wordprocessingml.document")},
                data={"company": "Acme India", "period": "FY2024-25", "source_type": "primary"},
            )
        assert up.status_code == 200
        doc_id = up.json()["id"]
        assert len(client.get("/documents").json()) == 1

        rid = client.post(
            "/workflows",
            json={"objective": "Extract ESG metrics", "pipeline": ["document_extraction"], "params": {"doc_ids": [doc_id]}},
        ).json()["run_id"]
        wf = client.get(f"/workflows/{rid}").json()
        assert wf["status"] == "completed"

        metrics = client.get("/metrics", params={"run_id": rid}).json()
        names = {m["name"]: m for m in metrics}
        assert "scope_1_emissions" in names
        assert names["scope_1_emissions"]["normalized_value"] == 12450.0
        assert names["scope_1_emissions"]["normalized_unit"] == "tCO2e"
        assert names["scope_1_emissions"]["quote_snippet"]
        assert "scope_2_emissions" in names
        assert names["scope_2_emissions"]["value"] == 8320.0
