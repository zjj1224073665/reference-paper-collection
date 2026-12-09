#!/usr/bin/env python3
"""Label corpus units with Claude Sonnet through `claude -p` (uses the Claude subscription).

Usage:
  label_cli.py pilot [--n 100]           # one chunk, print labels next to the Qwen labels
  label_cli.py run [--workers 4] [--limit N]
Units already labeled by this script are skipped, so a run can be stopped and resumed.
Sonnet labels replace labels from other models (e.g. the local Qwen pass).
"""
import argparse, json, os, random, re, sqlite3, subprocess, sys, tempfile, time
from concurrent.futures import ThreadPoolExecutor, as_completed

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from label_corpus import SYSTEM, DB, fmt, parse   # noqa: E402

TAG = 'claude-sonnet-cli'
CHUNK = 100
WORKDIR = tempfile.mkdtemp(prefix='label_cli_')       # empty cwd: no project CLAUDE.md
SYS_FILE = os.path.join(WORKDIR, 'system.txt')
open(SYS_FILE, 'w').write(SYSTEM)


def todo(c):
    return c.execute('''SELECT u.uid, u.paper, u.kind, u.section, u.subsection, u.text, u.prev_text, u.next_text
                        FROM units u LEFT JOIN labels l ON l.uid = u.uid
                        WHERE l.model IS NULL OR l.model != ? ORDER BY u.paper, u.pos''', (TAG,)).fetchall()


def ask(group, model):
    prompt = '\n'.join(fmt(r) for r in group)
    cmd = ['claude', '-p', '--model', model, '--effort', 'low',
           '--system-prompt-file', SYS_FILE, '--tools', '', '--strict-mcp-config',
           '--disable-slash-commands', '--no-session-persistence', '--output-format', 'json']
    t0 = time.time()
    p = subprocess.run(cmd, input=prompt, capture_output=True, text=True, cwd=WORKDIR, timeout=900)
    try:
        out = json.loads(p.stdout)
    except json.JSONDecodeError:
        raise RuntimeError(f'claude -p failed ({p.returncode}): {(p.stderr or p.stdout)[:300]}')
    if out.get('is_error'):
        raise RuntimeError(str(out.get('result'))[:300])
    return parse(out.get('result', ''), group), out, time.time() - t0


def cmd_pilot(a):
    c = sqlite3.connect(DB)
    rows = todo(c)
    random.seed(3)
    start = random.randrange(0, len(rows) - a.n)
    group = rows[start:start + a.n]                 # consecutive units, as in a real run
    labs, out, dt = ask(group, a.model)
    qwen = dict(c.execute('SELECT uid, label FROM labels WHERE uid IN (%s)' % ','.join(str(r[0]) for r in group)))
    agree = 0
    for r in group:
        s, q = labs.get(r[0], '??'), qwen.get(r[0], '-')
        agree += s == q
        print(f'{s:24s} {"=" if s == q else q:24s} {r[2][:4]} | {r[5][:110]}')
    u = out.get('usage', {})
    print(f'\n{len(labs)}/{len(group)} parsed in {dt:.0f}s; agreement with Qwen {agree}/{len(group)}')
    print('usage:', {k: u.get(k) for k in ('input_tokens', 'cache_creation_input_tokens',
                                            'cache_read_input_tokens', 'output_tokens')},
          'cost-equivalent $', out.get('total_cost_usd'))


def cmd_run(a):
    c = sqlite3.connect(DB)
    rows = todo(c)
    if a.limit:
        rows = rows[:a.limit]
    groups = [rows[i:i + CHUNK] for i in range(0, len(rows), CHUNK)]
    t0, done, cost = time.time(), 0, 0.0
    with ThreadPoolExecutor(a.workers) as ex:
        futs = {ex.submit(ask, g, a.model): g for g in groups}
        for f in as_completed(futs):
            g = futs[f]
            try:
                labs, out, _ = f.result()
            except Exception as e:
                msg = str(e)
                print('error:', msg, flush=True)
                if re.search(r'usage limit|limit reached|rate limit|quota', msg, re.I):
                    print('usage limit hit: stopping; rerun later to continue', flush=True)
                    ex.shutdown(wait=False, cancel_futures=True)
                    break
                continue
            c.executemany('INSERT OR REPLACE INTO labels VALUES (?,?,?)', [(u, l, TAG) for u, l in labs.items()])
            c.commit()
            done += len(labs); cost += out.get('total_cost_usd') or 0
            rate = done / (time.time() - t0)
            print(f'{done:,}/{len(rows):,} labeled, {rate:.1f} units/s, ~{(len(rows) - done) / rate / 3600:.1f} h left, '
                  f'API-equivalent ${cost:.2f}', flush=True)
    print('finished', done)


if __name__ == '__main__':
    p = argparse.ArgumentParser()
    sp = p.add_subparsers(dest='cmd', required=True)
    q = sp.add_parser('pilot'); q.add_argument('--n', type=int, default=100); q.add_argument('--model', default='sonnet')
    q = sp.add_parser('run'); q.add_argument('--workers', type=int, default=4); q.add_argument('--limit', type=int, default=0)
    q.add_argument('--model', default='sonnet')
    a = p.parse_args()
    globals()['cmd_' + a.cmd](a)
