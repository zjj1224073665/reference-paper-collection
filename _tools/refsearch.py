#!/usr/bin/env python3
"""Find sentences and equations in the reference corpus to imitate.

Run with _tools/.venv/bin/python (or the `refsearch` wrapper next to this file).

  refsearch query "draft sentence" ["another draft" ...] [-f LABEL[,LABEL]] [-s SECTION] [-k 10]
                  [--kind sentence|equation|caption] [--venue nature|ieee|TAG] [--kw "fts words"]
  refsearch query - [filters]       # read one query per line from stdin
  refsearch ctx UID [-n 3]          # the unit with n units before and after it
  refsearch labels                  # list labels with counts
  refsearch index                   # (re)compute embeddings for all units
  refsearch status | stop           # the background server (see below)

SECTION is one of: abstract intro related method experiment discussion appendix.
LABEL comes from functions.md (e.g. FIGURE_TABLE_POINTER, EQ_REWARD).
--kw uses SQLite FTS5 syntax, e.g. --kw '"reward shaping" OR potential'.
Without a query string, --kw or the filters alone list matching units.
Several query strings share the filters; each gets its own top-k listing.

query, ctx and labels go through a background server that keeps the embedding
model and vectors in memory (about 350-450 MB, CPU only; at most 200 queries per call). The first call starts it
(about 10 s); later calls take about 0.1 s. It exits after 30 idle minutes
(REFSEARCH_IDLE, in seconds) and reloads the vectors when `index` rewrites them.
If the server cannot be reached (for example inside a sandbox), the command runs
in this process instead. REFSEARCH_DIRECT=1 always runs in this process.
"""
import argparse, errno, hashlib, json, os, re, socket, sqlite3, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
DB = os.path.join(ROOT, '_index', 'corpus.db')
EMB = os.path.join(ROOT, '_index', 'emb.npy')
EMB_IDS = os.path.join(ROOT, '_index', 'emb_uids.npy')
EMB_KEYS = os.path.join(ROOT, '_index', 'emb_keys.npy')
MODEL = os.path.join(HERE, 'models', 'bge-base-en-v1.5')   # local copy of BAAI/bge-base-en-v1.5

# One server per corpus checkout; the file names carry a hash of its path.
RUN_DIR = os.path.join(os.path.expanduser('~'), '.cache', 'refsearch')
_TAG = hashlib.sha1(ROOT.encode()).hexdigest()[:10]
SOCK = os.path.join(RUN_DIR, f'{_TAG}.sock')
PIDFILE = os.path.join(RUN_DIR, f'{_TAG}.pid')
LOCKFILE = os.path.join(RUN_DIR, f'{_TAG}.lock')
LOGFILE = os.path.join(RUN_DIR, f'{_TAG}.log')
SERVED = {'query', 'ctx', 'labels'}
START_TIMEOUT = 60       # seconds to wait for a new server to load
REPLY_TIMEOUT = 90       # seconds to wait for one answer (agents' tool calls time out at ~120 s)
CHUNK = 32768            # candidate vectors converted to float32 at a time
QGROUP = 16              # queries scored together, so memory stays small for large batches
MAX_QUERIES = 200        # per call; a huge batch would hold the server lock for minutes
CODE_STAMP = os.stat(os.path.abspath(__file__)).st_mtime_ns   # a server restarts when this file changes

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


# ---------------------------------------------------------------- model and vectors

_models = {}
_emb = {'stamp': None, 'ids': None, 'vec': None}


def load_model(device='cpu'):
    """device 'cpu' for queries, so server and in-process runs give identical scores;
    'auto' (mps when available) for embedding the whole corpus in `index`."""
    if device not in _models:
        os.environ.setdefault('TOKENIZERS_PARALLELISM', 'false')
        os.environ.setdefault('HF_HUB_OFFLINE', '1')
        from sentence_transformers import SentenceTransformer
        import torch
        dev = device
        if device == 'auto':
            dev = 'mps' if torch.backends.mps.is_available() else 'cpu'
        _models[device] = SentenceTransformer(MODEL, device=dev)
    return _models[device]


def _stamp():
    return tuple((os.stat(p).st_mtime_ns, os.stat(p).st_size) for p in (EMB, EMB_IDS))


def load_emb():
    """uids and vectors, read again whenever `index` has rewritten the files."""
    import numpy as np
    stamp = _stamp()
    if stamp != _emb['stamp']:
        # memory-mapped: file-backed pages the OS can drop under memory pressure
        ids, vec = np.load(EMB_IDS), np.load(EMB, mmap_mode='r')
        if len(ids) != len(vec) or stamp != _stamp():
            sys.exit('embedding files are being rewritten; try again in a moment')
        _emb.update(stamp=stamp, ids=ids, vec=vec)
    return _emb['ids'], _emb['vec']


