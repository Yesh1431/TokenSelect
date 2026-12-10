// Display labels for runs and models, shared by app.js and tests/test_site_labels.py (run with Node).
(() => {
  'use strict';

  // The database stores UTC times without an offset; read those as UTC, not as the viewer's local time.
  const parseTime = (v) => new Date(/[zZ]|[+-]\d\d:?\d\d$/.test(v) ? v : `${v}Z`);

  const DATE_TIME = { dateStyle: 'medium', timeStyle: 'short' };
  const when = (v, locale, timeZone) => (v ? parseTime(v).toLocaleString(locale, { ...DATE_TIME, timeZone }) : '—');

  // Runs are told apart by when they started; runs that share a benchmark name and start minute also get a
  // short id. Returns run_id → "Dec 3, 2026, 2:32 AM" (or "… · eecc71b9").
  function runWhen(runs, locale, timeZone) {
    const time = runs.map((r) => when(r.created_at, locale, timeZone));
    const key = runs.map((r, i) => `${r.benchmark_name}\n${time[i]}`);
    return new Map(runs.map((r, i) => [r.run_id,
      key.filter((k) => k === key[i]).length > 1 ? `${time[i]} · ${String(r.run_id).slice(0, 8)}` : time[i]]));
  }

  // "nvidia/nemotron-3-ultra-550b-a55b:free" → "nemotron-3-ultra-550b-a55b"
  const idShort = (id) => String(id).replace(/^[^/]*\//, '').replace(/:[^:]*$/, '');

  // Short chart labels from catalog names ("NVIDIA: Nemotron 3 Ultra (free)" → "Nemotron 3 Ultra"),
  // falling back to the id without provider and tag. Labels that would clash keep the shortened id.
  function shortNames(ids, catalog = []) {
    const family = new Map(catalog.map((m) => [m.model_id, m.model_family]));
    const name = (id) => {
      const f = family.get(id);
      const clean = f && f.replace(/^[^:]*:\s*/, '').replace(/\s*\((free|beta|preview)\)$/i, '').trim();
      return clean || idShort(id);
    };
    const labels = ids.map(name);
    return new Map(ids.map((id, i) => [id,
      labels.filter((l) => l === labels[i]).length > 1 ? idShort(id) : labels[i]]));
  }

  // Break a label into lines of at most `max` characters at spaces, for horizontal axis ticks.
  function wrap(label, max = 12) {
    const lines = [];
    for (const word of String(label).split(' ')) {
      const last = lines.length - 1;
      if (last >= 0 && `${lines[last]} ${word}`.length <= max) lines[last] += ` ${word}`;
      else lines.push(word);
    }
    return lines.join('<br>');
  }

  const api = { parseTime, when, runWhen, shortNames, wrap };
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  else window.TSLabels = api;
})();
