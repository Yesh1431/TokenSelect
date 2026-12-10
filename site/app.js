// TokenSelect report. Reads JSON written by `python -m src.export --out site/data`, or, when served by
// the API (`python -m uvicorn src.api.app:app`), the same documents built live from the database.
(() => {
  'use strict';

  const app = document.getElementById('app');
  const cache = new Map();
  const POLL_MS = 3000;
  let pollTimer = null;
  let live = false;

  // ---------------------------------------------------------------- data

  async function load(path) {
    if (!cache.has(path)) {
      cache.set(path, fetch(path, { cache: 'no-cache' }).then((r) => {
        if (!r.ok) throw new Error(`${path}: HTTP ${r.status}`);
        return r.json();
      }));
    }
    return cache.get(path);
  }

  // ---------------------------------------------------------------- formatting

  const esc = (v) => String(v ?? '').replace(/[&<>"']/g, (c) => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
  }[c]));
  const num = (v, d = 0) => (v == null || Number.isNaN(v) ? '—'
    : Number(v).toLocaleString(undefined, { minimumFractionDigits: d, maximumFractionDigits: d }));
  const money = (v) => {
    if (v == null) return '—';
    if (v === 0) return '$0';
    const d = Math.abs(v) >= 1 ? 2 : Math.abs(v) >= 0.01 ? 4 : 6;
    return '$' + num(v, d);
  };
  const ms = (v) => (v == null ? '—' : v >= 1000 ? `${num(v / 1000, 2)} s` : `${num(v, 0)} ms`);
  const pct = (v) => (v == null ? '—' : `${num(v * 100, 0)}%`);
  const pctFine = (v) => (v == null ? '—' : `${num(v * 100, v < 0.01 ? 3 : 1)}%`);
  const tokensShort = (v) => (v == null ? '—' : v >= 1e6 ? `${num(v / 1e6, v % 1e6 ? 2 : 0)}M`
    : v >= 1e3 ? `${num(v / 1e3, 0)}K` : num(v));
  const perMillion = (per1k) => (per1k == null ? '—' : per1k === 0 ? 'Free' : money(per1k * 1000));
  const { when: date, runWhen, shortNames, wrap, wrapWidth } = window.TSLabels;

  function runStatus(status) {
    const map = {
      completed: ['ok', 'Completed'],
      completed_with_errors: ['partial', 'Some errors'],
      failed: ['bad', 'Failed'],
      running: ['running', 'Running'],
      interrupted: ['bad', 'Interrupted'],
    };
    const [cls, label] = map[status] || ['partial', status || 'Unknown'];
    return `<span class="status ${cls}">${esc(label)}</span>`;
  }
  const classPill = (c) => `<span class="pill ${esc(c || 'manual')}">${esc(c === 'frontier' ? 'Frontier'
    : c === 'free' ? 'Free' : 'Custom')}</span>`;
  const reqStatus = (s) => (s === 'success'
    ? '<span class="status ok">Success</span>' : '<span class="status bad">Error</span>');

  const tile = (label, value, sub = '') =>
    `<div class="tile surface"><div class="label">${esc(label)}</div><div class="value">${value}</div>${
      sub ? `<div class="sub">${sub}</div>` : ''}</div>`;

  function table(columns, rows) {
    const head = columns.map((c) => `<th class="${c.num ? 'num' : ''}">${esc(c.label)}</th>`).join('');
    const body = rows.map((r) => `<tr>${columns.map((c) =>
      `<td class="${c.num ? 'num' : ''} ${c.wrap ? 'wrap' : ''}">${c.render(r)}</td>`).join('')}</tr>`).join('');
    return `<div class="table-wrap surface"><table><thead><tr>${head}</tr></thead><tbody>${body}</tbody></table></div>`;
  }

  // ---------------------------------------------------------------- charts

  const css = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  const charts = [];
  // Short model names for chart labels (full ids stay in hovers and tables); set by each view before drawing.
  let modelNames = new Map();
  const nameOf = (id) => modelNames.get(id) || id;
  // Category axis of model ids, labelled with short names. Horizontal ticks wrap onto lines as narrow as one
  // category's share of the chart `el`, so neighbouring names don't run into each other.
  const modelAxis = (axis, ids, wrapped = true, el = null) => {
    const size = window.innerWidth < 600 ? 11 : 12;
    const lineChars = wrapWidth(((el && el.clientWidth) || window.innerWidth) - 80, ids.length, size);
    return Object.assign(axis, {
      tickmode: 'array', tickvals: ids, tickangle: 0, tickfont: { size },
      ticktext: ids.map((id) => (wrapped ? wrap(esc(nameOf(id)), lineChars) : esc(nameOf(id)))),
    });
  };

  function baseLayout(yTitle) {
    return {
      margin: { l: 64, r: 12, t: 8, b: 48 },
      paper_bgcolor: 'rgba(0,0,0,0)',
      plot_bgcolor: 'rgba(0,0,0,0)',
      font: { family: css('--font') || 'system-ui', color: css('--text-secondary'), size: 12 },
      xaxis: { gridcolor: css('--grid'), linecolor: css('--border'), zeroline: false, automargin: true },
      yaxis: { title: { text: yTitle }, tickprefix: yTitle.includes('$') ? '$' : '', gridcolor: css('--grid'), linecolor: css('--border'),
               zerolinecolor: css('--border'), rangemode: 'tozero', automargin: true },
      hoverlabel: { bgcolor: css('--surface-1'), bordercolor: css('--border'),
                    font: { color: css('--text-primary') } },
      bargap: 0.45,
      bargroupgap: 0.12,
      showlegend: false,
    };
  }
  const config = { displayModeBar: false, responsive: true };

  function draw(id, build) {
    charts.push({ id, build });
    const el = document.getElementById(id);
    if (el && window.Plotly) { const { data, layout } = build(el); Plotly.newPlot(el, data, layout, config); }
  }

  function redrawAll() {
    for (const { id, build } of charts) {
      const el = document.getElementById(id);
      if (el && window.Plotly) { const { data, layout } = build(el); Plotly.react(el, data, layout, config); }
    }
  }

  // Single-measure bar per model: one series, one color.
  function barChart(id, rows, key, yTitle, fmt, share = false) {
    draw(id, (el) => ({
      data: [{
        type: 'bar', x: rows.map((r) => r.model_id), y: rows.map((r) => r[key]),
        marker: { color: css('--series-1'), cornerradius: 4 },
        hovertemplate: rows.map((r) => `<b>${esc(r.model_id)}</b><br>${esc(yTitle)}: ${fmt(r[key])}<extra></extra>`),
      }],
      layout: modelLayout(share ? shareAxis(baseLayout(yTitle)) : baseLayout(yTitle), rows, el),
    }));
  }
  const modelLayout = (layout, rows, el) => { modelAxis(layout.xaxis, rows.map((r) => r.model_id), true, el); return layout; };
  const shareAxis = (layout) => { Object.assign(layout.yaxis, { tickformat: '.0%', range: [0, 1.05] }); return layout; };

  function tokenChart(id, rows) {
    draw(id, (el) => {
      const layout = modelLayout(baseLayout('Tokens per request'), rows, el);
      layout.showlegend = true;
      layout.legend = { orientation: 'h', y: 1.12, x: 0, font: { color: css('--text-primary') } };
      layout.margin.t = 28;
      const series = [['avg_input_tokens', 'Input', '--series-1'], ['avg_output_tokens', 'Output', '--series-2']];
      return {
        data: series.map(([key, name, color]) => ({
          type: 'bar', name, x: rows.map((r) => r.model_id), y: rows.map((r) => r[key]),
          marker: { color: css(color), cornerradius: 4, line: { color: css('--surface-1'), width: 2 } },
          hovertemplate: `<b>%{x}</b><br>${name} tokens: %{y:,.0f}<extra></extra>`,
        })),
        layout,
      };
    });
  }

  function costQualityChart(id, rows) {
    draw(id, () => {
      const layout = baseLayout('Accuracy');
      layout.yaxis.tickformat = '.0%';
      layout.xaxis.title = { text: 'Average cost per request ($)' };
      const maxCost = Math.max(...rows.map((r) => r.avg_cost || 0)) || 1;
      layout.xaxis.range = [-maxCost * 0.1, maxCost * 1.1];
      layout.margin.r = 90;  // labels sit right of each point
      layout.xaxis.tickprefix = '$';
      layout.yaxis.range = [0, 1.12];
      return {
        data: [{
          type: 'scatter', mode: 'markers+text',
          x: rows.map((r) => r.avg_cost), y: rows.map((r) => r.accuracy),
          text: rows.map((r) => esc(nameOf(r.model_id))),
          textposition: 'middle right',
          cliponaxis: false,
          textfont: { color: css('--text-primary'), size: 11 },
          marker: { size: 11, color: css('--series-1'), line: { color: css('--surface-1'), width: 2 } },
          hovertemplate: rows.map((r) =>
            `<b>${esc(r.model_id)}</b><br>Accuracy: ${pct(r.accuracy)}<br>Cost: ${money(r.avg_cost)}<extra></extra>`),
        }],
        layout,
      };
    });
  }

  const SERIES = ['--series-1', '--series-2', '--series-3', '--series-4'];
  // Legend above the plot, growing upward: Plotly widens the top margin to fit however many rows it wraps to.
  const withLegend = (layout) => {
    layout.showlegend = true;
    layout.legend = { orientation: 'h', yanchor: 'bottom', y: 1.02, x: 0, font: { color: css('--text-primary') } };
    layout.margin.t = 8;
    return layout;
  };

  // Share of each model's context window used by the largest prompt it answered.
  function utilizationChart(id, rows) {
    draw(id, (el) => {
      const layout = modelLayout(baseLayout('Window used'), rows, el);
      layout.yaxis.tickformat = '.1%';
      return {
        data: [{
          type: 'bar', x: rows.map((r) => r.model_id), y: rows.map((r) => r.max_context_utilization),
          marker: { color: css('--series-1'), cornerradius: 4 },
          hovertemplate: rows.map((r) => `<b>${esc(r.model_id)}</b><br>Largest prompt: ${pctFine(r.max_context_utilization)}`
            + `<br>Average: ${pctFine(r.avg_context_utilization)}<extra></extra>`),
        }],
        layout,
      };
    });
  }

  // Needle-in-a-haystack: did each model find the hidden code word as the prompt grows?
  function needleChart(id, sizes, models, cell) {
    draw(id, () => {
      const layout = withLegend(baseLayout('Found the code word'));
      layout.yaxis.range = [-0.05, 1.1];
      layout.yaxis.tickformat = '.0%';
      layout.xaxis.title = { text: 'Prompt size (tokens)' };
      layout.xaxis.type = 'category';
      return {
        data: models.map((m, i) => ({
          type: 'scatter', mode: 'lines+markers', name: esc(nameOf(m)),
          x: sizes.map(tokensShort), y: sizes.map((size) => cell(m, size)),
          // Models often share a score, so later lines are thinner and their points smaller: drawn on top,
          // each leaves the ones beneath visible as a band and a ring.
          line: { color: css(SERIES[i % SERIES.length]), width: Math.max(6 - 1.5 * i, 1.5) },
          marker: { size: Math.max(14 - 2.5 * i, 6), color: css(SERIES[i % SERIES.length]),
                    line: { color: css('--surface-1'), width: 1 } },
          connectgaps: false,
          hovertemplate: `<b>${esc(m)}</b><br>%{x} tokens: %{y:.0%}<extra></extra>`,
        })),
        layout,
      };
    });
  }

  // Context window sizes, free models vs frontier models (frontier are specs only).
  function windowChart(id, models) {
    draw(id, () => {
      const sorted = models.filter((m) => m.context_window).sort((a, b) => a.context_window - b.context_window);
      const layout = withLegend(baseLayout(''));
      layout.xaxis = { ...layout.yaxis, title: { text: 'Tokens' }, tickprefix: '' };
      layout.yaxis = modelAxis({ automargin: true, linecolor: css('--border'), categoryorder: 'array',
                                 categoryarray: sorted.map((m) => m.model_id) }, sorted.map((m) => m.model_id), false);
      layout.margin.l = 12;
      layout.bargap = 0.35;
      const series = [['free', 'Free (benchmarked)', '--series-1'], ['frontier', 'Frontier (specs only)', '--series-2']];
      return {
        data: series.map(([cls, name, color]) => {
          const rows = sorted.filter((m) => (m.model_class || 'free') === cls);
          return {
            type: 'bar', orientation: 'h', name, y: rows.map((m) => m.model_id), x: rows.map((m) => m.context_window),
            marker: { color: css(color), cornerradius: 4 },
            hovertemplate: rows.map((m) => `<b>${esc(m.model_id)}</b><br>${num(m.context_window)} tokens<extra></extra>`),
          };
        }),
        layout,
      };
    });
  }

  // ---------------------------------------------------------------- live controls

  async function post(path) {
    const r = await fetch(path, { method: 'POST' });
    const body = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(body.detail || `HTTP ${r.status}`);
    return body;
  }

  // A suite run makes `requests` calls paced at `requests_per_minute`; free models also have a daily cap.
  function liveControls(busy, suite) {
    if (!live) return '';
    const hint = suite && suite.requests ? `${num(suite.requests)} requests`
      + (suite.requests_per_minute ? ` · at least ${num(Math.ceil(suite.requests / suite.requests_per_minute))} min` : '')
      + ' · counts against the free daily request limit.' : '';
    return `<div class="actions">
        <button class="btn btn-primary" type="button" data-action="run-suite"${busy ? ' disabled' : ''}>Run free suite</button>
        <button class="btn btn-ghost" type="button" data-action="sync">Sync catalog</button>
        <span class="note">${busy ? 'A run is in progress; wait for it to finish before starting another.'
          : `${esc(hint)} Frontier models are listed for specs only.`}</span>
      </div><div class="toast" id="toast" role="status"></div>`;
  }

  app.addEventListener('click', async (event) => {
    const button = event.target.closest('[data-action]');
    if (!button) return;
    const toast = document.getElementById('toast');
    const say = (text, error = false) => { if (toast) { toast.textContent = text; toast.classList.toggle('error', error); } };
    button.disabled = true;
    try {
      if (button.dataset.action === 'sync') {
        const res = await post('catalog/sync?suite=free');
        say(`Synced ${res.free.length} free and ${res.frontier.length} frontier models`
          + (res.missing.length ? `; not in catalog: ${res.missing.join(', ')}` : '.'));
        cache.clear();
      } else if (button.dataset.action === 'retry') {
        say('Retrying failed requests…');
        await post(`benchmark/${encodeURIComponent(button.dataset.run)}/retry-failed`);
        await route({ refresh: true });
      } else {
        say('Starting…');
        const res = await post('suites/free/start');
        cache.clear();
        location.hash = `#/run/${encodeURIComponent(res.run_id)}`;
      }
    } catch (err) {
      say(err.message, true);
    } finally {
      if (button.isConnected) button.disabled = false;
    }
  });

  // ---------------------------------------------------------------- views

  function emptyState(message) {
    return `<div class="empty">${message}<br><br>Generate data with
      <code>python -m src.export --out site/data</code></div>`;
  }

  async function viewRuns() {
    const index = await load('data/index.json');
    const runs = index.runs || [];
    setLive(index.live);
    const suite = live ? await load('suites').then((d) => d.suites.find((x) => x.id === 'free')).catch(() => null) : null;
    const cost = runs.reduce((s, r) => s + (r.total_cost || 0), 0);
    const tokens = runs.reduce((s, r) => s + (r.total_tokens || 0), 0);
    const requests = runs.reduce((s, r) => s + (r.requests || 0), 0);
    const ok = runs.reduce((s, r) => s + (r.successful || 0), 0);
    const started = runWhen(runs);

    app.innerHTML = `
      ${index.label ? `<div class="banner">${esc(index.label)}</div>` : ''}
      <h1>Benchmark runs</h1>
      <p class="muted">Every prompt is sent to every model; each pair is one request.</p>
      ${liveControls(runs.some((r) => r.status === 'running'), suite)}
      <div class="tiles">
        ${tile('Runs', num(runs.length))}
        ${tile('Requests', num(requests), `${pct(requests ? ok / requests : null)} succeeded`)}
        ${tile('Tokens', num(tokens))}
        ${tile('Spend', money(cost))}
      </div>
      ${runs.length ? table([
        { label: 'Run', render: (r) => `<a href="#/run/${encodeURIComponent(r.run_id)}">${esc(r.benchmark_name)}</a>`
          + `<div class="run-when">${esc(started.get(r.run_id))}</div>` },
        { label: 'Status', render: (r) => runStatus(r.status) },
        { label: 'Task', render: (r) => esc(r.task_type || '—') },
        { label: 'Models', num: true, render: (r) => num(r.models.length) },
        { label: 'Succeeded', num: true, render: (r) => `${num(r.successful)} / ${num(r.total_requests ?? r.requests)}` },
        { label: 'Tokens', num: true, render: (r) => num(r.total_tokens) },
        { label: 'Cost', num: true, render: (r) => money(r.total_cost) },
        { label: 'Best balanced', render: (r) => esc(r.best_balanced || '—') },
      ], runs) : emptyState('No runs exported yet.')}`;
    return runs.some((r) => r.status === 'running');
  }

  const REC_LABELS = {
    best_balanced: 'Best balanced', best_quality: 'Best quality', best_cost: 'Lowest cost', best_speed: 'Fastest',
  };

  async function viewRun(runId) {
    const data = await load(`data/runs/${encodeURIComponent(runId)}.json`);
    const { run, results, comparison, recommendation, prompts = [] } = data;
    // The index tells whether another run shares this one's name and start time; the catalog gives short names.
    const [others, catalog] = await Promise.all([
      load('data/index.json').then((d) => d.runs || []).catch(() => []),
      load('data/models.json').then((d) => d.models || []).catch(() => []),
    ]);
    const started = runWhen(others.some((r) => r.run_id === run.run_id) ? others : [run]).get(run.run_id);
    modelNames = shortNames(comparison.map((c) => c.model_id), catalog);
    const running = run.status === 'running';
    const ok = results.filter((r) => r.status === 'success');
    const totalCost = ok.reduce((s, r) => s + (r.cost || 0), 0);
    const totalTokens = ok.reduce((s, r) => s + (r.total_tokens || 0), 0);
    const avgLatency = ok.length ? ok.reduce((s, r) => s + (r.latency_ms || 0), 0) / ok.length : null;
    const estimated = ok.some((r) => r.tokens_estimated);
    const hasQuality = comparison.some((c) => c.avg_quality != null);
    const hasCost = comparison.some((c) => c.avg_cost > 0);
    const hasUtilization = comparison.some((c) => c.max_context_utilization != null);
    const total = run.total_requests || results.length;
    const caseOf = new Map(prompts.map((p) => [p.prompt_id, p.case_id]));

    // Needle cases: one cell per (model, prompt size) = share of attempts that found the code word.
    const sizeOf = new Map(prompts.filter((p) => p.context_size).map((p) => [p.prompt_id, p.context_size]));
    const sizes = [...new Set(sizeOf.values())].sort((a, b) => a - b);
    const models = comparison.map((c) => c.model_id);
    const needleCell = (model, size) => {
      const rows = results.filter((r) => r.model_id === model && sizeOf.get(r.prompt_id) === size);
      const ok = rows.filter((r) => r.status === 'success');
      return ok.length ? ok.reduce((s2, r) => s2 + (r.quality_score || 0), 0) / ok.length : null;
    };
    // Exact outcome per (model, size) for the table under the chart, where overlapping lines hide detail.
    const needleOutcome = (model, size) => {
      const rows = results.filter((r) => r.model_id === model && sizeOf.get(r.prompt_id) === size);
      if (!rows.length) return '<span class="muted">—</span>';
      const score = needleCell(model, size);
      if (score == null) return '<span class="status partial">Error</span>';
      return score >= 1 ? '<span class="status ok">Found</span>' : '<span class="status bad">Missed</span>';
    };
    const recs = recommendation ? Object.entries(recommendation.recommendations) : [];
    const stats = (rec) => recommendation.all_models?.[rec.model_id] || {};
    const sameCost = (recommendation?.notes || []).includes('All models cost the same');
    // Plain reasons; the balanced pick lists the measures it weighs instead of its raw score.
    const recValue = (kind, rec) => (kind === 'best_cost' ? `${money(rec.score)} / request`
      : kind === 'best_speed' ? `${ms(rec.score)} avg`
        : kind === 'best_quality' ? `${pct(rec.score)} accuracy`
          : [stats(rec).accuracy != null ? `${pct(stats(rec).accuracy)} accuracy` : '',
            `${ms(stats(rec).avg_latency_ms)} avg`,
            sameCost ? '' : `${money(stats(rec).avg_cost)} / request`].filter(Boolean).join(' · '));
    const answered = (rec) => stats(rec).success_rate;
    const notes = (recommendation && recommendation.notes) || [];

    app.innerHTML = `
      <p><a href="#/">← All runs</a></p>
      <h1>${esc(run.benchmark_name)}</h1>
      <p class="run-started">Started ${esc(started)}</p>
      <p class="muted">${runStatus(run.status)} · task <b>${esc(run.task_type || '—')}</b>
        · <span class="mono">${esc(run.run_id)}</span></p>
      ${running ? `<div class="surface tile"><div class="label">In progress</div>
        <div class="progress"><span style="width:${pct(results.length / (total || 1))}"></span></div>
        <div class="sub">${num(results.length)} of ${num(total)} requests done · updates every ${POLL_MS / 1000}s</div></div>` : ''}
      ${live && !running && ok.length < results.length ? `<div class="actions">
        <button class="btn btn-primary" type="button" data-action="retry" data-run="${esc(run.run_id)}">Retry ${num(results.length - ok.length)} failed</button>
        <span class="note">Re-runs only the failed requests, paced for free-tier rate limits.</span>
      </div><div class="toast" id="toast" role="status"></div>` : ''}
      <div class="tiles">
        ${tile('Succeeded', `${num(ok.length)} / ${num(total)}`, `${pct(results.length ? ok.length / results.length : null)} of finished requests`)}
        ${tile('Total tokens', num(totalTokens), estimated ? 'some counts estimated' : '')}
        ${tile('Total cost', money(totalCost))}
        ${tile('Avg latency', ms(avgLatency))}
      </div>

      ${recs.length ? `<h2>Recommendations</h2><div class="cards">${recs.map(([kind, rec]) => `
        <div class="card surface"><div class="kind">${esc(REC_LABELS[kind] || kind)}</div>
          <div class="model">${esc(rec.model_id)}</div>
          <div class="reason">${esc(recValue(kind, rec))}${answered(rec) == null ? ''
            : ` · answered ${pct(answered(rec))}`}</div></div>`).join('')}</div>
        ${notes.includes('All models cost the same') ? '<p class="muted">All models cost the same, so there is no cheapest pick.</p>' : ''}
        ${recommendation.quality_available ? '' : '<p class="muted">No quality scores in this run: add <code>expected_output</code> to prompts to rank by quality.</p>'}`
        : ''}

      ${comparison.length ? `
        <h2>By model</h2>
        <div class="charts">
          ${hasQuality ? `<div class="chart surface"><h3>${hasCost ? 'Cost vs accuracy' : 'Accuracy'}</h3>
            <p class="hint">${hasCost ? 'Up and to the left is better.' : 'Correct answers out of all scored prompts; failed requests count as wrong.'}</p>
            <div class="plot" id="c-cq"></div></div>` : ''}
          <div class="chart surface"><h3>Average latency</h3><p class="hint">Time to full response.</p><div class="plot" id="c-latency"></div></div>
          <div class="chart surface"><h3>Tokens per request</h3><p class="hint">Reasoning models spend more output tokens.</p><div class="plot" id="c-tokens"></div></div>
          ${hasCost ? '<div class="chart surface"><h3>Average cost per request</h3><div class="plot" id="c-cost"></div></div>' : ''}
        </div>
        ${hasUtilization || sizes.length ? `<h2>Context</h2><div class="charts">
          ${sizes.length ? `<div class="chart surface"><h3>Needle in a haystack</h3>
            <p class="hint">A code word is hidden mid-prompt; can the model still find it as the prompt grows?</p>
            <div class="plot" id="c-needle"></div></div>` : ''}
          ${hasUtilization ? `<div class="chart surface"><h3>Context window used</h3>
            <p class="hint">Largest prompt as a share of each model's window.</p>
            <div class="plot" id="c-util"></div></div>` : ''}
        </div>
        ${sizes.length ? `<h3 class="subhead">Needle results by prompt size</h3>${table([
          { label: 'Model', render: (m) => esc(m) },
          ...sizes.map((size) => ({ label: `${tokensShort(size)} tokens`, render: (m) => needleOutcome(m, size) })),
        ], models)}` : ''}` : ''}
        <h2>Comparison table</h2>
        ${table([
          { label: 'Model', render: (r) => esc(r.model_id) },
          { label: 'Success', num: true, render: (r) => pct(r.success_rate) },
          { label: 'Accuracy', num: true, render: (r) => pct(r.accuracy) },
          { label: 'Quality (answered)', num: true, render: (r) => num(r.avg_quality, 3) },
          { label: 'Avg cost', num: true, render: (r) => money(r.avg_cost) },
          { label: 'Avg latency', num: true, render: (r) => ms(r.avg_latency_ms) },
          { label: 'Window used (max)', num: true, render: (r) => pctFine(r.max_context_utilization) },
          { label: 'In tokens', num: true, render: (r) => num(r.avg_input_tokens) },
          { label: 'Out tokens', num: true, render: (r) => num(r.avg_output_tokens) },
          { label: 'Requests', num: true, render: (r) => num(r.request_count) },
        ], comparison)}` : emptyState('No successful requests in this run.')}

      <h2>Requests</h2>
      ${table([
        { label: 'Model', render: (r) => esc(r.model_id) },
        { label: 'Case', render: (r) => esc(caseOf.get(r.prompt_id) || '—') },
        { label: 'Status', render: (r) => reqStatus(r.status) },
        { label: 'Tokens in / out', num: true, render: (r) =>
          `${num(r.input_tokens)} / ${num(r.output_tokens)}${r.tokens_estimated ? '<span class="tag">est.</span>' : ''}` },
        { label: 'Latency', num: true, render: (r) => ms(r.latency_ms) },
        { label: 'Cost', num: true, render: (r) => money(r.cost) },
        { label: 'Quality', num: true, render: (r) => num(r.quality_score, 3) },
        { label: 'Detail', wrap: true, render: (r) => {
          const text = r.error_message || r.response_text || '';
          return text.length > 120 ? `<span title="${esc(text)}">${esc(text.slice(0, 120))}…</span>` : esc(text);
        } },
      ], results)}`;

    if (comparison.length) {
      if (hasCost) barChart('c-cost', comparison, 'avg_cost', 'Cost ($)', money);
      barChart('c-latency', comparison, 'avg_latency_ms', 'Latency (ms)', ms);
      tokenChart('c-tokens', comparison);
      if (hasQuality && hasCost) costQualityChart('c-cq', comparison.filter((c) => c.accuracy != null));
      else if (hasQuality) barChart('c-cq', comparison, 'accuracy', 'Accuracy', pct, true);
      if (sizes.length) needleChart('c-needle', sizes, models, needleCell);
      if (hasUtilization) utilizationChart('c-util', comparison);
    }
    return running;
  }

  async function viewModels() {
    const { models } = await load('data/models.json');
    const free = models.filter((m) => m.model_class !== 'frontier');
    const frontier = models.filter((m) => m.model_class === 'frontier');
    const largest = (list) => Math.max(0, ...list.map((m) => m.context_window || 0));
    app.innerHTML = `
      <h1>Models</h1>
      <p class="muted">Free open models are benchmarked. Frontier models are listed with their published context
        window and price only; they are <b>not benchmarked</b> here. Endpoint URLs and key names are not published.</p>
      ${models.length ? `
        <div class="tiles">
          ${tile('Free models', num(free.length), `largest window ${tokensShort(largest(free))}`)}
          ${tile('Frontier models', num(frontier.length), frontier.length ? `largest window ${tokensShort(largest(frontier))}` : '')}
        </div>
        <div class="charts">
          <div class="chart wide surface"><h3>Context window: free vs frontier</h3>
            <p class="hint">Maximum tokens per request, as published by the provider.</p>
            <div class="plot" id="c-windows"></div></div>
        </div>
        <h2>All models</h2>
        ${table([
          { label: 'Model', render: (m) => `<span class="mono">${esc(m.model_id)}</span>` },
          { label: 'Class', render: (m) => classPill(m.model_class) },
          { label: 'Provider', render: (m) => esc(m.provider) },
          { label: 'Context window', num: true, render: (m) => num(m.context_window) },
          { label: 'Input $/1M', num: true, render: (m) => perMillion(m.pricing_input_per_1k) },
          { label: 'Output $/1M', num: true, render: (m) => perMillion(m.pricing_output_per_1k) },
          { label: 'Benchmarked', render: (m) => (m.active_flag ? 'Yes' : '<span class="muted">Not benchmarked</span>') },
        ], [...models].sort((a, b) => (a.model_class === b.model_class ? 0 : a.model_class === 'frontier' ? 1 : -1)))}`
        : emptyState('No models exported yet.')}`;
    modelNames = shortNames(models.map((m) => m.model_id), models);
    if (models.length) windowChart('c-windows', models);
    return false;
  }

  // ---------------------------------------------------------------- router

  function setLive(value) {
    live = Boolean(value);
    document.getElementById('live-badge').hidden = !live;
  }

  async function route({ refresh = false } = {}) {
    clearTimeout(pollTimer);
    if (refresh) cache.clear();
    charts.length = 0;
    const hash = location.hash.replace(/^#/, '') || '/';
    const [, view, arg] = hash.split('/');
    document.querySelectorAll('[data-nav]').forEach((a) =>
      a.classList.toggle('active', a.dataset.nav === (view === 'models' ? 'models' : 'runs')));
    let running = false;
    try {
      if (!refresh) setLive((await load('data/index.json')).live);
      if (view === 'run' && arg) running = await viewRun(decodeURIComponent(arg));
      else if (view === 'models') running = await viewModels();
      else running = await viewRuns();
    } catch (err) {
      app.innerHTML = emptyState(`Could not load report data (${esc(err.message)}).`);
    }
    if (!refresh) window.scrollTo(0, 0);
    // Live mode: keep refreshing while a run is in progress.
    if (live && running) pollTimer = setTimeout(() => route({ refresh: true }), POLL_MS);
    footer();
  }

  async function footer() {
    try {
      const index = await load('data/index.json');
      document.getElementById('generated').textContent = index.live
        ? `Live from the local database · ${date(index.generated_at)}` : `Data exported ${date(index.generated_at)}`;
    } catch { /* shown by the view */ }
  }

  // ---------------------------------------------------------------- theme

  const toggle = document.querySelector('.theme-toggle');
  const isDark = () => (document.documentElement.dataset.theme
    ? document.documentElement.dataset.theme === 'dark' : matchMedia('(prefers-color-scheme: dark)').matches);
  const ICONS = {
    sun: '<svg viewBox="0 0 24 24" width="18" height="18" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/></svg>',
    moon: '<svg viewBox="0 0 24 24" width="18" height="18" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8z"/></svg>',
  };
  // The icon shows the theme you switch to.
  const label = () => {
    const next = isDark() ? 'light' : 'dark';
    toggle.innerHTML = ICONS[next === 'light' ? 'sun' : 'moon'];
    toggle.setAttribute('aria-label', `Switch to ${next} theme`);
    toggle.title = `Switch to ${next} theme`;
  };
  try {
    const saved = localStorage.getItem('ts-theme');
    if (saved) document.documentElement.dataset.theme = saved;
  } catch { /* storage unavailable */ }
  label();
  toggle.addEventListener('click', () => {
    const next = isDark() ? 'light' : 'dark';
    document.documentElement.dataset.theme = next;
    try { localStorage.setItem('ts-theme', next); } catch { /* ignore */ }
    label();
    redrawAll();
  });
  matchMedia('(prefers-color-scheme: dark)').addEventListener('change', () => { label(); redrawAll(); });

  window.addEventListener('hashchange', () => route());
  route();
})();
