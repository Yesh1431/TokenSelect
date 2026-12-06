"""FastAPI application for TokenSelect."""

from contextlib import asynccontextmanager
from pathlib import Path

from dotenv import load_dotenv
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from .. import __version__, licensing
from ..storage import init_db
from .routes_benchmarks import router as benchmarks_router
from .routes_license import router as license_router
from .routes_live import router as live_router
from .routes_models import router as models_router

load_dotenv()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    yield


app = FastAPI(
    title='TokenSelect',
    description='Provider-agnostic LLM evaluation and model selection',
    version=__version__,
    lifespan=lifespan,
)
app.include_router(models_router)
app.include_router(benchmarks_router)
app.include_router(live_router)
app.include_router(license_router)


@app.exception_handler(licensing.LicenseError)
def license_error(_request: Request, exc: licensing.LicenseError):
    """A licensed limit was hit: 402 with a machine-readable code and a message to show people."""
    return JSONResponse(status_code=402, content={'detail': exc.to_dict()})

SITE_DIR = Path(__file__).resolve().parents[2] / 'site'


@app.get('/health')
def health():
    return {'status': 'healthy', 'version': __version__}


# Registered last so API routes win; serves the report site (live mode) at /.
app.mount('/', StaticFiles(directory=SITE_DIR, html=True), name='site')
