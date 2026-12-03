"""FastAPI application for TokenSelect."""

from contextlib import asynccontextmanager

from dotenv import load_dotenv
from fastapi import FastAPI

from .. import __version__
from ..storage import init_db
from .routes_benchmarks import router as benchmarks_router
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


@app.get('/')
def root():
    return {'message': 'TokenSelect API', 'version': __version__}


@app.get('/health')
def health():
    return {'status': 'healthy'}
