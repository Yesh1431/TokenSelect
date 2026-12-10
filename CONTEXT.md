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
| Report website | Streamlit removed. `python -m src.export` writes `site/data/{index,models}.json` and `site/data/runs/<id>.json`. `site/` is a static HTML/JS report (Plotly from cdnjs): runs overview, run detail (KPIs, recommendations, cost/latency/token charts, cost-vs-quality, comparison and request tables), models. Light/dark, phone width. `.github/workflows/pages.yml` publishes `site/` to GitHub Pages on pushes to `master`. Committed `site/data` was demo data from local mock endpoints (replaced by real runs in the second change below). |
| Repo | `requirements.txt` trimmed (+ `httpx`; − streamlit, plotly, unused packages). `docker-compose.yml`: API on Postgres via `DATABASE_URL`, dashboard service removed. MVP guide moved to `docs/mvp_guide.md`. README rewritten. Added `AGENTS.md`, `CLAUDE.md` (imports `AGENTS.md`), `.claude/settings.json` (`"attribution": false`). |
| Tests | 13 → 40: response mapping, HTTP connector (formats, estimate fallback, retries, errors, validation), runner (error rows, run status, quality, FK-safe upsert), API flow (register/409/422/test/run/results/recommend/404), export (shape and privacy defaults). |

Scope note: this was a deliberate, approved restructure, broader than the "surgical changes" rule in `AGENTS.md`.
Later changes should follow that rule.

## Live real endpoints: free vs frontier (December 2026, second change)

Request: connect real endpoints, monitor context-window use live on open models, compare with frontier models in
charts and benchmarks, and replace the site's fonts and buttons. Constraints from the maintainer: one OpenRouter
key, a real-time dashboard, **no money** (the key is limited to $0).

### Structure added

