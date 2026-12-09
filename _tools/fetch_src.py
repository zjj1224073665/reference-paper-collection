#!/usr/bin/env python3
"""Download arXiv LaTeX source (e-print) for papers listed in a file.

Usage: python3 -I fetch_src.py <id_list.txt> <dest_dir>
Each paper goes to <dest_dir>/<arxiv_id>/ (archive extracted there).
Papers without source (arXiv serves a PDF) are recorded in <dest_dir>/_nosource.txt.
"""
import gzip, io, os, sys, tarfile, time, urllib.request

ids = [l.strip() for l in open(sys.argv[1]) if l.strip()]
dest = os.path.abspath(sys.argv[2])
os.makedirs(dest, exist_ok=True)
nosrc = []

def safe_extract(tf, path):
    for m in tf.getmembers():
        p = os.path.abspath(os.path.join(path, m.name))
        if not p.startswith(path + os.sep) or m.issym() or m.islnk() or m.isdev():
            continue
        if m.isdir():
            os.makedirs(p, exist_ok=True)
        elif m.isfile():
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, 'wb') as fh:
                fh.write(tf.extractfile(m).read())

for i, aid in enumerate(ids):
    out = os.path.join(dest, aid)
    if os.path.isdir(out) and os.listdir(out):
        continue
    url = f'https://arxiv.org/e-print/{aid}'
    req = urllib.request.Request(url, headers={'User-Agent': 'ref-corpus-builder/0.1'})
    try:
        data = urllib.request.urlopen(req, timeout=60).read()
    except Exception as e:
        print(f'[{i+1}/{len(ids)}] {aid} FAILED {e}', flush=True)
        time.sleep(5)
        continue
    os.makedirs(out, exist_ok=True)
    kind = 'unknown'
    if data[:4] == b'%PDF':
        nosrc.append(aid); kind = 'pdf-only'
        os.rmdir(out)
    else:
        raw = data
        if data[:2] == b'\x1f\x8b':
            raw = gzip.decompress(data)
        try:
            with tarfile.open(fileobj=io.BytesIO(raw)) as tf:
                safe_extract(tf, out)
            kind = 'tar'
        except tarfile.ReadError:
            with open(os.path.join(out, 'main.tex'), 'wb') as fh:
                fh.write(raw)
            kind = 'single-tex'
    print(f'[{i+1}/{len(ids)}] {aid} {kind}', flush=True)
    time.sleep(3)

if nosrc:
    with open(os.path.join(dest, '_nosource.txt'), 'a') as fh:
        fh.write('\n'.join(nosrc) + '\n')
print('done; no source:', nosrc)
