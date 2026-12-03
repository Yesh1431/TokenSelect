# CONTEXT.md

Project memory for TokenSelect: what existed, what changed, why, and what is next. Read this before changing
code. Keep it current: add to the decision log when you make a non-obvious choice.

## What TokenSelect is

A tool to benchmark any LLM endpoint on your own prompts and pick a model by quality, tokens, cost and latency.
Product direction lives in `docs/interactive_model_token_analytics_ui_spec.md` (provider-agnostic endpoint
registry, test cases, agent token analytics) and `docs/mvp_guide.md` (original MVP guide).

## State before the December 2026 restructure

Repository as of commit `3377ff5` (merge of PR #7):

- ~1.3k lines of Python under `src/`: FastAPI API (`src/api/app.py`, one file), Streamlit dashboard
  (`src/dashboard/streamlit_app.py`), SQLAlchemy models, OpenAI and Anthropic SDK connectors, a benchmark runner,
  metric helpers, `configs/*.yaml`, 13 tests (metrics and connector factory only), Dockerfile, docker-compose with
  Postgres.
- History: 7 pull requests, all from automated agent branches (`codex/*`, `sim/*`), all merged. Five of them
  (#1–#4 on 2026-04-17, and #7) reworked the same install/dependency instructions. No issues, no CI.
- PR #6/#7 added endpoint fields (`endpoint_url`, `auth_type`, `request_format`, response paths) to the API,
  database and dashboard form as the start of the provider-agnostic pivot.

### Problems found in the review

Bugs (the main loop did not work):
1. Registered endpoints were never called: the runner only looked up `provider` in the SDK connector factory, so
   any custom provider raised `Unknown provider`.
2. That error (and missing API keys) was swallowed by `asyncio.gather(return_exceptions=True)`: no result row,
   and the run was still marked `completed`.
3. Quality was never scored: `expected_output` was dropped before reaching the runner, so `quality_score` was
   always empty and "best quality"/"best balanced" recommendations were meaningless.
4. Postgres was unreachable: SQLite was hard-coded in `db.py` and in the dashboard, so in docker-compose the API
   and dashboard each used a separate private SQLite file.
5. Results referenced models that were never inserted (foreign-key violation on real databases).
6. SQL injection in the dashboard (`f"... WHERE run_id = '{run_id}'"`).
7. The dashboard's model form used a raw `INSERT`, bypassing ORM defaults.
8. Duplicate model registration returned a 500; per-request `task_type` was always `general`; the
   `recommendations` table was never written.

Dead code and duplication: `configs/*.yaml` never loaded; unused dependencies (`tiktoken`,
`google-generativeai`, `pydantic-settings`, `requests`, `pyyaml`, `pillow`; `python-dotenv` installed but `.env`
never loaded); per-model aggregation re-implemented in four places; cost calculation in two; deprecated
`datetime.utcnow`, `@app.on_event`, `time.time()` for latency.

## What changed (December 2026)

Goal: make one end-to-end path work (register any endpoint → run → results → recommendation → report), then
restructure only what that touched.

| Area | Change |
|---|---|
| Storage | `src/storage/db.py`: backend from `DATABASE_URL` (default `sqlite:///./tokenselect.db`), SQLite foreign keys on, `session_scope()`. New `src/storage/repository.py`: every query lives here. `Model` gained `auth_env_var`, `request_template`, `usage_total_path`; response-path columns no longer default to OpenAI paths (empty = use the format's defaults). `ModelRequest` gained `tokens_estimated`. Timezone-aware timestamps. |
| Connectors | New `GenericHTTPConnector` (`src/connectors/http_connector.py`): `openai_compatible`, `anthropic_compatible`, `custom_json` (template with `{{prompt}}`, `{{model}}`, `{{temperature}}`, `{{max_tokens}}`); auth `bearer` / `api_key` / `x_api_key` / `none` with the key read from the env var named in `auth_env_var`; timeout; retries with backoff on 408/409/425/429/5xx. `response_mapper.py` (paths like `a.0.b` or `a[0].b`), `token_estimator.py` (tiktoken if installed, else ~4 chars/token). `ConnectorFactory.for_model()` uses the HTTP connector when `endpoint_url` is set. SDK connectors import their SDK lazily and return error responses instead of raising. |
| Runner | `src/benchmarks/runner.py` rewritten: inline model configs are upserted into the registry, `{model_id}` references must exist; every prompt × model pair yields one row (setup errors become error rows); run status `completed` / `completed_with_errors` / `failed`; quality scored only when `expected_output` exists; one cost function (`metrics.calculate_cost`); bounded concurrency; DB writes after the model calls. |
| Metrics | New `src/metrics/aggregate.py` (`group_by_model`, `per_model`, `model_stats`); cost/tokens/latency/quality helpers rebuilt on it with the same public names. P95 uses nearest-rank. `recommend_best_model` drops the quality term and the "best quality" pick when no quality data exists, and reports `quality_available` and `success_rate`. `analytics/comparison.py` uses `model_stats` and no longer rounds away sub-cent costs. |
| API | Split into `schemas.py`, `routes_models.py`, `routes_benchmarks.py`; lifespan startup; `.env` loaded. New: `PUT /models/{id}`, `POST /models/{id}/test` (one call, nothing stored), `GET /benchmarks`. Duplicate model → 409, invalid endpoint config → 422, unknown run → 404. `/recommend` persists recommendations. |
| Report website | Streamlit removed. `python -m src.export` writes `site/data/{index,models}.json` and `site/data/runs/<id>.json`. `site/` is a static HTML/JS report (Plotly from cdnjs): runs overview, run detail (KPIs, recommendations, cost/latency/token charts, cost-vs-quality, comparison and request tables), models. Light/dark, phone width. `.github/workflows/pages.yml` publishes `site/` to GitHub Pages on pushes to `master`. Committed `site/data` is demo data from local mock endpoints and is labeled as such on the site. |
| Repo | `requirements.txt` trimmed (+ `httpx`; − streamlit, plotly, unused packages). `docker-compose.yml`: API on Postgres via `DATABASE_URL`, dashboard service removed. MVP guide moved to `docs/mvp_guide.md`. README rewritten. Added `AGENTS.md`, `CLAUDE.md` (imports `AGENTS.md`), `.claude/settings.json` (`"attribution": false`). |
| Tests | 13 → 40: response mapping, HTTP connector (formats, estimate fallback, retries, errors, validation), runner (error rows, run status, quality, FK-safe upsert), API flow (register/409/422/test/run/results/recommend/404), export (shape and privacy defaults). |

Scope note: this was a deliberate, approved restructure, broader than the "surgical changes" rule in `AGENTS.md`.
Later changes should follow that rule.

## Decision log

- **Generic HTTP connector before more UI.** The spec's endpoint registry was stored but never executed; nothing
  else mattered until a registered endpoint could be benchmarked.
- **Keys by env-var name only.** Keeps secrets out of the database, exports and the public site.
- **Failures are data.** Error rows make reliability visible and stop runs from looking clean when they weren't.
- **No quality without a reference.** The old length heuristic made "quality" mean "longer answer". Unscored
  stays empty; the recommender says when quality is unavailable.
- **Static report site, not a hosted app.** GitHub Pages can't run Python or hold keys. Benchmarks run locally
  through the API, the exporter publishes a read-only snapshot. The export strips endpoints, key names, prompts and
  responses by default because this repository and its Pages site are public.
- **Plotly from CDN, no build step.** Keeps `site/` editable by hand; pinned version `2.35.2`.
- **Kept the `src` package name.** Renaming to `tokenselect` with a `pyproject.toml` is a pure-move change that
  should be its own commit.
- **No AI attribution in this repository.** Set in `.claude/settings.json` and `AGENTS.md`.
- **One Pages workflow.** `pages.yml` publishes only `site/`. GitHub's starter `static.yml` (added when Pages
  was switched to GitHub Actions) was removed: it published the whole repository on every push to `master`, which
  would replace the report with a 404 on the next push that didn't touch `site/`.

## Should this repository adopt automated agentic dev workflows? (assessment, December 2026)

**Verdict: not yet.** Keep using coding agents interactively, but don't add scheduled or event-triggered agent
workflows (for example GitHub Agentic Workflows) until there is a verification gate.

Evidence (observed):
- 7 of 7 pull requests came from agent branches and all were merged, with no CI and, before this change, 13 tests
  that never exercised the API or runner.
- 5 of 7 PRs reworked the same install instructions, 4 of them on one day: agents repeating work without shared
  context or a check that would show the problem was solved.
- The "provider-agnostic endpoint" PRs added the fields everywhere but never called them, and nothing caught it.
- One maintainer, no issues, no project board: there is no backlog or triage load for agents to take over.

Inference: automation would multiply the existing pattern (plausible PRs that are merged unchecked) rather than
remove a bottleneck. The bottleneck is verification, not throughput.

Readiness ladder:
1. **Done now:** `AGENTS.md` (rules + definition of done), `CONTEXT.md` (shared memory), 40 tests covering the
   main loop.
2. **Next (small):** a GitHub Actions workflow that runs `python -m pytest -q` on every pull request, on Linux and
   Windows, Python 3.11 and 3.13, and branch protection requiring it. The Windows job directly guards the
   install problem that caused five PRs.
3. **Then, if wanted:** a PR-review agent that checks changes against `AGENTS.md` (read-only, comments only when
   the maintainer enables it), and a weekly dependency/install check that opens an issue when a fresh install
   fails. Each needs an owner (the maintainer), a readable output, and an off switch.
4. **Not recommended at this size:** autonomous agents that open feature PRs on a schedule.

## Known gaps / next steps

- CI test workflow (see readiness ladder step 2).
- Test-case library (`configs/test_cases.yaml` + loader) and running benchmarks from saved cases.
- Better quality scoring (rubrics or an LLM judge); today a partial match caps at 0.7.
- Agent-step token analytics (spec Phase 5), reliability metrics (timeouts, retries), CSV export.
- `configs/*.yaml` are still not loaded by anything; either wire them in or delete them.
- `pyproject.toml` + rename `src` → `tokenselect`; Alembic migrations once the schema settles (existing SQLite
  files need recreating after this change: new columns are not migrated).
- `POST /benchmark/run` waits for all calls; long runs need a background job.
