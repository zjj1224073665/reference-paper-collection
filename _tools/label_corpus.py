#!/usr/bin/env python3
"""Label every corpus unit with a rhetorical function (see functions.md) using Claude.

Usage (run with _tools/.venv/bin/python):
  label_corpus.py estimate                       # count units still unlabeled, estimate cost
  label_corpus.py pilot  --model M [--n 300]     # label a random sample synchronously, print it
  label_corpus.py submit --model M               # send all unlabeled units as Message Batches
  label_corpus.py collect                        # fetch finished batches into the labels table
  label_corpus.py status                         # show batch progress

Credentials: ANTHROPIC_API_KEY, or a profile from `ant auth login`.
"""
import argparse, json, os, random, re, sqlite3, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
DB = os.path.join(ROOT, '_index', 'corpus.db')
STATE = os.path.join(ROOT, '_index', 'batches.json')
FUNCS = open(os.path.join(HERE, 'functions.md')).read()
LABELS = set(re.findall(r'^- ([A-Z_]+):', FUNCS, re.M))
CHUNK = 60            # units per request
PRICES = {            # $ per 1M tokens (input, output), standard API; batches are half
    'claude-haiku-5-5': (0.10, 0.50),
    'claude-sonnet-5-5': (2.00, 10.00),
    'claude-opus-5-5': (4.00, 20.00),
}

SYSTEM = f"""You label the rhetorical function of units from academic papers.
Each unit is one sentence, a figure/table caption, an algorithm listing, or a displayed equation.
Use the section name and, for equations, the sentences around them.

{FUNCS}

Output exactly one line per unit, in the order given, formatted as
<uid> <LABEL>
with nothing else: no explanations, no blank lines. Use only labels from the lists above.
Display equations get an EQ_ label; every other unit gets a sentence label."""


def db():
    c = sqlite3.connect(DB)
    c.execute('CREATE TABLE IF NOT EXISTS labels(uid INTEGER PRIMARY KEY, label TEXT, model TEXT)')
    return c


def unlabeled(c):
    return c.execute('''SELECT u.uid, u.paper, u.kind, u.section, u.subsection, u.text, u.prev_text, u.next_text
                        FROM units u LEFT JOIN labels l ON l.uid = u.uid
                        WHERE l.uid IS NULL ORDER BY u.paper, u.pos''').fetchall()


def fmt(row):
    uid, paper, kind, sec, sub, text, prev_t, next_t = row
    where = sec + (f' > {sub}' if sub else '')
    clip = lambda s, n: (s[:n] + ' ...') if s and len(s) > n else (s or '')
    if kind == 'equation':
        return (f'[{uid}] ({where} | equation)\n  before: {clip(prev_t, 250)}\n'
                f'  equation: {clip(text, 700)}\n  after: {clip(next_t, 250)}')
    return f'[{uid}] ({where} | {kind}) {clip(text, 900)}'


def chunks(rows):
    for i in range(0, len(rows), CHUNK):
        yield rows[i:i + CHUNK]


def params(model, group):
    return {
        'model': model,
        'max_tokens': 8000,
        'output_config': {'effort': 'low'},
        'system': [{'type': 'text', 'text': SYSTEM, 'cache_control': {'type': 'ephemeral'}}],
        'messages': [{'role': 'user', 'content': '\n'.join(fmt(r) for r in group)}],
    }


def parse(text, group):
    want = {r[0] for r in group}
    out = {}
    for line in text.splitlines():
        m = re.match(r'\s*\[?(\d+)\]?\s+([A-Z_]+)\s*$', line)
        if m and int(m.group(1)) in want and m.group(2) in LABELS:
            out[int(m.group(1))] = m.group(2)
    return out


def text_of(msg):
    return ''.join(b.text for b in msg.content if b.type == 'text')


