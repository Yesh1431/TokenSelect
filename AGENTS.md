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
python -m uvicorn src.api.app:app --reload       # API on :8000, docs at /docs
python -m src.export --out site/data             # refresh report data
python -m http.server 8080 --directory site      # view the report locally
```

## Architecture (where things go)

| Concern | Location |
|---|---|
| Calling a model | `src/connectors/` — `GenericHTTPConnector` for any endpoint; `ConnectorFactory.for_model(config)` picks the connector |
| JSON path lookup / token estimate | `src/connectors/response_mapper.py`, `src/connectors/token_estimator.py` |
| Running prompts × models | `src/benchmarks/runner.py` |
| Per-model aggregation | `src/metrics/aggregate.py` (reuse it; don't write another group-by loop) |
| Recommendations | `src/metrics/scoring.py` |
| All database reads/writes | `src/storage/repository.py` |
| HTTP API | `src/api/routes_*.py`, schemas in `src/api/schemas.py` |
| Report website | `src/export.py` writes `site/data/*.json`; `site/` is static HTML/JS, no build step |

## Invariants (tests enforce most of these)

1. Raw API keys are never stored or exported. Models carry `auth_env_var`, the *name* of an env var.
2. Every prompt × model pair produces exactly one `ModelRequest` row, including failures (`status='error'`).
3. Connectors return `ModelResponse.error(...)` for provider/HTTP/config failures; they do not raise.
4. `quality_score` is only set when the prompt has an `expected_output`. Never invent a quality signal.
5. Estimated token counts are flagged with `tokens_estimated=True`.
6. The export omits endpoint URLs, key variable names, prompts and responses unless explicitly asked
   (`--include-responses`), because the site can be public.
7. The database is chosen only by `DATABASE_URL` (default SQLite `./tokenselect.db`).

## Definition of done

- A test that would fail without the change exists and passes; full `python -m pytest -q` is green.
- Docs that describe the changed behaviour (README, this file, `CONTEXT.md`) are updated in the same change.
- Site changes are checked in a browser at desktop and phone width, light and dark.
- Record notable decisions in `CONTEXT.md` → "Decision log".
