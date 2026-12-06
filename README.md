# TokenSelect

Benchmark any LLM endpoint on your own prompts, then compare models on quality, token usage, cost and latency.

- **Any provider**: register an HTTP endpoint (OpenAI-compatible, Anthropic-compatible, or custom JSON with your own
  request template and response paths). OpenAI/Anthropic SDK connectors are built in as well.
- **Benchmark runner**: every prompt × every model, run concurrently. Every pair is stored, failures included.
- **Metrics**: tokens (estimated when an endpoint doesn't report usage), cost from your pricing, latency, and
  quality scored against `expected_output`.
- **Recommendations**: best quality, lowest cost, fastest, and a weighted balance.
- **Report website**: a static site (`site/`) you can open locally or publish with GitHub Pages.

## Quick start

Python 3.11+ (3.11 has the most reliable wheels on Windows).

```bash
python -m venv .venv
source .venv/bin/activate          # Windows PowerShell: .venv\Scripts\Activate.ps1
pip install -r requirements.txt
cp .env.example .env               # then edit
```

### Windows troubleshooting

If install fails on Python 3.14 (source builds of `pydantic-core` etc.), use Python 3.11:

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip setuptools wheel
pip install -r requirements.txt
```

## Run the API

```bash
python -m uvicorn src.api.app:app --reload
```

Interactive docs: http://localhost:8000/docs. Data goes to `DATABASE_URL` (default: `./tokenselect.db`).

### 1. Register a model endpoint

API keys are never stored: put the key in an environment variable and give its name.

```bash
curl -X POST localhost:8000/models -H 'content-type: application/json' -d '{
  "model_id": "kimi-k2",
  "provider": "Kimi",
  "model_name": "kimi-k2",
  "endpoint_url": "https://api.example.com/v1/chat/completions",
  "request_format": "openai_compatible",
  "auth_type": "bearer",
  "auth_env_var": "KIMI_API_KEY",
  "pricing_input_per_1k": 0.001,
  "pricing_output_per_1k": 0.002
}'
```

Check the connection with `POST /models/{model_id}/test`.

For a custom API, use `"request_format": "custom_json"` with a template and response paths:

```json
{
  "request_template": "{\"input\": \"{{prompt}}\", \"model\": \"{{model}}\"}",
  "response_text_path": "output.text",
  "usage_input_path": "usage.in",
  "usage_output_path": "usage.out"
}
```

Paths accept `a.b.0.c` or `a.b[0].c`. If usage paths are missing, tokens are estimated and flagged.

### 2. Run a benchmark

```bash
curl -X POST localhost:8000/benchmark/run -H 'content-type: application/json' -d '{
  "name": "support_qa",
  "task_type": "customer_support",
  "models": [{"model_id": "kimi-k2"}],
  "prompts": [
    {"prompt_text": "What is the capital of France?", "expected_output": "Paris"}
  ]
}'
```

Then `GET /benchmark/{run_id}` for results and `POST /recommend` with `{"run_id": "..."}` for recommendations.
Quality is only scored for prompts that have an `expected_output`.

### Use it from Python

```python
import asyncio
from src.storage import init_db
from src.benchmarks import BenchmarkRunner

db = init_db()
with db.session_scope() as session:
    run_id = asyncio.run(BenchmarkRunner(session).run_benchmark(
        benchmark_name="support_qa",
        prompts=[{"prompt_text": "How do I reset my password?"}],
        models=[{"model_id": "kimi-k2"}],
    ))
