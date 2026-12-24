"""Install the office extra to exercise the local report workflow."""
from pathlib import Path

import pytest

pytest.importorskip("docx")
pytest.importorskip("mcp")
pytest.importorskip("reportlab")
from docx import Document
from openpyxl import Workbook
from pptx import Presentation
from pypdf import PdfReader

from edith_x.interfaces.mcp.office import review, source, workbook_totals


def inputs(root):
    book = Workbook()
    for row in (("Mode", "Tokens"), ("Normal", 150), ("EDITH", 70), ("EDITH", 20)):
        book.active.append(row)
    book.save(root / "data.xlsx")
    doc = Document()
    doc.add_paragraph("Release decision: pilot approved.")
    doc.save(root / "memo.docx")
    (root / "links.md").write_text("Pricing: https://example.org/pricing", encoding="utf8")


def test_office_generated_artifacts_contain_facts_and_links(tmp_path: Path):
    inputs(tmp_path)
    args = (tmp_path, "data.xlsx", ["memo.docx", "links.md"], "decision pricing")
    result = review(*args, baseline="normal", candidate="edith")
    pdf = PdfReader(tmp_path / "review.pdf")
    deck = Presentation(tmp_path / "review.pptx")
    texts = [page.extract_text() for page in pdf.pages]
    slides = [shape.text for slide in deck.slides for shape in slide.shapes if shape.has_text_frame]
    for rendered in (" ".join(texts), " ".join(slides), (tmp_path/"review.html").read_text("utf8")):
        for fact in ("40.0%", "pilot approved", "https://example.org/pricing", "EDITH: 90"):
            assert fact in rendered
    assert result["pages"] == len(pdf.pages) and result["slides"] == len(deck.slides)
    with pytest.raises(FileExistsError):
        review(*args)


def test_missing_evidence_and_formula_fail_without_partial_reports(tmp_path: Path):
    inputs(tmp_path)
    with pytest.raises(ValueError, match="No matching"):
        review(tmp_path, "data.xlsx", ["links.md"], "doesnotexist")
    book = Workbook()
    book.active.append(["Mode", "Tokens"])
    book.active.append(["EDITH", "=1+1"])
    book.save(tmp_path / "formulas.xlsx")
    with pytest.raises(ValueError, match="row 2"):
        workbook_totals(tmp_path, "formulas.xlsx", "Mode", "Tokens")
    assert not list(tmp_path.glob("review.*"))


def test_office_workspace_boundary(tmp_path: Path):
    with pytest.raises(ValueError):
        source(tmp_path, "../outside.docx", {".docx"})


def test_local_web_form_generates_and_serves_report(tmp_path: Path):
    import re
    from starlette.testclient import TestClient
    from edith_x.interfaces.mcp.office_ui import create_app

    inputs(tmp_path)
    client = TestClient(create_app(tmp_path, review), base_url="http://localhost")
    form = client.get("/")
    assert form.status_code == 200
    token = re.search(r'name="token" value="([^"]+)"', form.text).group(1)
    payload = {"workbook": "data.xlsx", "documents": ["memo.docx", "links.md"],
               "query": "decision pricing", "group": "Mode", "value": "Tokens",
               "baseline": "Normal", "candidate": "EDITH", "stem": "pilot", "title": "Pilot"}
    assert client.post("/review", data=payload).status_code == 403
    generated = client.post("/review", data={**payload, "token": token})
    assert generated.status_code == 200 and "40.0%" in generated.text
    assert client.get("/reports/pilot.pdf").content.startswith(b"%PDF")
    assert client.get("/reports/data.xlsx").status_code == 404
    assert client.get("/", headers={"Host": "untrusted.example"}).status_code == 400