def embed_text(kind, text, prev_t, next_t):
    if kind == 'equation':
        return f'{prev_t or ""} {text} {next_t or ""}'[:1500]
    return text[:1500]


def cmd_index(a):
    import numpy as np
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
        m = load_model('auto')
        vec[todo] = m.encode([texts[i] for i in todo], batch_size=128, normalize_embeddings=True,
                             show_progress_bar=True, convert_to_numpy=True).astype(np.float16)
    # write under temporary names, then rename, so a running server never reads half a file
    for path, arr in ((EMB_KEYS, keys), (EMB, vec),
                      (EMB_IDS, np.array([r[0] for r in rows], dtype=np.int64))):
        tmp = path[:-len('.npy')] + '.tmp.npy'
        np.save(tmp, arr)
        os.replace(tmp, path)
    print('embedded', len(rows))


# ---------------------------------------------------------------- commands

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
        print(f'--- [{uid}] {sc}{label or "-"} | {kind} | {short_venue(venue, hint, pid)} | {pid} | §{(sec or "")[:40]}')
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


def query_strings(a):
    out = []
    for q in a.query:
        if q == '-':
            out += [line.strip() for line in (a.stdin or '').splitlines() if line.strip()]
        elif q.strip():
            out.append(q)
    return out


def cmd_query(a):
    import numpy as np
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
    try:
        rows = c.execute(sql, args).fetchall()
    except sqlite3.OperationalError as e:
        hint = '; check the --kw expression (SQLite FTS5 syntax)' if a.kw and 'locked' not in str(e) else ''
        sys.exit(f'query failed: {e}{hint}')
    if not rows:
        print('no units match the filters'); return
    queries = query_strings(a)
    if not queries:
        if '-' in a.query:
            sys.exit('no queries on stdin')
        show(c, rows[:a.k]); print(f'\n{len(rows)} matching units'); return
    if len(queries) > MAX_QUERIES:
        sys.exit(f'{len(queries)} queries in one call; at most {MAX_QUERIES}, split the batch')
    if not os.path.exists(EMB):
        sys.exit('no embeddings yet: run `refsearch index` first')
    ids, vec = load_emb()
    uids = np.array([r[0] for r in rows], dtype=np.int64)
    pos = np.searchsorted(ids, uids)
    ok = (pos < len(ids)) & (ids[np.minimum(pos, len(ids) - 1)] == uids)
    rows = [r for r, o in zip(rows, ok) if o]; pos = pos[ok]
    model = load_model()
    for g in range(0, len(queries), QGROUP):
        group = queries[g:g + QGROUP]
        qv = model.encode(group, normalize_embeddings=True).astype(np.float32)
        # similarities in chunks, so at most CHUNK vectors exist as float32 at once
        sims_g = np.empty((len(pos), len(group)), dtype=np.float32)
        for s in range(0, len(pos), CHUNK):
            sims_g[s:s + CHUNK] = vec[pos[s:s + CHUNK]].astype(np.float32) @ qv.T
        for gi, text in enumerate(group):
            show_ranked(c, a, rows, sims_g[:, gi], g + gi, len(queries), text)
    print(f'\n{len(rows)} candidate units after filters')


def show_ranked(c, a, rows, sims, qi, nq, text):
    import numpy as np
    if nq > 1:
        print(f'\n=== query {qi + 1}/{nq}: {text}')
    order = np.argsort(-sims, kind='stable')   # equal scores keep corpus order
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


def cmd_ctx(a):
    c = connect()
    hit = c.execute('SELECT paper, pos FROM units WHERE uid=?', (a.uid,)).fetchone()
    if not hit:
        sys.exit(f'no unit with uid {a.uid}')
    paper, pos = hit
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


