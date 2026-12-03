// TokenSelect static report. Reads JSON written by `python -m src.export --out site/data`.
(() => {
  'use strict';

  const app = document.getElementById('app');
  const cache = new Map();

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
    const d = Math.abs(v) >= 1 ? 2 : Math.abs(v) >= 0.01 ? 4 : 6;
    return '$' + num(v, d);
  };
  const ms = (v) => (v == null ? '—' : v >= 1000 ? `${num(v / 1000, 2)} s` : `${num(v, 0)} ms`);
  const pct = (v) => (v == null ? '—' : `${num(v * 100, 0)}%`);
  const date = (v) => (v ? new Date(v).toLocaleString(undefined, { dateStyle: 'short', timeStyle: 'short' }) : '—');

  function runStatus(status) {
    const map = {
      completed: ['ok', 'Completed'],
      completed_with_errors: ['partial', 'Some errors'],
      failed: ['bad', 'Failed'],
      running: ['partial', 'Running'],
    };
    const [cls, label] = map[status] || ['partial', status || 'Unknown'];
    return `<span class="status ${cls}">${esc(label)}</span>`;
  }
  const reqStatus = (s) => (s === 'success'
    ? '<span class="status ok">Success</span>' : '<span class="status bad">Error</span>');

  const tile = (label, value, sub = '') =>
    `<div class="tile"><div class="label">${esc(label)}</div><div class="value">${value}</div>${
      sub ? `<div class="sub">${sub}</div>` : ''}</div>`;

  function table(columns, rows) {
    const head = columns.map((c) => `<th class="${c.num ? 'num' : ''}">${esc(c.label)}</th>`).join('');
    const body = rows.map((r) => `<tr>${columns.map((c) =>
      `<td class="${c.num ? 'num' : ''} ${c.wrap ? 'wrap' : ''}">${c.render(r)}</td>`).join('')}</tr>`).join('');
    return `<div class="table-wrap"><table><thead><tr>${head}</tr></thead><tbody>${body}</tbody></table></div>`;
  }

  // ---------------------------------------------------------------- charts

  const css = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  const charts = [];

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
    if (el && window.Plotly) { const { data, layout } = build(); Plotly.newPlot(el, data, layout, config); }
  }

  function redrawAll() {
    for (const { id, build } of charts) {
      const el = document.getElementById(id);
      if (el && window.Plotly) { const { data, layout } = build(); Plotly.react(el, data, layout, config); }
    }
  }

  // Single-measure bar per model: one series, one color.
  function barChart(id, rows, key, yTitle, fmt) {
    draw(id, () => ({
      data: [{
        type: 'bar', x: rows.map((r) => r.model_id), y: rows.map((r) => r[key]),
        marker: { color: css('--series-1'), cornerradius: 4 },
        hovertemplate: rows.map((r) => `<b>${esc(r.model_id)}</b><br>${esc(yTitle)}: ${fmt(r[key])}<extra></extra>`),
      }],
      layout: baseLayout(yTitle),
    }));
  }

  function tokenChart(id, rows) {
    draw(id, () => {
      const layout = baseLayout('Tokens per request');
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
      const layout = baseLayout('Quality score');
      layout.xaxis.title = { text: 'Average cost per request ($)' };
      const maxCost = Math.max(...rows.map((r) => r.avg_cost || 0)) || 1;
      layout.xaxis.range = [-maxCost * 0.1, maxCost * 1.1];
      layout.margin.r = 90;  // labels sit right of each point
      layout.xaxis.tickprefix = '$';
      layout.yaxis.range = [0, 1.12];
      return {
        data: [{
          type: 'scatter', mode: 'markers+text',
          x: rows.map((r) => r.avg_cost), y: rows.map((r) => r.avg_quality),
          text: rows.map((r) => r.model_id),
          textposition: 'middle right',
          cliponaxis: false,
          textfont: { color: css('--text-primary'), size: 11 },
          marker: { size: 11, color: css('--series-1'), line: { color: css('--surface-1'), width: 2 } },
          hovertemplate: rows.map((r) =>
            `<b>${esc(r.model_id)}</b><br>Quality: ${num(r.avg_quality, 3)}<br>Cost: ${money(r.avg_cost)}<extra></extra>`),
        }],
        layout,
      };
    });
  }

  // ---------------------------------------------------------------- views

  function emptyState(message) {
    return `<div class="empty">${message}<br><br>Generate data with
      <code>python -m src.export --out site/data</code></div>`;
  }

  async function viewRuns() {
    const index = await load('data/index.json');
    const runs = index.runs || [];
    const cost = runs.reduce((s, r) => s + (r.total_cost || 0), 0);
    const tokens = runs.reduce((s, r) => s + (r.total_tokens || 0), 0);
    const requests = runs.reduce((s, r) => s + (r.requests || 0), 0);
    const ok = runs.reduce((s, r) => s + (r.successful || 0), 0);

    app.innerHTML = `
      ${index.label ? `<div class="banner">${esc(index.label)}</div>` : ''}
      <h1>Benchmark runs</h1>
      <p class="muted">Every prompt is sent to every model; each pair is one request.</p>
      <div class="tiles">
        ${tile('Runs', num(runs.length))}
        ${tile('Requests', num(requests), `${pct(requests ? ok / requests : null)} succeeded`)}
        ${tile('Tokens', num(tokens))}
        ${tile('Spend', money(cost))}
      </div>
      ${runs.length ? table([
        { label: 'Run', render: (r) => `<a href="#/run/${encodeURIComponent(r.run_id)}">${esc(r.benchmark_name)}</a>` },
        { label: 'Status', render: (r) => runStatus(r.status) },
        { label: 'Task', render: (r) => esc(r.task_type || '—') },
        { label: 'Models', num: true, render: (r) => num(r.models.length) },
        { label: 'Requests', num: true, render: (r) => `${num(r.successful)} / ${num(r.requests)}` },
        { label: 'Tokens', num: true, render: (r) => num(r.total_tokens) },
        { label: 'Cost', num: true, render: (r) => money(r.total_cost) },
        { label: 'Best balanced', render: (r) => esc(r.best_balanced || '—') },
        { label: 'Created', render: (r) => esc(date(r.created_at)) },
      ], runs) : emptyState('No runs exported yet.')}`;
  }

  const REC_LABELS = {
    best_balanced: 'Best balanced', best_quality: 'Best quality', best_cost: 'Lowest cost', best_speed: 'Fastest',
  };

  async function viewRun(runId) {
    const data = await load(`data/runs/${encodeURIComponent(runId)}.json`);
    const { run, results, comparison, recommendation } = data;
    const ok = results.filter((r) => r.status === 'success');
    const totalCost = ok.reduce((s, r) => s + (r.cost || 0), 0);
    const totalTokens = ok.reduce((s, r) => s + (r.total_tokens || 0), 0);
    const avgLatency = ok.length ? ok.reduce((s, r) => s + (r.latency_ms || 0), 0) / ok.length : null;
    const estimated = ok.some((r) => r.tokens_estimated);
    const hasQuality = comparison.some((c) => c.avg_quality != null);
    const recs = recommendation ? Object.entries(recommendation.recommendations) : [];
    const recValue = (kind, rec) => (kind === 'best_cost' ? `${money(rec.score)} / request`
      : kind === 'best_speed' ? `${ms(rec.score)} avg` : `score ${num(rec.score, 3)}`);

    app.innerHTML = `
      <p><a href="#/">← All runs</a></p>
      <h1>${esc(run.benchmark_name)}</h1>
      <p class="muted">${runStatus(run.status)} · task <b>${esc(run.task_type || '—')}</b> · ${esc(date(run.created_at))}
        · <span class="mono">${esc(run.run_id)}</span></p>
      <div class="tiles">
        ${tile('Requests', `${num(ok.length)} / ${num(results.length)}`, `${pct(results.length ? ok.length / results.length : null)} succeeded`)}
        ${tile('Total tokens', num(totalTokens), estimated ? 'some counts estimated' : '')}
        ${tile('Total cost', money(totalCost))}
        ${tile('Avg latency', ms(avgLatency))}
      </div>

      ${recs.length ? `<h2>Recommendations</h2><div class="cards">${recs.map(([kind, rec]) => `
        <div class="card"><div class="kind">${esc(REC_LABELS[kind] || kind)}</div>
          <div class="model">${esc(rec.model_id)}</div>
          <div class="reason">${esc(recValue(kind, rec))}</div></div>`).join('')}</div>
        ${recommendation.quality_available ? '' : '<p class="muted">No quality scores in this run: add <code>expected_output</code> to prompts to rank by quality.</p>'}`
        : ''}

      ${comparison.length ? `
        <h2>By model</h2>
        <div class="charts">
          <div class="chart"><h3>Average cost per request</h3><div class="plot" id="c-cost"></div></div>
          <div class="chart"><h3>Average latency</h3><div class="plot" id="c-latency"></div></div>
          <div class="chart"><h3>Tokens per request</h3><div class="plot" id="c-tokens"></div></div>
          ${hasQuality ? '<div class="chart"><h3>Cost vs quality</h3><div class="plot" id="c-cq"></div></div>' : ''}
        </div>
        <h2>Comparison table</h2>
        ${table([
          { label: 'Model', render: (r) => esc(r.model_id) },
          { label: 'Success', num: true, render: (r) => pct(r.success_rate) },
          { label: 'Quality', num: true, render: (r) => num(r.avg_quality, 3) },
          { label: 'Avg cost', num: true, render: (r) => money(r.avg_cost) },
          { label: 'Avg latency', num: true, render: (r) => ms(r.avg_latency_ms) },
          { label: 'In tokens', num: true, render: (r) => num(r.avg_input_tokens) },
          { label: 'Out tokens', num: true, render: (r) => num(r.avg_output_tokens) },
          { label: 'Requests', num: true, render: (r) => num(r.request_count) },
        ], comparison)}` : emptyState('No successful requests in this run.')}

      <h2>Requests</h2>
      ${table([
        { label: 'Model', render: (r) => esc(r.model_id) },
        { label: 'Status', render: (r) => reqStatus(r.status) },
        { label: 'Tokens in / out', num: true, render: (r) =>
          `${num(r.input_tokens)} / ${num(r.output_tokens)}${r.tokens_estimated ? '<span class="tag">est.</span>' : ''}` },
        { label: 'Latency', num: true, render: (r) => ms(r.latency_ms) },
        { label: 'Cost', num: true, render: (r) => money(r.cost) },
        { label: 'Quality', num: true, render: (r) => num(r.quality_score, 3) },
        { label: 'Detail', wrap: true, render: (r) => esc(r.error_message || r.response_text || '') },
      ], results)}`;

    if (comparison.length) {
      barChart('c-cost', comparison, 'avg_cost', 'Cost ($)', money);
      barChart('c-latency', comparison, 'avg_latency_ms', 'Latency (ms)', ms);
      tokenChart('c-tokens', comparison);
      if (hasQuality) costQualityChart('c-cq', comparison.filter((c) => c.avg_quality != null));
    }
  }

  async function viewModels() {
    const { models } = await load('data/models.json');
    app.innerHTML = `
      <h1>Models</h1>
      <p class="muted">Registered models and pricing. Endpoint URLs and key names are not published.</p>
      ${models.length ? table([
        { label: 'Model ID', render: (m) => esc(m.model_id) },
        { label: 'Provider', render: (m) => esc(m.provider) },
        { label: 'Model', render: (m) => `<span class="mono">${esc(m.model_name)}</span>` },
        { label: 'Format', render: (m) => esc(m.request_format || 'sdk') },
        { label: 'Context', num: true, render: (m) => num(m.context_window) },
        { label: 'Input $/1K', num: true, render: (m) => money(m.pricing_input_per_1k) },
        { label: 'Output $/1K', num: true, render: (m) => money(m.pricing_output_per_1k) },
        { label: 'Active', render: (m) => (m.active_flag ? 'Yes' : 'No') },
      ], models) : emptyState('No models exported yet.')}`;
  }

  // ---------------------------------------------------------------- router

  async function route() {
    charts.length = 0;
    const hash = location.hash.replace(/^#/, '') || '/';
    const [, view, arg] = hash.split('/');
    document.querySelectorAll('[data-nav]').forEach((a) =>
      a.classList.toggle('active', a.dataset.nav === (view === 'models' ? 'models' : 'runs')));
    try {
      if (view === 'run' && arg) await viewRun(decodeURIComponent(arg));
      else if (view === 'models') await viewModels();
      else await viewRuns();
    } catch (err) {
      app.innerHTML = emptyState(`Could not load report data (${esc(err.message)}).`);
    }
    window.scrollTo(0, 0);
  }

  async function footer() {
    try {
      const index = await load('data/index.json');
      document.getElementById('generated').textContent = `Data exported ${date(index.generated_at)}`;
    } catch { /* shown by the view */ }
  }

  // ---------------------------------------------------------------- theme

  const toggle = document.querySelector('.theme-toggle');
  try {
    const saved = localStorage.getItem('ts-theme');
    if (saved) document.documentElement.dataset.theme = saved;
  } catch { /* storage unavailable */ }
  toggle.addEventListener('click', () => {
    const dark = document.documentElement.dataset.theme
      ? document.documentElement.dataset.theme === 'dark'
      : matchMedia('(prefers-color-scheme: dark)').matches;
    const next = dark ? 'light' : 'dark';
    document.documentElement.dataset.theme = next;
    try { localStorage.setItem('ts-theme', next); } catch { /* ignore */ }
    redrawAll();
  });
  matchMedia('(prefers-color-scheme: dark)').addEventListener('change', redrawAll);

  window.addEventListener('hashchange', route);
  route();
  footer();
})();
