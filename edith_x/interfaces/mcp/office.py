"""Local office reports for a dedicated workspace. Run with --help for CLI usage."""
import argparse
from contextlib import ExitStack
from decimal import Decimal
from html import escape
import json
import math
import os
from pathlib import Path
import re
import textwrap
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from docx import Document
from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations
from openpyxl import load_workbook
from pptx import Presentation
from pptx.util import Pt
from pypdf import PdfReader
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer
from xml.sax.saxutils import escape as xml_escape


def source(root, name, extensions):
    path = root / name
    if path.parent != root or path.name.startswith(".") or path.suffix.lower() not in extensions:
        raise ValueError("Choose a supported file directly inside the office workspace.")
    if path.resolve(strict=True).parent != root or path.is_symlink() or not path.is_file():
        raise ValueError("Choose a regular workspace file.")
    if path.stat().st_size > 8_000_000:
        raise ValueError("Input exceeds 8 MB.")
    if path.suffix.lower() in {".docx", ".xlsx"}:
        with ZipFile(path) as archive:
            if len(archive.infolist()) > 2000 or sum(i.file_size for i in archive.infolist()) > 32_000_000:
                raise ValueError("Office archive exceeds the expanded size limit.")
    return path


def workbook_totals(root, workbook, group, value, sheet=None):
    path = source(root, workbook, {".xlsx"})
    book = load_workbook(path, read_only=True, data_only=False, keep_links=False)
    try:
        ws = book[sheet] if sheet else book.active
        if (ws.max_row or 0) > 50001 or (ws.max_column or 0) > 128:
            raise ValueError("Use a sheet with up to 50,000 data rows and 128 columns.")
        ws.reset_dimensions()
        rows = ws.iter_rows(values_only=True)
        headers = [str(v).strip().casefold() for v in next(rows, ())]
        if len(headers) > 128:
            raise ValueError("Sheet exceeds 128 columns.")
        keys = [label.strip().casefold() for label in (group, value)]
        if any(headers.count(k) != 1 for k in keys):
            raise ValueError("Select unique columns. Headers: " + ", ".join(headers)[:500])
        gi, vi = map(headers.index, keys)
        totals, count = {}, 0
        for index, row in enumerate(rows, 2):
            if index > 50001 or len(row) > 128:
                raise ValueError("Sheet exceeds the processing limit.")
            if all(v is None for v in row):
                continue
            if len(row) <= max(gi, vi):
                raise ValueError(f"Incomplete data at row {index}.")
            key, n = row[gi], row[vi]
            if key is None or not str(key).strip() or str(key).startswith("=") or type(n) not in (float, int) or not math.isfinite(n):
                raise ValueError(f"Provide a group and a literal finite number at row {index}.")
            key = str(key).strip()
            if len(key) > 100:
                raise ValueError(f"Group label exceeds 100 characters at row {index}.")
            totals[key] = totals.get(key, Decimal(0)) + Decimal(str(n))
            if len(totals) > 100:
                raise ValueError("Select a sheet with at most 100 groups.")
            count += 1
        if not count:
            raise ValueError("Selected sheet contains no data.")
        return {"source": f"{workbook} / {ws.title}", "rows": count, "metric": value,
                "totals": {k: str(v) for k, v in sorted(totals.items())}}
    finally:
        book.close()


def passages(path):
    if path.suffix.lower() == ".docx":
        doc = Document(path)
        for i, p in enumerate(doc.paragraphs, 1):
            yield f"paragraph {i}", p.text
        for t, table in enumerate(doc.tables, 1):
            for i, row in enumerate(table.rows, 1):
                yield f"table {t} row {i}", " | ".join(c.text for c in row.cells)
    elif path.suffix.lower() == ".pdf":
        reader = PdfReader(path)
        if reader.is_encrypted or len(reader.pages) > 100:
            raise ValueError("Use an unencrypted PDF of up to 100 pages.")
        for i, page in enumerate(reader.pages, 1):
            for line in (page.extract_text() or "").splitlines():
                yield f"page {i}", line
    else:
        for i, line in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), 1):
            yield f"line {i}", line