def parser():
    p = argparse.ArgumentParser(prog='refsearch', description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    sp = p.add_subparsers(dest='cmd', required=True)
    q = sp.add_parser('query')
    q.add_argument('query', nargs='*', default=[])
    q.add_argument('-f', '--func'); q.add_argument('-s', '--section')
    q.add_argument('--kind'); q.add_argument('--venue'); q.add_argument('--kw')
    q.add_argument('-k', type=int, default=10); q.add_argument('--per-paper', type=int, default=2)
    x = sp.add_parser('ctx'); x.add_argument('uid', type=int); x.add_argument('-n', type=int, default=3)
    for name in ('labels', 'index', 'serve', 'status', 'stop'):
        sp.add_parser(name)
    return p


def run(argv, stdin_text=None):
    a = parser().parse_args(argv)
    a.stdin = stdin_text
    globals()['cmd_' + a.cmd](a)


# ---------------------------------------------------------------- server

def _rss_mb(pid):
    import subprocess
    try:
        return int(subprocess.check_output(['ps', '-o', 'rss=', '-p', str(pid)])) // 1024
    except Exception:
        return None


def _unlink_if(path, inode):
    try:
        if os.stat(path).st_ino == inode:
            os.unlink(path)
    except OSError:
        pass


def cmd_serve(a):
    """Run the server in the foreground (the client starts it in the background)."""
    import contextlib, io, signal, socketserver, threading, traceback
    idle = max(60.0, float(os.environ.get('REFSEARCH_IDLE', 1800)))
    os.makedirs(RUN_DIR, mode=0o700, exist_ok=True)
    if _ping() is not None:
        print('a server is already running'); return
    load_model().encode(['warm up'])
    if os.path.exists(EMB):
        load_emb()
    lock = threading.Lock()
    state = {'last': time.time(), 'start': time.time(), 'served': 0, 'active': 0}
    counter = threading.Lock()

    class Handler(socketserver.StreamRequestHandler):
        def handle(self):
            with counter:
                state['active'] += 1
            try:
                self._handle()
            finally:
                with counter:
                    state['active'] -= 1
                    state['last'] = time.time()

        def _handle(self):
            try:
                req = json.loads(self.rfile.readline() or b'{}')
            except ValueError:
                return
            op = req.get('op')
            out, err, code = io.StringIO(), io.StringIO(), 0
            if req.get('code') not in (None, CODE_STAMP):
                # refsearch.py changed since this server started: step aside for a new one
                code = 'stale'
                _unlink_if(SOCK, inode)
                threading.Thread(target=srv.shutdown, daemon=True).start()
            elif op == 'ping':
                out.write('pong')
            elif op == 'status':
                out.write(f'pid {os.getpid()}, {_rss_mb(os.getpid())} MB resident '
                          f'(includes memory-mapped model and vector files), '
                          f'up {int(time.time() - state["start"])} s, '
                          f'idle {int(time.time() - state["last"])} s of {int(idle)} s, '
                          f'{state["served"]} requests served\nsocket {SOCK}\n')
            elif op == 'stop':
                out.write('stopping\n')
                _unlink_if(SOCK, inode)
                threading.Thread(target=srv.shutdown, daemon=True).start()
            elif op == 'run' and (req.get('argv') or [None])[0] in SERVED:
                with lock:
                    cols = os.environ.get('COLUMNS')
                    if req.get('columns'):
                        os.environ['COLUMNS'] = str(req['columns'])
                    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                        try:
                            run(req['argv'], req.get('stdin'))
                        except SystemExit as e:
                            if isinstance(e.code, str):
                                print(e.code, file=sys.stderr); code = 1
                            else:
                                code = e.code or 0
                        except Exception:
                            traceback.print_exc(); code = 1
                    if cols is None:
                        os.environ.pop('COLUMNS', None)
                    else:
                        os.environ['COLUMNS'] = cols
                    state['served'] += 1
            else:
                err.write('unknown request\n'); code = 2
            try:
                self.wfile.write((json.dumps({'out': out.getvalue(), 'err': err.getvalue(),
                                              'code': code}) + '\n').encode())
            except OSError:
                pass

    class Server(socketserver.ThreadingUnixStreamServer):
        request_queue_size = 128          # many agents may connect at the same moment
        daemon_threads = True

    if _ping() is not None:               # another server came up while the model loaded
        print('a server is already running'); return
    with contextlib.suppress(FileNotFoundError):
        os.unlink(SOCK)
    old_umask = os.umask(0o077)
    try:
        srv = Server(SOCK, Handler)
    finally:
        os.umask(old_umask)
    inode = os.stat(SOCK).st_ino
    with open(PIDFILE, 'w') as f:
        f.write(str(os.getpid()))

    def watch_idle():
        while True:
            time.sleep(30)
            with counter:
                quiet = state['active'] == 0 and time.time() - state['last'] > idle
                if quiet:
                    _unlink_if(SOCK, inode)   # new clients now start a fresh server instead
            if quiet:
                srv.shutdown(); return

    threading.Thread(target=watch_idle, daemon=True).start()
    signal.signal(signal.SIGTERM, lambda *_: threading.Thread(target=srv.shutdown, daemon=True).start())
    print(f'refsearch server {os.getpid()} listening on {SOCK}', flush=True)
    try:
        srv.serve_forever()
    finally:
        srv.server_close()
        _unlink_if(SOCK, inode)          # only if a newer server has not replaced it
        with contextlib.suppress(OSError, ValueError):
            if int(open(PIDFILE).read()) == os.getpid():
                os.unlink(PIDFILE)
        print('refsearch server stopped', flush=True)


# ---------------------------------------------------------------- client

_denied = False          # the sandbox forbids unix sockets: never try the server again this call


def _ask(req, timeout=REPLY_TIMEOUT):
    """Send one request. Returns the reply, None when no server answers,
    or 'busy' when the server is alive but did not answer in time."""
    global _denied
    req = dict(req, code=CODE_STAMP)
    for attempt in range(5):
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(timeout)
        try:
            s.connect(SOCK)
            break
        except OSError as e:
            s.close()
            if e.errno in (errno.EPERM, errno.EACCES):
                _denied = True
                return None
            # a full accept queue also gives ECONNREFUSED: retry briefly while the socket exists
            if e.errno == errno.ECONNREFUSED and os.path.exists(SOCK) and attempt < 4:
                time.sleep(0.1 * (attempt + 1))
                continue
            return None
    try:
        s.sendall((json.dumps(req) + '\n').encode())
        buf = b''
        while not buf.endswith(b'\n'):
            chunk = s.recv(1 << 20)
            if not chunk:
                break
            buf += chunk
    except socket.timeout:
        return 'busy'
    except OSError:
        return None
    finally:
        s.close()
    try:
        r = json.loads(buf)
    except ValueError:
        return None
    return None if r.get('code') == 'stale' else r


def _ping(timeout=5):
    r = _ask({'op': 'ping'}, timeout=timeout)
    return r if isinstance(r, dict) else None


def _kill_hung_server():
    """The server took the request but neither answered it nor a ping: kill it."""
    import fcntl, signal
    try:
        with open(LOCKFILE, 'w') as lockf:
            fcntl.flock(lockf, fcntl.LOCK_EX)
            if _ask({'op': 'ping'}, timeout=5) != 'busy':
                return                      # it answers pings, or is gone already
            pid = int(open(PIDFILE).read())
            inode = os.stat(SOCK).st_ino
            os.kill(pid, signal.SIGKILL)
            _unlink_if(SOCK, inode)
            os.unlink(PIDFILE)
    except (OSError, ValueError):
        pass


def _sockets_allowed():
    """Can this process create a unix socket at all? (Sandboxes often forbid it.)"""
    probe = os.path.join(RUN_DIR, f'{_TAG}.{os.getpid()}.probe')
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        s.bind(probe)
        return True
    except OSError:
        return False
    finally:
        s.close()
        try:
            os.unlink(probe)
        except OSError:
            pass


def _start_server():
    """Start a background server unless one is already up; True when it answers."""
    import fcntl, subprocess
    if _denied:
        return False
    try:
        os.makedirs(RUN_DIR, mode=0o700, exist_ok=True)
        lockf = open(LOCKFILE, 'w')
    except OSError:
        return False
    with lockf:
        fcntl.flock(lockf, fcntl.LOCK_EX)    # one client starts it; the others wait here
        if _ping() is not None:
            return True
        if not _sockets_allowed():
            return False
        print('refsearch: starting background server (first call takes about 5-10 s)', file=sys.stderr)
        try:
            with open(LOGFILE, 'a') as log:
                proc = subprocess.Popen([sys.executable, os.path.abspath(__file__), 'serve'],
                                        stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                                        start_new_session=True, cwd=HERE)
        except OSError:
            return False
        deadline = time.time() + START_TIMEOUT
        while time.time() < deadline:
            if _ping() is not None:
                return True
            if proc.poll() is not None or _denied:
                break
            time.sleep(0.2)
        if proc.poll() is None:
            proc.kill()
        print(f'refsearch: server did not start (see {LOGFILE}); running here instead', file=sys.stderr)
        return False


def main(argv):
    cmd = argv[0] if argv else None
    if cmd in ('status', 'stop'):
        r = _ask({'op': cmd}, timeout=10)
        if isinstance(r, dict):
            print(r['out'].rstrip('\n'))
        elif r == 'busy':
            print('the server is busy with a long request')
        else:
            print('cannot reach the server here (sandbox?)' if _denied else 'no server running')
        return 0
    # parse here first: usage errors print to this terminal, and stdin is read only for `query -`
    a = parser().parse_args(argv)
    stdin_text = sys.stdin.read() if a.cmd == 'query' and '-' in a.query else None
    if a.cmd in SERVED and not os.environ.get('REFSEARCH_DIRECT'):
        try:
            import shutil
            cols = shutil.get_terminal_size().columns
        except Exception:
            cols = None
        req = {'op': 'run', 'argv': argv, 'stdin': stdin_text, 'columns': cols}
        r = _ask(req)
        if r is None and _start_server():
            r = _ask(req)
        if r == 'busy':
            print('refsearch: the server did not answer in time; running here instead', file=sys.stderr)
            _kill_hung_server()
        elif r is not None:
            sys.stderr.write(r.get('err', ''))
            sys.stdout.write(r['out'])
            return r['code']
    a.stdin = stdin_text                 # no server: do the work in this process
    globals()['cmd_' + a.cmd](a)
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
