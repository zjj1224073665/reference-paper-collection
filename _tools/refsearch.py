#!/usr/bin/env python3
"""Find sentences and equations in the reference corpus to imitate.

Run with _tools/.venv/bin/python (or the `refsearch` wrapper next to this file).

  refsearch query "draft sentence" [-f LABEL[,LABEL]] [-s SECTION] [-k 10]
                  [--kind sentence|equation|caption] [--venue nature|ieee|TAG] [--kw "fts words"]
  refsearch ctx UID [-n 3]          # the unit with n units before and after it
  refsearch labels                  # list labels with counts
  refsearch index                   # (re)compute embeddings for all units

SECTION is one of: abstract intro related method experiment discussion appendix.
LABEL comes from functions.md (e.g. FIGURE_TABLE_POINTER, EQ_REWARD).
--kw uses SQLite FTS5 syntax, e.g. --kw '"reward shaping" OR potential'.
Without a query string, --kw or the filters alone list matching units.
"""
import argparse, hashlib, os, re, sqlite3, sys
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
DB = os.path.join(ROOT, '_index', 'corpus.db')
EMB = os.path.join(ROOT, '_index', 'emb.npy')
EMB_IDS = os.path.join(ROOT, '_index', 'emb_uids.npy')
EMB_KEYS = os.path.join(ROOT, '_index', 'emb_keys.npy')
MODEL = os.path.join(HERE, 'models', 'bge-base-en-v1.5')   # local copy of BAAI/bge-base-en-v1.5

BUCKETS = [
    ('abstract', r'^abstract'),
    ('appendix', r'^appendix|supplementary'),
    ('related', r'related|literature|prior work|previous work|state of the art'),
    ('discussion', r'discussion|conclu|summary|future|limitation|outlook|remarks'),
    ('experiment', r'experiment|result|evaluat|simulat|case stud|numerical|empirical|performance|benchmark|comparison|ablation'),
    ('method', r'method|approach|model|framework|formulat|problem|prelimin|algorithm|design|propos|theor|analysis|architecture|learning|optimi|definition|setting|system|background'),
    ('intro', r'introduction|motivation|^main$|^front$|overview'),
]


def bucket(sec):
    s = (sec or '').lower()
    for name, pat in BUCKETS:
        if re.search(pat, s):
            return name
    return 'other'


def connect():
    c = sqlite3.connect(DB)
    c.create_function('bucket', 1, bucket)
    c.execute('CREATE TABLE IF NOT EXISTS labels(uid INTEGER PRIMARY KEY, label TEXT, model TEXT)')
    return c


def load_model():
    os.environ.setdefault('TOKENIZERS_PARALLELISM', 'false')
    os.environ.setdefault('HF_HUB_OFFLINE', '1')
    from sentence_transformers import SentenceTransformer
    import torch
    dev = 'mps' if torch.backends.mps.is_available() else 'cpu'
    return SentenceTransformer(MODEL, device=dev)


def embed_text(kind, text, prev_t, next_t):
    if kind == 'equation':
        return f'{prev_t or ""} {text} {next_t or ""}'[:1500]
    return text[:1500]


def cmd_index(a):
    c = connect()
    rows = c.execute('SELECT uid, kind, text, prev_text, next_text FROM units ORDER BY uid').fetchall()
    texts = [embed_text(*r[1:]) for r in rows]
    # reuse vectors of texts embedded before (uids change on every rebuild)
    cache = {}
    if os.path.exists(EMB) and os.path.exists(EMB_KEYS):
        old_vec = np.load(EMB)
        for key, v in zip(np.load(EMB_KEYS, allow_pickle=True), old_vec):
            cache[key] = v
    keys = np.array([hashlib.sha1(t.encode()).hexdigest() for t in texts], dtype=object)
    vec = np.zeros((len(texts), 768), dtype=np.float16)
    todo = [i for i, k in enumerate(keys) if k not in cache]
    for i, k in enumerate(keys):
        if k in cache:
            vec[i] = cache[k]
    print(f'{len(texts) - len(todo)} cached, {len(todo)} to embed')
    if todo:
        m = load_model()
        vec[todo] = m.encode([texts[i] for i in todo], batch_size=128, normalize_embeddings=True,
                             show_progress_bar=True, convert_to_numpy=True).astype(np.float16)
    np.save(EMB, vec)
    np.save(EMB_KEYS, keys)
    np.save(EMB_IDS, np.array([r[0] for r in rows], dtype=np.int64))
    print('embedded', len(rows))


def short_venue(venue, hint, pid):
    if venue:
        return venue
    if hint:
        words = re.sub(r'(?i)ieee transactions on', '', hint).split()
        return 'IEEE-T ' + ''.join(w[0].upper() for w in words if w[0].isalpha())[:6]
    return pid


