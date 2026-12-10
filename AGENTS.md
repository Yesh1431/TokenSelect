# AGENTS.md

Rules for any coding agent (or person) working in this repository. Read `CONTEXT.md` first: it records what
exists, why, and what is planned.

Behavioral guidelines to reduce common LLM coding mistakes. Merge with project-specific instructions as needed.

**Tradeoff:** These guidelines bias toward caution over speed. For trivial tasks, use judgment.

## 1. Think Before Coding

**Don't assume. Don't hide confusion. Surface tradeoffs.**

Before implementing:
- State your assumptions explicitly. If uncertain, ask.
- If multiple interpretations exist, present them - don't pick silently.
- If a simpler approach exists, say so. Push back when warranted.
- If something is unclear, stop. Name what's confusing. Ask.

## 2. Simplicity First

**Minimum code that solves the problem. Nothing speculative.**

- No features beyond what was asked.
- No abstractions for single-use code.
- No "flexibility" or "configurability" that wasn't requested.
- No error handling for impossible scenarios.
- If you write 200 lines and it could be 50, rewrite it.

Ask yourself: "Would a senior engineer say this is overcomplicated?" If yes, simplify.

## 3. Surgical Changes

**Touch only what you must. Clean up only your own mess.**

When editing existing code:
- Don't "improve" adjacent code, comments, or formatting.
- Don't refactor things that aren't broken.
- Match existing style, even if you'd do it differently.
- If you notice unrelated dead code, mention it - don't delete it.

When your changes create orphans:
- Remove imports/variables/functions that YOUR changes made unused.
- Don't remove pre-existing dead code unless asked.

The test: Every changed line should trace directly to the user's request.

## 4. Goal-Driven Execution

**Define success criteria. Loop until verified.**

Transform tasks into verifiable goals:
- "Add validation" → "Write tests for invalid inputs, then make them pass"
- "Fix the bug" → "Write a test that reproduces it, then make it pass"
- "Refactor X" → "Ensure tests pass before and after"

For multi-step tasks, state a brief plan:
```
1. [Step] → verify: [check]
2. [Step] → verify: [check]
3. [Step] → verify: [check]
```

Strong success criteria let you loop independently. Weak criteria ("make it work") require constant clarification.

---

**These guidelines are working if:** fewer unnecessary changes in diffs, fewer rewrites due to overcomplication,
and clarifying questions come before implementation rather than after mistakes.

---

# Project rules: TokenSelect

## Authorship

- This repository is owned by its maintainer. Commits are made with the maintainer's own git identity.
- The code is MIT-licensed (`LICENSE`: copyright Yeshwanth Chowdhary Mineni). Don't add, change or relicense
  license terms or headers unless the maintainer asks.
- Do **not** add AI attribution of any kind: no `Co-Authored-By` trailers, no "Generated with …" lines, no
  session links, in commits, pull requests, code comments or docs.
- Do **not** comment on commits, pull requests or issues unless the maintainer asks for that specific comment.
- `.claude/settings.json` sets `"attribution": false` to enforce the first point for Claude Code. If your Claude
  Code version predates that form, use
  `{"attribution": {"commit": "", "pr": "", "sessionUrl": false}}` instead. Other agents: follow this section.

## Commands

```bash
pip install -r requirements.txt
python -m pytest -q                              # must pass before any commit
python -m uvicorn src.api.app:app --reload       # API + live dashboard on :8000 (site at /, docs at /docs)
python -m src.catalog --suite free               # sync suite models from OpenRouter's public catalog
python -m src.suite free                         # run a suite (needs OPENROUTER_API_KEY; free models only)
python -m src.suite free --retry RUN_ID          # re-run only the failed requests of a run
python -m src.export --out site/data             # refresh the static report data (keeps runs the DB lacks)
python -m src.export --out site/data --prune     # ...and delete runs the DB lacks
python -m http.server 8080 --directory site      # view the static report locally
```

## Architecture (where things go)

