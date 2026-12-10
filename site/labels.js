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
  // falling back to the id without provider and tag, and to the full id while labels still clash.
  function shortNames(ids, catalog = []) {
    const family = new Map(catalog.map((m) => [m.model_id, m.model_family]));
    const name = (id) => {
      const f = family.get(id);
      const clean = f && f.replace(/^[^:]*:\s*/, '').replace(/\s*\((free|beta|preview)\)$/i, '').trim();
      return clean || idShort(id);
    };
    // Each pass only touches labels that still clash: catalog name, then id without provider and tag, then full id.
    const steps = [name, idShort, String];
    const labels = ids.map(steps[0]);
    for (const step of steps.slice(1)) {
      const clash = labels.map((l) => labels.filter((x) => x === l).length > 1);
      clash.forEach((c, i) => { if (c) labels[i] = step(ids[i]); });
    }
    return new Map(ids.map((id, i) => [id, labels[i]]));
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

  // Longest tick line, in characters, that fits one of `count` categories on an axis `plotPx` wide: a character
  // is about half an em, and a tenth of each slot stays free as a gap between neighbours. Never below 6.
  const wrapWidth = (plotPx, count, fontPx) =>
    Math.max(6, Math.floor(((plotPx / Math.max(count, 1)) * 0.9) / (fontPx * 0.5)));

  const api = { parseTime, when, runWhen, shortNames, wrap, wrapWidth };
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  else window.TSLabels = api;
})();
