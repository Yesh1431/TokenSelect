"""Existing databases gain columns added since they were created."""

import sqlite3

import pytest

from src.storage import Database, repository


def test_create_tables_adds_missing_columns_and_keeps_rows(tmp_path):
    path = tmp_path / 'old.db'
    con = sqlite3.connect(path)  # a benchmark_runs table from before total_requests existed
    con.execute('CREATE TABLE benchmark_runs (run_id VARCHAR PRIMARY KEY, benchmark_name VARCHAR NOT NULL, '
                'task_type VARCHAR, created_at DATETIME, created_by VARCHAR, status VARCHAR)')
    con.execute("INSERT INTO benchmark_runs VALUES ('r1', 'old run', 'general', NULL, 'me', 'completed')")
    con.commit()
    con.close()

    database = Database(f'sqlite:///{path}').connect().create_tables()
    with database.session_scope() as session:
        run = repository.get_run(session, 'r1')
        assert run.benchmark_name == 'old run' and run.total_requests is None
        repository.create_run(session, 'new run', 'general', total_requests=3)  # new column is writable
    database.close()


def test_missing_required_column_is_reported(tmp_path, monkeypatch):
    path = tmp_path / 'old.db'
    con = sqlite3.connect(path)
    con.execute('CREATE TABLE prompts (prompt_id VARCHAR PRIMARY KEY)')  # lacks NOT NULL prompt_text etc.
    con.commit()
    con.close()
    with pytest.raises(RuntimeError, match='prompts.prompt_name'):
        Database(f'sqlite:///{path}').connect().create_tables()
