"""FastAPI application for TokenSelect."""

from contextlib import asynccontextmanager
from pathlib import Path

from dotenv import load_dotenv
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from .. import __version__
from ..storage import init_db, repository
from .routes_benchmarks import router as benchmarks_router
from .routes_live import router as live_router
from .routes_models import router as models_router

load_dotenv()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    database = init_db()
    with database.session_scope() as session:
        repository.mark_interrupted_runs(session)  # background runs died with the previous process
    yield


app = FastAPI(
    title='TokenSelect',
    description='Provider-agnostic LLM evaluation and model selection',
    version=__version__,
    license_info={'name': 'MIT', 'url': 'https://github.com/Yesh1431/TokenSelect/blob/master/LICENSE'},
    lifespan=lifespan,
)
app.include_router(models_router)
app.include_router(benchmarks_router)
app.include_router(live_router)

SITE_DIR = Path(__file__).resolve().parents[2] / 'site'


@app.get('/health')
def health():
    return {'status': 'healthy', 'version': __version__}


# Registered last so API routes win; serves the report site (live mode) at /.
app.mount('/', StaticFiles(directory=SITE_DIR, html=True), name='site')