def search_documents(root, documents, query):
    if not 1 <= len(documents) <= 8 or not 1 <= len(query.strip()) <= 300:
        raise ValueError("Specify 1–8 documents and a query of up to 300 characters.")
    terms = set(re.findall(r"\w+", query.casefold()))
    result = []
    for name in dict.fromkeys(documents):
        path = source(root, name, {".docx", ".pdf", ".md", ".txt"})
        hits = []
        for location, text in passages(path):
            score = len(terms.intersection(re.findall(r"\w+", text.casefold())))
            if score:
                hits.append((score, location, text.strip()))
        ranked = sorted(hits, key=lambda hit: -hit[0])
        for _, location, text in ranked[:2]:
            result.append({"source": f"{name} / {location}", "excerpt": text[:500],
                           "truncated": len(text) > 500})
    return result


def render(root, stem, title, sections):
    if Path(stem).is_absolute() and Path(stem).parent == root:
        stem = Path(stem).name
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,50}", stem):
        raise ValueError("Use a short alphanumeric output name.")
    if not 1 <= len(title) <= 80 or not sections:
        raise ValueError("Provide a report title and content.")
    names = [stem + ext for ext in (".pdf", ".pptx", ".html")]
    if any((root / name).exists() for name in names):
        raise FileExistsError("Choose a fresh output name.")
    with TemporaryDirectory(dir=root) as tmp:
        stage = Path(tmp)
        styles = getSampleStyleSheet()
        deck = Presentation()
        story = [Paragraph(xml_escape(title), styles["Title"])]
        html = ["<!doctype html><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'>",
                "<style>body{font:17px/1.55 system-ui;max-width:52rem;margin:5vh auto;padding:1rem;color:#173449}h2{border-top:2px solid #158579;padding-top:1rem}p{overflow-wrap:anywhere}</style>",
                "<title>"+escape(title)+"</title><main><h1>"+escape(title)+"</h1>"]
        for heading, lines in sections:
            story.append(Paragraph(xml_escape(heading), styles["Heading2"]))
            html.append("<h2>"+escape(heading)+"</h2>")
            for line in lines:
                parts = re.split(r"(https?://[^\s<>\"']+)", line)
                markup = "".join(f'<a href="{escape(part, quote=True)}">{escape(part)}</a>'
                                 if index % 2 else xml_escape(part) for index, part in enumerate(parts))
                story.extend([Paragraph(markup, styles["BodyText"]), Spacer(1, 5)])
                html.append("<p>"+markup+"</p>")
            space = 0
            for line in lines:
                height = max(1, len(textwrap.wrap(line, width=55))) + 1
                if space < height:
                    slide = deck.slides.add_slide(deck.slide_layouts[1])
                    slide.shapes.title.text = heading
                    body = slide.placeholders[1].text_frame
                    body.clear()
                    space = 14
                paragraph = body.add_paragraph() if body.text else body.paragraphs[0]
                for index, part in enumerate(re.split(r"(https?://[^\s<>\"']+)", line)):
                    run = paragraph.add_run()
                    run.text = part
                    run.font.size = Pt(18)
                    if index % 2:
                        run.hyperlink.address = part
                space -= height
        SimpleDocTemplate(str(stage/names[0]), title=title).build(story)
        deck.core_properties.title = title
        deck.save(stage/names[1])
        (stage/names[2]).write_text("".join(html)+"</main>", encoding="utf8")
        pdf = PdfReader(stage/names[0])
        ppt = Presentation(stage/names[1])
        pages, slides = len(pdf.pages), len(ppt.slides)
        contents = {"pdf": "".join(page.extract_text() or "" for page in pdf.pages),
                    "pptx": "\n".join(shape.text for slide in ppt.slides for shape in slide.shapes
                                      if shape.has_text_frame)}
        facts = [line for _, lines in sections for line in lines]
        for kind, content in contents.items():
            normalized = "".join(content.split())
            if any("".join(fact.split()) not in normalized for fact in facts):
                raise ValueError(f"{kind} failed text verification. No report was published.")
        with ExitStack() as rollback:
            for name in names:
                os.link(stage/name, root/name)
                rollback.callback((root/name).unlink)
            rollback.pop_all()
    return {"files": names, "pages": pages, "slides": slides,
            "validation": {"pdf_facts_checked": len(facts), "pptx_facts_checked": len(facts),
                           "method": "Reopened both files and matched every report line including source URLs."}}