| Concern | Location |
|---|---|
| Calling a model | `src/connectors/` — `GenericHTTPConnector` for any endpoint; `ConnectorFactory.for_model(config)` picks the connector |
| JSON path lookup / token estimate | `src/connectors/response_mapper.py`, `src/connectors/token_estimator.py` |
| Running prompts × models | `src/benchmarks/runner.py` — `prepare()` registers the run, `prepare_retry()` selects its failed pairs, `execute()` calls models (paced by `requests_per_minute`) and saves each row as it finishes |
| Suites (prompt sets + model lists) | `configs/suites/<name>.json`; loaded and turned into prompts by `src/benchmarks/cases.py` (QA cases, needle-in-a-haystack cases) |
| Running a suite (CLI and API) | `src/suite.py` — `prepare_suite()` is shared by `python -m src.suite` and `POST /suites/{name}/start` |
| Model metadata from OpenRouter | `src/catalog.py` — free models get a working endpoint config; frontier models are stored inactive (`active_flag=False`, specs only) |
| Per-model aggregation | `src/metrics/aggregate.py` (reuse it; don't write another group-by loop) |
| Recommendations | `src/metrics/scoring.py` |
| All database reads/writes | `src/storage/repository.py` |
| HTTP API | `src/api/routes_*.py`, schemas in `src/api/schemas.py`; `routes_live.py` = background suite runs, catalog sync, live `/data/*.json` |
| Report website | `src/export.py` builds the report documents (`build_index`, `export_run`, `export_models`); `site/` is static HTML/JS, no build step (`site/labels.js` holds the run and model label helpers, tested with Node). The same `site/` runs in two modes: static (Pages, reads committed `site/data`) and live (served by the API at `/`, reads `/data/*.json` built from the database, polls while a run is running) |
| Site look | `site/style.css` tokens on `:root` with light/dark; fonts Manrope (text), Space Grotesk (headings), JetBrains Mono (code/ids) from Google Fonts; buttons are `.btn` + `.btn-primary` / `.btn-ghost` (`.btn-sm`). Chart colors use the `--series-1..4` tokens only. Current look; the target rules are in "Site look: design rules" below |

### Site look: design rules

These rules apply to new site work, written for plain CSS in `site/style.css` with no build step. The site
doesn't follow them yet (it still uses Manrope, Space Grotesk and pill buttons). Restyling it waits for the
maintainer's go-ahead.

- **Typography.** Don't use Inter, Roboto or default system fonts as the design font. Load Plus Jakarta Sans
  (400, 500, 600, 700) for UI text and JetBrains Mono for numbers and code, both from Google Fonts, through
  `:root` tokens (`--font`, `--mono`). A system font may appear only as the last fallback in the stack. Headings
  get tight letter-spacing (`letter-spacing: -0.02em`), the plain-CSS version of `tracking-tight`.
- **Buttons.** Hand-written `.btn` classes, not shadcn/ui or Radix (no build step). Border radius 6px, font weight
  500, font size 14px (`0.875rem`). Every button has its own `:hover`, `:active`, `:disabled` and
  `:focus-visible` style. Focus is a 2px ring, e.g. `box-shadow: 0 0 0 2px var(--ring)`, with `--ring` defined
  for light and dark.
- **Hierarchy.** One primary action per view (`.btn-primary`, dark or accent fill). Secondary actions are subtle
  ghost buttons or 1px-bordered buttons (`.btn-ghost`).

## Invariants (tests enforce most of these)

1. Raw API keys are never stored or exported. Models carry `auth_env_var`, the *name* of an env var.
2. Every prompt × model pair produces exactly one `ModelRequest` row, including failures (`status='error'`).
   Retrying a failed pair overwrites its row (`repository.replace_request`); it never adds a second one.
3. Connectors return `ModelResponse.error(...)` for provider/HTTP/config failures; they do not raise.
4. `quality_score` is only set when the prompt has an `expected_output`. Never invent a quality signal.
5. Estimated token counts are flagged with `tokens_estimated=True`.
6. The export omits endpoint URLs, key variable names, prompts, responses and raw provider error bodies
   (reduced by `export.public_error`, since they can contain account ids) unless explicitly asked
   (`--include-responses`), because the site can be public. The live `/data` endpoints use the same export code.
7. The database is chosen only by `DATABASE_URL` (default SQLite `./tokenselect.db`).
   New columns must be nullable (or the change needs a real migration): `Database.create_tables()` adds
   missing nullable columns to existing databases and refuses missing required ones.
8. Frontier models are never benchmarked without the maintainer's explicit decision to spend money: they are
   synced with `active_flag=False` and shown as "not benchmarked". The OpenRouter key has a $0 limit.
   `BenchmarkRunner.resolve_models` refuses inactive models, so every run and retry (CLI or API) does, and an
   inline config can't switch one back on; `POST /models/{id}/test` refuses them too. Only the maintainer turns
   a model on, through `PUT /models/{id}`.
9. Catalog-synced models carry `model_class` (`free` / `frontier`) and `source='openrouter'`; manual entries
   have `source='manual'` and no class. `context_utilization` is `input_tokens / context_window` and stays empty
   when the window is unknown or the request failed.

10. Recommendations never reward failures: picks use `accuracy` (failed attempts count as wrong) and success
   rate, "fastest" needs ≥ 50% answered (no "fastest" pick at all when no model reaches that), and there is no
   "lowest cost" pick when all costs are equal.
11. A run is retried only when it isn't `running`, and a retry never marks a run `completed` while planned pairs
   still have no row (`total_requests`): such a run stays `interrupted`.
12. The export never deletes published runs by default: runs in the output folder that the database lacks stay
   in `index.json`, stripped as in invariant 6 unless this export uses `--include-responses`. Only `--prune`
   deletes them, and it prints their ids.

## Definition of done

- A test that would fail without the change exists and passes; full `python -m pytest -q` is green.
- Docs that describe the changed behaviour (README, this file, `CONTEXT.md`) are updated in the same change.
- Site changes are checked in a browser at desktop and phone width, light and dark.
- Record notable decisions in `CONTEXT.md` → "Decision log".
