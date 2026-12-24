"""Loopback operator interface for EDITH Office."""
import hmac
from html import escape
from pathlib import Path
import re
import secrets

from starlette.applications import Starlette
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.requests import Request
from starlette.responses import FileResponse, HTMLResponse, PlainTextResponse
from starlette.routing import Route
from starlette.concurrency import run_in_threadpool

STYLE = """
:root{color-scheme:light;color:#162d34;background:#ecf0ec;font-family:system-ui,sans-serif}
body{margin:0}header{background:#14342f;color:#fff;padding:1rem max(5%,calc((100% - 60rem)/2));font-weight:650}
main{max-width:60rem;margin:3rem auto;padding:0 1rem}h1{font:normal clamp(2.4rem,6vw,4rem) Georgia;margin:.3em 0}
form,section{background:#fff;border:1px solid #c8d6d2;border-radius:.7rem;padding:1.5rem;margin:1rem 0}
fieldset{margin:1rem 0;border:0;padding:0}legend,label{font-weight:600;margin-bottom:.35rem;display:block}
input:not([type=checkbox]),select{padding:.65rem;box-sizing:border-box;width:100%;border:1px solid #839892;border-radius:.3rem;font:inherit}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(12rem,1fr));gap:1rem}
button,a{color:#075c47}button{background:#075c47;color:white;border:none;border-radius:.35rem;padding:.8rem 1.2rem;font:inherit;cursor:pointer}
a{margin-right:1rem}.error{color:#9e2a1f}small{overflow-wrap:anywhere}
"""


def create_app(root, review):
    token = secrets.token_urlsafe(32)

    def field(name, label, default=""):
        return f'<label>{label}<input name="{name}" maxlength="100" value="{escape(default)}"></label>'

    def page(result=None, error="", status=200):
        names = sorted(p.name for p in root.iterdir() if p.is_file() and not p.is_symlink() and not p.name.startswith("."))
        def options(names):
            return "".join(f"<option>{escape(n)}</option>" for n in names)
        books = options(n for n in names if n.lower().endswith(".xlsx"))
        docs = "".join(f'<label><input type="checkbox" name="documents" value="{escape(n)}"> {escape(n)}</label>'
                       for n in names if Path(n).suffix.lower() in {".md", ".docx", ".pdf", ".txt"})
        output = ""
        if result:
            links = "".join(f'<a href="/reports/{escape(name)}">{escape(name)}</a>' for name in result["files"])
            facts = "".join(f"<li>{escape(line)}</li>" for line in result["summary"])
            n = result["validation"]["pdf_facts_checked"]
            output = f'<section><h2>Report ready</h2><ul>{facts}</ul><p>{n} findings checked in each file · {result["pages"]} PDF pages · {result["slides"]} slides</p>{links}</section>'
        return HTMLResponse(f"""<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>EDITH Office</title><style>{STYLE}</style><header>EDITH / Office</header><main><h1>Workbook brief</h1>
<p>Turn a worksheet and supporting documents into a PDF and slide deck.</p><small>Workspace · {escape(str(root))}</small>
{output}<p role="alert" class="error">{escape(error)}</p><form method="post" action="/review">
<input type="hidden" name="token" value="{token}"><label>Workbook<select name="workbook" required>{books}</select></label>
<fieldset><legend>Supporting documents</legend>{docs or 'Add a DOCX, PDF, Markdown or text file to the workspace.'}</fieldset>
<label>Search for evidence<input required name="query" maxlength="300" placeholder="Release decision and pricing link"></label>
<div class="grid">{field("group","Group column","Mode")}{field("value","Numeric column","Tokens")}
{field("baseline","Baseline group (optional)")}{field("candidate","Comparison group (optional)")}</div>
{field("title","Report title","Release review")}{field("stem","Output filename","review")}
<button>Create and verify report</button></form></main></html>""", status_code=status,
            headers={"Cache-Control":"no-store","Content-Security-Policy":"default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'"})

    async def home(request):
        return page()

    async def generate(request: Request):
        async with request.form(max_fields=24, max_files=0) as form:
            if not hmac.compare_digest(str(form.get("token", "")), token):
                return PlainTextResponse("Invalid form token.", status_code=403)
            kwargs = {k: str(form.get(k, "")) for k in ("workbook", "query", "group", "value", "baseline", "candidate", "stem", "title")}
            try:
                result = await run_in_threadpool(review, root, documents=form.getlist("documents"), **kwargs)
            except (ValueError, KeyError, OSError) as err:
                return page(error=str(err), status=422)
            return page(result=result)

    async def report(request):
        name = request.path_params["name"]
        path = root/name
        if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,50}\.(pdf|pptx|html)", name) or not path.is_file() or path.is_symlink():
            return PlainTextResponse("File unavailable.", status_code=404)
        return FileResponse(path, filename=name, headers={"X-Content-Type-Options":"nosniff"})

    app = Starlette(routes=[Route("/",home),Route("/review",generate,methods=["POST"]),Route("/reports/{name}",report)])
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost","127.0.0.1"])
    return app

