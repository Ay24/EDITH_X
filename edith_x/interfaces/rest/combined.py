"""Serve Apprentice and the EDITH-X gateway in one ASGI process."""
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.responses import RedirectResponse

from apprentice.server import app as apprentice
from edith_x.interfaces.rest.app import app as gateway


@asynccontextmanager
async def lifespan(app: FastAPI):
    async with gateway.router.lifespan_context(gateway), apprentice.router.lifespan_context(apprentice):
        yield


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


@app.get("/apprentice")
async def apprentice_redirect():
    return RedirectResponse("apprentice/")


app.mount("/apprentice", apprentice)
app.mount("/", gateway)
