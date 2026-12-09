#!/usr/bin/env python3
"""Spend Antigravity quota on the most valuable corpus units, through `agy -p`.

Usage: python3 -I label_agy.py [--opus-floor 0] [--neon-floor 16] [--workers 2]

Opus (claude-opus-5-5-low) and Neon (gemini-4-neon-low) pull chunks from one priority
queue: Nature abstract/intro/discussion/related/experiment, then the rest of Nature,
then IEEE abstracts, related work, discussion, introduction, experiments, methods.
Each model stops when its weekly quota reaches its floor (percent remaining); when its
5-hour window runs out it sleeps until the window resets. Labels from this script
replace local Qwen labels; Qwen never overwrites them. Each agy conversation is
deleted right after its answer is read, so Antigravity's history stays clean.
Safe to stop and rerun: chunks already labeled by an agy model are skipped.
"""
import argparse, datetime as dt, json, os, re, sqlite3, subprocess, sys, tempfile, threading, time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from label_corpus import SYSTEM, DB, fmt, parse   # noqa: E402

MODELS = {'opus': ('claude-opus-5-5-low', 'Claude and GPT models', 'agy-opus-5.5-low'),
          'neon': ('gemini-4-neon-low', 'Gemini Models', 'agy-neon-low')}
AGY_TAGS = tuple(m[2] for m in MODELS.values())
CHUNK = 60
WORK = tempfile.mkdtemp(prefix='label_agy_')
PROMPT_HEAD = SYSTEM + '\n\nDo not use any tools and do not create files. Reply with the label lines only.\n\n'
lock = threading.RLock()   # log() is also called while holding it


def log(*a):
    with lock:
        print(time.strftime('%H:%M:%S'), *a, flush=True)


def bucket(sec):
    sys.path.insert(0, HERE)
    from refsearch import bucket as b
    return b(sec)


def build_queue():
    c = sqlite3.connect(DB)
    rows = c.execute('''SELECT u.uid, u.paper, u.kind, u.section, u.subsection, u.text, u.prev_text, u.next_text
                        FROM units u LEFT JOIN labels l ON l.uid = u.uid
                        WHERE l.model IS NULL OR l.model NOT IN (?, ?) ORDER BY u.paper, u.pos''', AGY_TAGS).fetchall()
    order_nat = {'abstract': 0, 'intro': 0, 'discussion': 0, 'related': 0, 'experiment': 0}
    order_ieee = {'abstract': 2, 'related': 3, 'discussion': 4, 'intro': 5, 'experiment': 6, 'method': 7}
    groups = {}
    for r in rows:
        b = bucket(r[3])
        pri = order_nat.get(b, 1) if r[1].startswith('nat-') else order_ieee.get(b, 8)
        groups.setdefault((pri, r[1], b), []).append(r)
    queue = []
    for key in sorted(groups):
        g = groups[key]
        queue += [g[i:i + CHUNK] for i in range(0, len(g), CHUNK)]
    return queue


def usage():
    out = subprocess.run(['agy', 'usage'], capture_output=True, text=True, cwd=WORK, timeout=120).stdout
    info = {}
    for line in out.splitlines():
        parts = line.split('\t')
        if len(parts) >= 3 and parts[2].endswith('%'):
            reset = parts[3].strip() if len(parts) > 3 else ''
            info[(parts[0].strip(), parts[1].strip())] = (int(parts[2][:-1]), reset)
    return info


def call(model, group):
    p = subprocess.run(['agy', '-p', PROMPT_HEAD + '\n'.join(fmt(r) for r in group), '--model', model,
                        '--output-format', 'json', '--disable-slash-commands'],
                       capture_output=True, text=True, cwd=WORK, timeout=900)
    try:
        out = json.loads(p.stdout)
    except json.JSONDecodeError:
        raise RuntimeError((p.stderr or p.stdout)[:300])
    cid = out.get('conversation_id')
    if cid:
        subprocess.run(['agy', 'conversations', 'clean', '-y', cid], capture_output=True, cwd=WORK, timeout=120)
    if out.get('status') != 'SUCCESS':
        raise RuntimeError(str(out)[:300])
    return parse(out.get('response', ''), group)


class Model:
    def __init__(self, key, floor):
        self.key, self.floor = key, floor
        self.model, self.family, self.tag = MODELS[key]
        self.done = False
        self.labeled = 0
        self.calls = 0
        self.next_check = 0

    def gate(self):
        """Return False when the weekly floor is reached; sleep while the 5-hour window is empty."""
        while True:
            with lock:
                if self.done:
                    return False
                if time.time() < self.next_check:
                    return True
                info = usage()
                week = info.get((self.family, 'Weekly Limit Remaining'), (100, ''))
                five = info.get((self.family, 'Five Hour Limit Remaining'), (100, ''))
                self.next_check = time.time() + 90
            log(f'{self.key}: weekly {week[0]}%  5h {five[0]}%  labeled {self.labeled}')
            if week[0] <= self.floor:
                log(f'{self.key}: weekly quota at floor {self.floor}%, stopping')
                self.done = True
                return False
            if five[0] > 2:
                return True
            wait = 600
            if five[1]:
                try:
                    t = dt.datetime.fromisoformat(five[1].replace('Z', '+00:00'))
                    wait = max(60, (t - dt.datetime.now(dt.timezone.utc)).total_seconds() + 60)
                except ValueError:
                    pass
            log(f'{self.key}: 5-hour window used up, sleeping {wait / 60:.0f} min')
            with lock:
                self.next_check = 0
            time.sleep(wait)


def worker(m, queue):
    c = sqlite3.connect(DB, timeout=60)
    fails = 0
    while m.gate():
        with lock:
            if not queue:
                return
            group = queue.pop(0)
        try:
            labs = call(m.model, group)
            fails = 0
        except Exception as e:
            log(f'{m.key}: error {e}')
            with lock:
                queue.insert(0, group)
                m.next_check = 0           # re-read quota before trying again
            fails += 1
            time.sleep(min(600, 30 * fails))
            continue
        c.executemany('INSERT OR REPLACE INTO labels VALUES (?,?,?)', [(u, l, m.tag) for u, l in labs.items()])
        c.commit()
        with lock:
            m.labeled += len(labs); m.calls += 1
            if m.calls % 10 == 0:
                log(f'{m.key}: {m.labeled} labeled in {m.calls} calls; queue {len(queue)} chunks')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--opus-floor', type=int, default=0)
    ap.add_argument('--neon-floor', type=int, default=16)
    ap.add_argument('--workers', type=int, default=2)
    a = ap.parse_args()
    queue = build_queue()
    log(f'queue: {len(queue)} chunks, {sum(map(len, queue))} units')
    models = [Model('opus', a.opus_floor), Model('neon', a.neon_floor)]
    threads = [threading.Thread(target=worker, args=(m, queue)) for m in models for _ in range(a.workers)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    for m in models:
        log(f'{m.key}: finished with {m.labeled} units labeled in {m.calls} calls')


if __name__ == '__main__':
    main()
