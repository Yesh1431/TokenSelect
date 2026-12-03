import json

import httpx
import pytest

from src.storage import Database
from src.storage import db as global_db


def openai_body(text='pong', prompt_tokens=7, completion_tokens=3, usage=True):
    body = {'choices': [{'message': {'role': 'assistant', 'content': text}, 'finish_reason': 'stop'}]}
    if usage:
        body['usage'] = {'prompt_tokens': prompt_tokens, 'completion_tokens': completion_tokens,
                         'total_tokens': prompt_tokens + completion_tokens}
    return body


def make_transport(handler):
    """Mock transport; ``handler(request_json, request) -> httpx.Response``."""
    def _handle(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content or b'{}')
        return handler(payload, request)
    return httpx.MockTransport(_handle)


@pytest.fixture
def memory_db():
    database = Database('sqlite://').connect().create_tables()
    yield database
    database.close()


@pytest.fixture
def session(memory_db):
    with memory_db.session_scope() as s:
        yield s


@pytest.fixture
def global_memory_db(monkeypatch):
    """Point the app-wide ``db`` at a fresh in-memory database."""
    monkeypatch.setenv('DATABASE_URL', 'sqlite://')
    global_db.connect('sqlite://').create_tables()
    yield global_db
    global_db.close()