def show(c, rows, scores=None):
    for i, r in enumerate(rows):
        uid, pid, kind, sec, text, prev_t, next_t, label, venue, hint, title = r
        sc = f'{scores[i]:.3f} ' if scores is not None else ''
        print(f'--- [{uid}] {sc}{label or "-"} | {kind} | {short_venue(venue, hint, pid)} | {pid} | §{sec[:40]}')
        print(f'    {title[:90]}')
        if kind == 'equation':
            print(f'    before: {prev_t}')
            print(f'    EQ:     {text}')
            print(f'    after:  {next_t}')
        else:
            print(f'    {text}')


BASE_SQL = '''SELECT u.uid, u.paper, u.kind, u.section, u.text, u.prev_text, u.next_text,
                     l.label, p.venue, p.venue_hint, p.title
              FROM units u JOIN papers p ON p.id = u.paper LEFT JOIN labels l ON l.uid = u.uid'''


def cmd_query(a):
    c = connect()
    where, args = [], []
    if a.func:
        labs = [x.strip().upper() for x in a.func.split(',')]
        where.append('l.label IN (%s)' % ','.join('?' * len(labs))); args += labs
    if a.section:
        where.append('bucket(u.section) = ?'); args.append(a.section)
    if a.kind:
        where.append('u.kind = ?'); args.append(a.kind)
    if a.venue:
        v = a.venue.lower()
        if v == 'nature':
            where.append("(p.venue LIKE 'Nat%' OR p.venue LIKE 'npj%')")
        elif v == 'ieee':
            where.append("(p.venue GLOB 'T[A-Z]*' OR p.venue_hint LIKE '%IEEE%')")
        else:
            where.append('p.venue LIKE ?'); args.append(a.venue + '%')
    if a.kw:
        where.append('u.uid IN (SELECT rowid FROM units_fts WHERE units_fts MATCH ?)'); args.append(a.kw)
    sql = BASE_SQL + (' WHERE ' + ' AND '.join(where) if where else '')
    rows = c.execute(sql, args).fetchall()
    if not rows:
        print('no units match the filters'); return
    if not a.query:
        show(c, rows[:a.k]); print(f'\n{len(rows)} matching units'); return
    if not os.path.exists(EMB):
        sys.exit('no embeddings yet: run `refsearch index` first')
    ids = np.load(EMB_IDS)
    vec = np.load(EMB, mmap_mode='r')
    pos = np.searchsorted(ids, np.array([r[0] for r in rows]))
    ok = (pos < len(ids)) & (ids[np.minimum(pos, len(ids) - 1)] == np.array([r[0] for r in rows]))
    rows = [r for r, o in zip(rows, ok) if o]; pos = pos[ok]
    q = load_model().encode([a.query], normalize_embeddings=True)[0].astype(np.float32)
    sims = np.asarray(vec[pos], dtype=np.float32) @ q
    order = np.argsort(-sims)
    # at most a.per_paper hits from the same paper, so one paper does not crowd the list
    picked, seen = [], {}
    for j in order:
        p = rows[j][1]
        if seen.get(p, 0) >= a.per_paper:
            continue
        seen[p] = seen.get(p, 0) + 1
        picked.append(j)
        if len(picked) >= a.k:
            break
    show(c, [rows[j] for j in picked], [float(sims[j]) for j in picked])
    print(f'\n{len(rows)} candidate units after filters')


def cmd_ctx(a):
    c = connect()
    paper, pos = c.execute('SELECT paper, pos FROM units WHERE uid=?', (a.uid,)).fetchone()
    rows = c.execute(BASE_SQL + ' WHERE u.paper=? AND u.pos BETWEEN ? AND ? ORDER BY u.pos',
                     (paper, pos - a.n, pos + a.n)).fetchall()
    for r in rows:
        mark = '>>' if r[0] == a.uid else '  '
        body = r[4] if r[2] != 'equation' else 'EQ: ' + r[4]
        print(f'{mark} [{r[0]}] {r[7] or "-"}: {body}')
    t = c.execute('SELECT title, venue, venue_hint, txt_file FROM papers WHERE id=?', (paper,)).fetchone()
    print(f'\nsource: {paper} | {t[1] or t[2]} | {t[0]} | {t[3]}')


def cmd_labels(a):
    c = connect()
    for lab, n in c.execute('SELECT label, count(*) FROM labels GROUP BY label ORDER BY 2 DESC'):
        print(f'{n:8d}  {lab}')
    print(c.execute('SELECT count(*) FROM units').fetchone()[0], 'units in total')


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sp = p.add_subparsers(dest='cmd', required=True)
    q = sp.add_parser('query')
    q.add_argument('query', nargs='?', default='')
    q.add_argument('-f', '--func'); q.add_argument('-s', '--section')
    q.add_argument('--kind'); q.add_argument('--venue'); q.add_argument('--kw')
    q.add_argument('-k', type=int, default=10); q.add_argument('--per-paper', type=int, default=2)
    x = sp.add_parser('ctx'); x.add_argument('uid', type=int); x.add_argument('-n', type=int, default=3)
    sp.add_parser('labels'); sp.add_parser('index')
    a = p.parse_args()
    globals()['cmd_' + a.cmd](a)