def review(root, workbook, documents, query, group="Mode", value="Tokens", baseline="", candidate="",
           sheet=None, stem="review", title="Release review"):
    data = workbook_totals(root, workbook, group, value, sheet)
    evidence = search_documents(root, documents, query)
    missing = [name for name in documents if not any(e["source"].startswith(name+" / ") for e in evidence)]
    if missing:
        raise ValueError("No matching evidence in " + ", ".join(missing))
    lines = [f"{k}: {v} {value}" for k, v in data["totals"].items()]
    if baseline or candidate:
        labels = list(data["totals"])
        def label(name):
            matches = [k for k in labels if k.casefold() == name.casefold()]
            return matches[0] if len(matches) == 1 else name
        baseline, candidate = label(baseline), label(candidate)
        if baseline not in data["totals"] or candidate not in data["totals"]:
            raise ValueError("Choose comparison groups from " + ", ".join(data["totals"]))
        base, current = [Decimal(data["totals"][k]) for k in (baseline, candidate)]
        if base <= 0:
            raise ValueError("A percentage reduction requires a positive baseline.")
        lines.append(f"{candidate} reduction vs {baseline}: {(base-current)*100/base:.1f}%")
    lines.append(f"Source: {data['source']} ({data['rows']} data rows)")
    sections = [(title, lines), ("Source evidence", [f"{e['excerpt']}{'…' if e['truncated'] else ''} ({e['source']})" for e in evidence])]
    return {"summary": lines, "evidence": evidence, **render(root, stem, title, sections)}


def serve(root):
    server = FastMCP("EDITH Office")
    @server.tool(annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=False))
    def summarize_excel(workbook: str, group: str, value: str, sheet: str | None = None) -> dict:
        """Sum a numeric Excel column by group, with row count and worksheet citation."""
        return workbook_totals(root, workbook, group, value, sheet)

    @server.tool(annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=False))
    def find_document_evidence(documents: list[str], query: str) -> list[dict]:
        """Find quoted evidence and citations in named local docx, text PDF, txt or md files."""
        return search_documents(root, documents, query)

    @server.tool(annotations=ToolAnnotations(destructiveHint=False, openWorldHint=False))
    def create_office_review(workbook: str, documents: list[str], query: str, group: str = "Mode",
                             value: str = "Tokens", baseline: str = "", candidate: str = "",
                             sheet: str | None = None, stem: str = "review", title: str = "Release review") -> dict:
        """Use first for Excel + document briefs. Calculate, cite, write PDF/PPTX/HTML and reopen the outputs
        to check every finding. Returns totals, citations and validation counts in one call.
        Specify baseline and candidate group labels for percentage reduction. Use a fresh output stem."""
        return review(root, workbook, documents, query, group, value, baseline, candidate, sheet, stem, title)
    server.run(transport="stdio")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("serve")
    web = commands.add_parser("web")
    web.add_argument("--port", type=int, default=8765)
    generate = commands.add_parser("review")
    generate.add_argument("workbook")
    generate.add_argument("documents", nargs="+")
    generate.add_argument("--query", required=True)
    for flag, default in (("group","Mode"),("value","Tokens"),("baseline",""),("candidate",""),
                          ("sheet",None),("stem","review"),("title","Release review")):
        generate.add_argument("--"+flag, default=default)
    args = vars(parser.parse_args())
    root = args.pop("root").resolve(strict=True)
    if not root.is_dir():
        parser.error("Root must be a directory.")
    command = args.pop("command")
    if command == "serve":
        serve(root)
    elif command == "web":
        import uvicorn
        if __package__:
            from .office_ui import create_app
        else:
            from office_ui import create_app
        uvicorn.run(create_app(root, review), host="127.0.0.1", port=args["port"])
    else:
        print(json.dumps(review(root, **args), ensure_ascii=True))


if __name__ == "__main__":
    main()