def cmd_estimate(a):
    c = db()
    rows = unlabeled(c)
    chars = sum(len(fmt(r)) for r in rows)
    n_req = (len(rows) + CHUNK - 1) // CHUNK
    tin = chars / 3.6 + n_req * len(SYSTEM) / 3.6
    tout = len(rows) * 9 + n_req * 600          # labels + a little low-effort thinking
    print(f'units to label: {len(rows):,}   requests: {n_req:,}')
    print(f'~input tokens: {tin/1e6:.1f}M   ~output tokens: {tout/1e6:.1f}M')
    for m, (pi, po) in PRICES.items():
        std = tin / 1e6 * pi + tout / 1e6 * po
        print(f'  {m:20s} batch ≈ ${std/2:,.2f}   (standard ≈ ${std:,.2f})')


def cmd_pilot(a):
    import anthropic
    client = anthropic.Anthropic()
    c = db()
    rows = unlabeled(c)
    random.seed(0)
    sample = sorted(random.sample(rows, min(a.n, len(rows))), key=lambda r: r[0])
    got = {}
    for g in chunks(sample):
        msg = client.messages.create(**params(a.model, g))
        got.update(parse(text_of(msg), g))
    for r in sample:
        print(f'{got.get(r[0], "??"):24s} {r[2]:9s} {r[3][:22]:22s} | {r[5][:150]}')
    print(f'\nparsed {len(got)}/{len(sample)}')


def cmd_submit(a):
    import anthropic
    from anthropic.types.message_create_params import MessageCreateParamsNonStreaming
    from anthropic.types.messages.batch_create_params import Request
    client = anthropic.Anthropic()
    c = db()
    rows = unlabeled(c)
    groups = list(chunks(rows))
    state = json.load(open(STATE)) if os.path.exists(STATE) else {'batches': []}
    for start in range(0, len(groups), 5000):
        part = groups[start:start + 5000]
        reqs = [Request(custom_id=f'g{start + i}',
                        params=MessageCreateParamsNonStreaming(**params(a.model, g)))
                for i, g in enumerate(part)]
        b = client.messages.batches.create(requests=reqs)
        state['batches'].append({'id': b.id, 'model': a.model, 'collected': False,
                                 'groups': {f'g{start + i}': [r[0] for r in g] for i, g in enumerate(part)}})
        json.dump(state, open(STATE, 'w'))
        print('submitted', b.id, len(reqs), 'requests')


def cmd_status(a):
    import anthropic
    client = anthropic.Anthropic()
    for s in json.load(open(STATE))['batches']:
        b = client.messages.batches.retrieve(s['id'])
        print(s['id'], b.processing_status, b.request_counts, 'collected' if s['collected'] else '')


def cmd_collect(a):
    import anthropic
    client = anthropic.Anthropic()
    c = db()
    state = json.load(open(STATE))
    unit = {r[0]: r for r in c.execute('SELECT uid, paper, kind, section, subsection, text, prev_text, next_text FROM units')}
    for s in state['batches']:
        if s['collected']:
            continue
        b = client.messages.batches.retrieve(s['id'])
        if b.processing_status != 'ended':
            print(s['id'], 'not finished:', b.request_counts); continue
        n = 0
        for res in client.messages.batches.results(s['id']):
            if res.result.type != 'succeeded':
                continue
            group = [unit[u] for u in s['groups'][res.custom_id] if u in unit]
            for uid, lab in parse(text_of(res.result.message), group).items():
                c.execute('INSERT OR REPLACE INTO labels VALUES (?,?,?)', (uid, lab, s['model']))
                n += 1
        c.commit()
        s['collected'] = True
        json.dump(state, open(STATE, 'w'))
        print(s['id'], 'stored', n, 'labels')
    left = len(unlabeled(c))
    print('still unlabeled:', left, '(run submit again to retry them)' if left else '')


if __name__ == '__main__':
    p = argparse.ArgumentParser()
    sp = p.add_subparsers(dest='cmd', required=True)
    sp.add_parser('estimate')
    q = sp.add_parser('pilot'); q.add_argument('--model', required=True); q.add_argument('--n', type=int, default=300)
    q = sp.add_parser('submit'); q.add_argument('--model', required=True)
    sp.add_parser('collect'); sp.add_parser('status')
    a = p.parse_args()
    globals()['cmd_' + a.cmd](a)
