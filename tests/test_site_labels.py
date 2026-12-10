"""Run and model labels on the report site (site/labels.js), checked with Node."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

LABELS = Path(__file__).resolve().parents[1] / 'site' / 'labels.js'
NODE = shutil.which('node')

pytestmark = pytest.mark.skipif(NODE is None, reason='Node.js is not installed')


def run_js(body: str):
    script = f'const L = require({json.dumps(str(LABELS))});\nconsole.log(JSON.stringify((() => {{ {body} }})()));'
    out = subprocess.run([NODE, '-e', script], capture_output=True, text=True, encoding='utf-8', check=True)
    # Normalize the narrow no-break space newer ICU versions put before AM/PM.
    return json.loads(out.stdout.replace('\u202f', ' '))


def test_times_without_offset_are_read_as_utc():
    # Exported created_at values are UTC with no offset; 08:32 UTC is 2:32 AM in Chicago.
    assert run_js("return L.when('2026-12-03T08:32:49.363313', 'en-US', 'America/Chicago');") \
        == 'Dec 3, 2026, 2:32 AM'
    assert run_js("return L.when('2026-12-03T08:32:49+00:00', 'en-US', 'America/Chicago');") \
        == 'Dec 3, 2026, 2:32 AM'


def test_runs_with_one_name_are_told_apart_by_start_time():
    when = run_js("""
        const runs = [
          {run_id: 'eecc71b9-e1b1', benchmark_name: 'Free models vs frontier', created_at: '2026-12-03T08:32:49'},
          {run_id: 'e19bc8fd-7d6b', benchmark_name: 'Free models vs frontier', created_at: '2026-12-03T08:30:46'},
          {run_id: 'aaaaaaaa-1111', benchmark_name: 'Free models vs frontier', created_at: '2026-12-03T08:30:10'},
        ];
        return Object.fromEntries(L.runWhen(runs, 'en-US', 'UTC'));
    """)
    assert when['eecc71b9-e1b1'] == 'Dec 3, 2026, 8:32 AM'
    # Same name and same minute: the short id keeps them apart.
    assert when['e19bc8fd-7d6b'] == 'Dec 3, 2026, 8:30 AM · e19bc8fd'
    assert when['aaaaaaaa-1111'] == 'Dec 3, 2026, 8:30 AM · aaaaaaaa'


def test_chart_labels_use_short_model_names():
    names = run_js("""
        const catalog = [
          {model_id: 'nvidia/nemotron-3-ultra-550b-a55b:free', model_family: 'NVIDIA: Nemotron 3 Ultra (free)'},
          {model_id: 'google/gemma-4-31b-it:free', model_family: 'Google: Gemma 4 31B (free)'},
          {model_id: 'acme/twin-a:free', model_family: 'Acme: Twin (free)'},
          {model_id: 'acme/twin-b:free', model_family: 'Acme: Twin (free)'},
          {model_id: 'vendor-a/model', model_family: 'A: Model'},
          {model_id: 'vendor-b/model', model_family: 'B: Model'},
        ];
        const ids = [...catalog.map((m) => m.model_id), 'vendor/not-in-catalog:free'];
        return Object.fromEntries(L.shortNames(ids, catalog));
    """)
    assert names == {
        'nvidia/nemotron-3-ultra-550b-a55b:free': 'Nemotron 3 Ultra',
        'google/gemma-4-31b-it:free': 'Gemma 4 31B',
        'acme/twin-a:free': 'twin-a',  # same catalog name: fall back to the id
        'acme/twin-b:free': 'twin-b',
        'vendor-a/model': 'vendor-a/model',  # shortened ids clash too: keep the full id
        'vendor-b/model': 'vendor-b/model',
        'vendor/not-in-catalog:free': 'not-in-catalog',
    }


def test_long_labels_wrap_at_spaces():
    assert run_js("return L.wrap('Nemotron 3.5 Lightning');") == 'Nemotron 3.5<br>Lightning'
    assert run_js("return L.wrap('Gemma 4 31B');") == 'Gemma 4 31B'


def test_tick_lines_fit_each_category():
    # A desktop chart card: about 245px of plot for four models at 12px. "Nemotron 3.5" on one line ran into
    # its neighbours there; lines of nine characters leave a gap.
    assert run_js("return L.wrapWidth(245, 4, 12);") == 9
    assert run_js("return L.wrap('Nemotron 3.5 Lightning', L.wrapWidth(245, 4, 12));") == 'Nemotron<br>3.5<br>Lightning'
    assert run_js("return L.wrap('Gemma 4 31B', L.wrapWidth(245, 4, 12));") == 'Gemma 4<br>31B'
    # More room per model allows longer lines; very little room never goes below six characters.
    assert run_js("return L.wrapWidth(360, 4, 11);") == 14
    assert run_js("return L.wrapWidth(100, 10, 12);") == 6