```

## Free models vs frontier, live (OpenRouter)

Benchmark free open models on OpenRouter and compare them with frontier models' published specs, at no cost.

1. Create an OpenRouter key (a $0 credit limit is fine) and put it in `.env`:

   ```
   OPENROUTER_API_KEY=sk-or-...
   ```

2. Start the live dashboard:

   ```bash
   python -m uvicorn src.api.app:app
   ```

3. Open http://localhost:8000, click **Sync catalog**, then **Run free suite**. The run page fills in as answers
   arrive (it refreshes every 3 seconds).

Or from the command line:

```bash
python -m src.suite free
```

The suite (`configs/suites/free.json`) sends 5 short questions with known answers and 3 needle-in-a-haystack
prompts (a code word hidden in ~1K, 8K and 32K tokens of filler) to each free model. Charts show accuracy,
latency, tokens, how much of each model's context window the largest prompt used, whether the needle was found as
prompts grow, and context window sizes of free vs frontier models. Frontier models are **not benchmarked**: only
their published context window and price are shown.

Free models are rate-limited (about 20 requests a minute, and daily caps); rate-limited requests are recorded as
errors rather than hidden. Edit `configs/suites/free.json` to change models or cases.

## Product tiers and license keys

Without a license key TokenSelect runs as the **Free** tier. A signed key unlocks **Pro** or **Enterprise**:

| | Free | Pro | Enterprise |
|---|---|---|---|
| Benchmarks, suites and exports from the command line | ✓ | ✓ | ✓ |
| Active models | 5 | 25 | unlimited |
| Start runs and catalog syncs from the dashboard/API (`live_runs`) | — | ✓ | ✓ |
| Export prompts and responses (`--include-responses`) | — | ✓ | ✓ |
| Seats (recorded in the key; enforced once login exists) | 1 | 5 | per contract |

Install a key with an environment variable or a file:

```
TOKENSELECT_LICENSE=TS1....
# or
TOKENSELECT_LICENSE_FILE=/path/to/tokenselect.lic
```

Keys are checked offline (Ed25519 signature, no network call). After the expiry date a key keeps working for a
grace period (14 days by default) with a warning, then the install falls back to Free. When a limit is hit, the
API answers `402` with `{"detail": {"code": "model_limit" | "feature_not_licensed", "message": "..."}}` and the
dashboard shows the message. `GET /license` shows the tier, limits, expiry and usage.

Issuing keys (maintainer only):

```bash
python -m src.licensing keygen --private-key ~/tokenselect-license.pem
```

```bash
python -m src.licensing issue --private-key ~/tokenselect-license.pem --tier pro --customer "Acme" --expires 2027-12-31
```

`keygen` writes the public key to `src/licensing/public_key.pem` (commit it); keep the private key outside the
repository. Until a public key is committed, every key is reported as not verifiable and the Free tier applies.

## Report website

Export results to static JSON, then view the site:

```bash
python -m src.export --out site/data
```

```bash
python -m http.server 8080 --directory site
```

Open http://localhost:8080. By default the export leaves out endpoint URLs, key variable names, prompts,
responses and raw provider error bodies; add `--include-responses` to include them. Use `--run RUN_ID` (repeatable) to export
selected runs.

### Publish with GitHub Pages

1. In the repository: **Settings → Pages → Build and deployment → Source: GitHub Actions**.
2. Commit `site/data` and push to `master`. `.github/workflows/pages.yml` publishes `site/`.

A Pages site is public (private Pages needs GitHub Enterprise Cloud), so review the exported data before pushing.
The data committed today is two real runs of the free suite (December 2026).

## Postgres via Docker

```bash
docker compose up --build
```

The API container uses `DATABASE_URL=postgresql://postgres:postgres@postgres:5432/tokenselect`.

## Tests

```bash
python -m pytest -q
```

## Layout

```
src/
├── connectors/   # generic HTTP connector, response mapping, token estimate, SDK connectors
├── benchmarks/   # benchmark runner, suite cases (QA, needle-in-a-haystack)
├── metrics/      # aggregation, cost, tokens, latency, quality, scoring
├── analytics/    # comparison table
├── storage/      # SQLAlchemy models, DB setup, repository (all queries)
├── api/          # FastAPI app and routes
├── licensing/    # license keys, tiers, limits (python -m src.licensing)
├── catalog.py    # sync model specs from OpenRouter's catalog
├── suite.py      # run a suite from configs/suites/
└── export.py     # JSON export for the report site (also served live by the API)
configs/suites/   # benchmark suites
site/             # report website: static on GitHub Pages, live when served by the API
docs/             # product spec and MVP guide
```

See `CONTEXT.md` for the history and design decisions, and `AGENTS.md` for contributor rules.

## License

MIT
