#!/usr/bin/env python3
"""Label corpus units with the local Qwen4 server (OpenAI-compatible llama.cpp on sydney-5090).

Usage (python3 -I is fine; no extra packages):
  label_local.py pilot [--n 120]        # label a random sample and print it, with timing
  label_local.py run [--limit N]        # label every unlabeled unit; safe to stop and resume
Prompt and label set are shared with label_corpus.py (functions.md).
Output is constrained by a JSON schema, so every label is valid and the count matches.
"""
import argparse, json, os, random, sqlite3, sys, time, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from label_corpus import SYSTEM, LABELS, DB, fmt, unlabeled, db   # noqa: E402

URL = os.environ.get('QWEN_URL', 'http://sydney-5090.tail6258e5.ts.net:30000') + '/v1/chat/completions'
MODEL_TAG = 'qwen4-35b-a3b-q4km'
CHUNK = 40
LAB_LIST = sorted(LABELS)
EQ_LABS = [l for l in LAB_LIST if l.startswith('EQ_')]
SENT_LABS = [l for l in LAB_LIST if not l.startswith('EQ_')]


def ask(group):
    keys = [f'u{r[0]}' for r in group]
    user = ('\n'.join(fmt(r) for r in group) +
            f'\n\nReturn a JSON object that maps each unit id (u followed by the number in brackets) '
            f'to its label, for all {len(group)} units in the order given.')
    schema = {'type': 'object', 'additionalProperties': False, 'required': keys,
              'properties': {k: {'type': 'string', 'enum': EQ_LABS if r[2] == 'equation' else SENT_LABS}
                             for k, r in zip(keys, group)}}
    body = {
        'model': 'qwen4', 'temperature': 0, 'max_tokens': 40 * len(group) + 50,
        'messages': [{'role': 'system', 'content': SYSTEM.replace(
            'Output exactly one line per unit, in the order given, formatted as\n<uid> <LABEL>\n'
            'with nothing else: no explanations, no blank lines.', 'Answer in the JSON format requested.')},
                     {'role': 'user', 'content': user}],
        'response_format': {'type': 'json_schema', 'json_schema': {'name': 'labels', 'schema': schema, 'strict': True}},
        'chat_template_kwargs': {'enable_thinking': False},
        'cache_prompt': True,
    }
    req = urllib.request.Request(URL, data=json.dumps(body).encode(), headers={'Content-Type': 'application/json'})
    resp = json.load(urllib.request.urlopen(req, timeout=600))
    got = json.loads(resp['choices'][0]['message']['content'])
    labs = [got[k] for k in keys]
    return labs, resp.get('usage', {}), resp.get('timings', {})


def cmd_pilot(a):
    c = db()
    rows = unlabeled(c)
    random.seed(1)
    sample = sorted(random.sample(rows, min(a.n, len(rows))), key=lambda r: r[0])
    t0 = time.time()
    out = []
    for i in range(0, len(sample), CHUNK):
        g = sample[i:i + CHUNK]
        labs, usage, timing = ask(g)
        out += list(zip(g, labs))
        print(f'chunk {i // CHUNK}: {usage} prompt {timing.get("prompt_per_second", 0):.0f} tok/s, '
              f'gen {timing.get("predicted_per_second", 0):.0f} tok/s', file=sys.stderr)
    dt = time.time() - t0
    for r, lab in out:
        print(f'{lab:24s} {r[2]:8s} {r[3][:20]:20s} | {r[5][:140]}')
    print(f'\n{len(out)} units in {dt:.1f}s -> {dt / len(out):.3f}s/unit; '
          f'{len(rows):,} unlabeled -> ~{dt / len(out) * len(rows) / 3600:.1f} h')


def cmd_run(a):
    c = db()
    c.execute('PRAGMA busy_timeout = 60000')
    rows = unlabeled(c)
    if a.limit:
        rows = rows[:a.limit]
    t0, done = time.time(), 0
    for i in range(0, len(rows), CHUNK):
        g = rows[i:i + CHUNK]
        for attempt in range(3):
            try:
                labs, _, _ = ask(g)
                break
            except Exception as e:
                print('retry', attempt, e, file=sys.stderr, flush=True)
                time.sleep(10 * (attempt + 1))
        else:
            continue
        c.executemany('INSERT OR IGNORE INTO labels VALUES (?,?,?)',   # never overwrite AGY labels
                     
                      [(r[0], lab, MODEL_TAG) for r, lab in zip(g, labs)])
        c.commit()
        done += len(g)
        if (i // CHUNK) % 25 == 0:
            rate = done / (time.time() - t0)
            print(f'{done:,}/{len(rows):,} labeled, {rate:.1f} units/s, '
                  f'~{(len(rows) - done) / rate / 3600:.1f} h left', flush=True)
    print('finished', done)


if __name__ == '__main__':
    p = argparse.ArgumentParser()
    sp = p.add_subparsers(dest='cmd', required=True)
    q = sp.add_parser('pilot'); q.add_argument('--n', type=int, default=120)
    q = sp.add_parser('run'); q.add_argument('--limit', type=int, default=0)
    a = p.parse_args()
    globals()['cmd_' + a.cmd](a)