| Piece | Where | What it does |
|---|---|---|
| Suite definition | `configs/suites/free.json` | Free model ids, frontier model ids (specs only), `max_tokens` (1024), `max_concurrency` (1), 5 QA cases with expected answers, needle sizes 1K/8K/32K. |
| Suite cases | `src/benchmarks/cases.py` | `load_suite`, `list_suites`, `build_prompts`; `needle_case(size)` hides a code word mid-way through filler text of ~`size` tokens (`case_id` `needle-8k`, `context_size`, `task_type='long_context'`). |
| Catalog sync | `src/catalog.py` (`python -m src.catalog --suite free`) | Reads OpenRouter's public model list (no key). Free models: active, endpoint `openrouter.ai/api/v1/chat/completions`, `auth_env_var=OPENROUTER_API_KEY`, timeout 180 s, 3 retries. Frontier: `active_flag=False`, context window and prices only. Prices converted per token → per 1K. |
| Suite runner | `src/suite.py` (`python -m src.suite free [--no-sync]`) | `prepare_suite()` registers the run for active free models; shared by the CLI and the API. |
| Runner split | `src/benchmarks/runner.py` | `prepare()` (validate, create run with `total_requests`, prompts with `case_id`/`context_size`) and `execute()` (calls models, writes each row as it finishes, so progress is visible). `run_benchmark()` = both. Rows get `context_utilization`. |
| Connector | `src/connectors/http_connector.py` | Honors `Retry-After` (capped at 60 s); an empty answer with `finish_reason=length` is reported as "No answer: hit max_tokens…" instead of a path error. |
| Schema | `src/storage/models.py` | `Model.model_class`, `Model.source`; `Prompt.case_id`, `Prompt.context_size`; `BenchmarkRun.total_requests`; `ModelRequest.context_utilization`. (Existing databases gain these columns automatically since improvement step 5.) |
| Metrics | `src/metrics/aggregate.py`, `src/analytics/comparison.py` | `avg_context_utilization`, `max_context_utilization` per model. |
| Export | `src/export.py` | `build_index()` (used by the CLI and the live API), `run_summary()`, `public_error()` (reduces `HTTP NNN: {json}` provider bodies to their message; they can contain an account `user_id`). |
| Live API | `src/api/routes_live.py`, `src/api/app.py` | `GET /suites` (with each suite's request count and pacing), `POST /catalog/sync?suite=`, `POST /suites/{name}/start` (202, runs in the background with its own session), `GET /data/index.json`, `/data/models.json`, `/data/runs/{id}.json` (same documents as the static export, `live: true`). `site/` is mounted at `/` after all routes. |
| Site | `site/index.html`, `style.css`, `app.js` | New look: Manrope / Space Grotesk / JetBrains Mono, pill buttons (`.btn-primary`, `.btn-ghost`), segmented nav, indigo accent. Live mode (when `index.live`): Live badge, "Run free suite" and "Sync catalog" buttons, progress bar, polling every 3 s while a run is running. New charts: accuracy, needle-in-a-haystack by prompt size (line per model), context window used (largest prompt / window), context windows free vs frontier (two series). Models page: class pill, $/1M prices, "Not benchmarked" for frontier. Zero cost shows as `$0`; long error details are truncated with the full text on hover. |
| Tests | `tests/test_live.py`, additions in `test_http_connector.py`, `test_export.py` | Catalog sync (mock transport), needle cases, utilization, suite prepare/execute, live start + data endpoints + privacy, site served at `/`, token-limit message, `public_error`. 41 → 51 tests. |

### Real data now on the site

`site/data` holds two real runs (Dec 3 2026) of the `free` suite on 4 free models, 32 requests each, 24/32
succeeded in both. Failures are kept as data: upstream 429s (Google's free pool for Gemma, OpenRouter's
20 requests/minute free limit) and, in the first run (`max_tokens` 256), reasoning models that spent the whole
budget before answering. Every model that answered found the needle at 1K, 8K and 32K tokens; the largest prompt
used up to 9.2% of a window (Liquid LFM, 262K). Spend: $0.

## Improvements (December 2026, third change)

Reviewed what was built and ranked the next steps by impact; each step is its own commit with tests green.

| # | Step | What changed |
|---|---|---|
| 1 | CI | `.github/workflows/tests.yml` runs `python -m pytest -q` on every pull request and push to `master`, on Ubuntu and Windows, Python 3.11 and 3.13. Requiring it before merge is a repository setting (Settings → Branches → branch protection), left to the maintainer. |
| 2 | Fair recommendations | The published run named Gemma best quality, cost *and* balanced while only 25% of its requests succeeded: quality was averaged over successful answers only, success rate was ignored, and an all-$0 cost tie was "won" arbitrarily. Now `model_stats` adds `accuracy` (failed attempts at scored prompts count as wrong; prompts nobody could score don't count), the balanced score uses accuracy plus a `reliability` term (0.5 × success rate), "fastest" only considers models that answered ≥ 50%, and there is no "lowest cost" pick when every model costs the same (`notes`). The site shows accuracy, "answered %" on each pick, and the note. `site/data` re-exported from the same two runs (no new calls): best quality and balanced are now Nemotron 3 Ultra (100% answered, 100% accurate). |
| 3 | Rate limits | Pacing: suites set `requests_per_minute` (free: 16, under OpenRouter's 20/min free limit); `BenchmarkRunner(requests_per_minute=…)` spaces call starts. Retry: `BenchmarkRunner.prepare_retry(run_id)` re-runs only the failed pairs and `repository.replace_request` overwrites their rows in place, so a run still has exactly one row per prompt × model; the run status is recomputed over all rows. Exposed as `python -m src.suite free --retry RUN_ID`, `POST /benchmark/{run_id}/retry-failed?suite=free` (background) and a "Retry N failed" button on run pages in live mode. |
| 4 | Interrupted runs | Background runs live in the API process, so a restart used to leave a run `running` forever and the site polled it forever. At startup the API now calls `repository.mark_interrupted_runs()` (`running` → `interrupted`); the site shows "Interrupted" and stops polling. Failed rows of an interrupted run can be retried; pairs that never started have no row and can't be rebuilt (prompts aren't linked to runs), so start a new run for those. |
| 5 | Existing databases | `Database.create_tables()` now adds columns that exist in the models but not in the database (nullable ones only, via `ALTER TABLE … ADD COLUMN`), so a `tokenselect.db` from before the live change keeps working with its data. A missing *required* column raises a clear error instead. Verified on a database built with the schema at `0b4732c`. |
| 6 | Quality matching | An exact match now ignores case, surrounding quotes/backticks/markdown emphasis and trailing punctuation, so `"Saturn."` or `**Saturn**` scores 1.0 instead of the 0.7 partial-match score. Signs and inner text still count (`-5` ≠ `5`). Scores are computed when a run executes, so existing rows keep their scores; the published runs had no affected answers. |
| 7 | Needle table | Under the needle chart, a table shows each model × prompt size as Found / Missed / Error / — (not run), because overlapping lines at 100% hid which model did what. |

## UI polish (December 2026, fourth change)

From the UI review (desktop and phone, light and dark), the first batch of small fixes:

| Change | What and why |
|---|---|
| Theme toggle | A sun/moon icon button instead of the words "Dark"/"Light". It shows the theme you switch to; `aria-label` and tooltip say "Switch to dark/light theme". |
| Phone header | One row at phone width (it wrapped to two). The Live badge shrinks to its pulsing dot (text still read by screen readers). |
| Tap targets | On phones, tabs, buttons and the theme toggle are at least 40px tall. |
| Run free suite | Says what a click costs: "32 requests · at least 2 min · counts against the free daily request limit" (from `GET /suites`, which now returns `requests` and `requests_per_minute`). Disabled while a run is in progress. |
| Recommendation cards | "Best balanced" shows the measures behind it (accuracy, average latency, and cost when costs differ) instead of "score 1.063". |

## Readable runs and charts (December 2026, fifth change)

The next two items from the UI review. Label helpers live in `site/labels.js` (loaded before `app.js`, tested with
Node in `tests/test_site_labels.py`, skipped when Node isn't installed).

| Change | What and why |
|---|---|
| Run names | Both published runs are called "Free models vs frontier", so they looked the same. The runs table shows each run's start date and time under its name (the separate Created column is gone), and the run page shows "Started …" under the title. Runs that share a name and a start minute also show the first 8 characters of their id. |
| Times in the viewer's zone | `created_at` is stored in UTC without an offset, and the browser read it as local time, so run times were off by the viewer's UTC offset. The site now reads offset-less times as UTC. Dates show as "Dec 3, 2026, 2:32 AM". |
| Chart labels | Charts label models with short names from the catalog ("NVIDIA: Nemotron 3 Ultra (free)" → "Nemotron 3 Ultra"), written level and wrapped onto lines instead of long tilted ids; tighter on phones. Hovers and tables keep the full model id. Models missing from the catalog, or two models with the same short name, fall back to the id without provider and tag. |

Next candidates from the review: a requests filter, "$0.75" price format, a "run it yourself" link on Pages,
"updated Xs ago", and a model detail view.

## Decision log

- **Short names on charts, full ids in tables.** Chart axes have room for a few words; tables and hovers keep the
  exact id so a reader can still tell variants apart and copy it.
- **Chart labels wrap to each chart's width.** Model names under bars wrap to fit one category's share of that
  chart (`wrapWidth` in `site/labels.js`), not to the window width: a third-width desktop card is narrower than a
  full-width phone chart. Where lines share values (needle chart), later lines are thinner with smaller points so
  the ones beneath stay visible.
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
- **Follow-ups from the review of the December fixes.** "Fastest" no longer falls back to every model when none
  answered half its requests: there is no speed pick and `notes` says why. `prepare_retry` refuses a run that is
  `running`, so two retries can't overwrite each other's rows. A retry of an interrupted run whose planned pairs
  never all started ends `interrupted`, not `completed`, because the missing pairs still have no result.
- **Two gaps from the December 5 review closed.** The frontier guard lived only in `prepare_suite`, so
  `POST /benchmark/run`, `POST /models/{id}/test` and retries could still call an inactive (frontier) model, and an
  inline config in a benchmark request could switch one back on. The check now sits in
  `BenchmarkRunner.resolve_models`, which every run and retry passes through, plus the test route. The export used
  to delete `site/data/runs` and rewrite it from the current database, so exporting from a fresh database wiped
  the published runs. It now keeps runs the database lacks (in the index too, newest first) and deletes them only
  with `--prune`.
- **Free models benchmarked, frontier as specs.** The budget is $0, so frontier models can't be called. They
  are compared on what is published (context window, price) and labeled "not benchmarked" everywhere, rather
  than mixed with numbers we didn't measure.
- **OpenRouter as the one endpoint.** One key, OpenAI-compatible, a public model catalog with context lengths and
  prices; it fits the existing `GenericHTTPConnector` with no new code path.
- **Live dashboard = the same site served by the API.** GitHub Pages can't hold a key or run Python. Locally,
  `python -m uvicorn src.api.app:app` serves `site/` plus live `/data/*.json`; the site switches to live mode
  from `index.live`. Pages keeps a committed snapshot. One codebase, two data sources.
- **Context measured three ways.** Per-request window use (`input_tokens / context_window`), needle-in-a-haystack
  accuracy at 1K/8K/32K, and published window sizes. Needle sizes stop at 32K to stay inside free rate limits.
- **Low concurrency, Retry-After.** Free tiers allow ~20 requests/minute; concurrency 1 plus honoring
  `Retry-After` keeps runs mostly inside the limit. Remaining 429s are recorded, not hidden.
- **Provider error bodies are not exported raw.** OpenRouter 429 bodies include the account `user_id`; the
  export keeps only the message.
- **Fonts and buttons.** The maintainer disliked the previous system-font look; switched to Manrope, Space
  Grotesk and JetBrains Mono with pill buttons. Fonts load from Google Fonts and fall back to system fonts.
- **Column sync, not Alembic (yet).** Every schema change so far added nullable columns, which a 20-line check at
  startup handles on SQLite and Postgres. Alembic adds a dependency and a migrations folder for problems this
  project doesn't have yet; adopt it at the first rename, type change or required column.
- **Retry overwrites, it doesn't append.** Keeping one row per pair keeps every metric and chart honest about
  what a run measured; the replaced error is gone, which is acceptable because the run is about the models, not
  the outage. Upstream 429s (a provider's shared free pool) can't be avoided by pacing, only retried later.
- **Failed requests count against a model.** A model that times out or is rate-limited on most prompts is not
  a good pick for those prompts, so recommendations use accuracy over attempts and success rate, while the
  tables still show quality among answered requests (`avg_quality`) for diagnosis.
- **MIT license (December 2026).** The README said "MIT" but there was no LICENSE file. A proprietary "All rights
  reserved" `LICENSE` was drafted first; the maintainer chose the standard MIT license instead, naming them as
  copyright holder. The README and the API's OpenAPI metadata say "MIT". A key-based tier system was built and
  dropped (PR #11, closed) on request.
- **Design rules recorded before the restyle.** The maintainer set typography (Plus Jakarta Sans, JetBrains
  Mono), button (6px radius, weight 500, 14px, distinct hover/active/disabled/focus states) and hierarchy (one
  primary action per view) rules. `AGENTS.md` holds a plain-CSS version; the site is restyled only on the
  maintainer's go-ahead.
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
2. **Done (December 2026):** `.github/workflows/tests.yml` runs `python -m pytest -q` on every pull request, on
   Linux and Windows, Python 3.11 and 3.13. The Windows job directly guards the install problem that caused five
   PRs. Still to do by the maintainer: branch protection requiring the check.
3. **Then, if wanted:** a PR-review agent that checks changes against `AGENTS.md` (read-only, comments only when
   the maintainer enables it), and a weekly dependency/install check that opens an issue when a fresh install
   fails. Each needs an owner (the maintainer), a readable output, and an off switch.
4. **Not recommended at this size:** autonomous agents that open feature PRs on a schedule.

## Known gaps / next steps

- Branch protection requiring the Tests workflow (repository setting).
- Test-case library (`configs/test_cases.yaml` + loader) and running benchmarks from saved cases.
- Better quality scoring (rubrics or an LLM judge); a correct answer inside a longer sentence still caps at 0.7.
- Agent-step token analytics (spec Phase 5), reliability metrics (timeouts, retries), CSV export.
- `configs/*.yaml` are still not loaded by anything; either wire them in or delete them.
- `pyproject.toml` + rename `src` → `tokenselect`; Alembic migrations for the first non-additive schema change
  (renames, type changes, new required columns). Additive nullable columns are handled at startup.
- `POST /benchmark/run` still waits for all calls; suites already run in the background
  (`POST /suites/{name}/start`). A restart marks unfinished runs `interrupted`; resuming their never-started
  pairs would need prompts linked to runs (or pending rows written at prepare time).
- Larger needle sizes (128K+) once rate limits allow.
