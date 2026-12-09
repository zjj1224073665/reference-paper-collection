#!/usr/bin/env python3
"""Parse arXiv LaTeX sources into a SQLite corpus of sentences, equations and captions.

Usage: python3 -I build_corpus.py <collection_dir>
  reads  <collection_dir>/_src/<arxiv_id>/   (LaTeX sources)
         <collection_dir>/*.txt              (fallback for papers without source)
  writes <collection_dir>/_index/corpus.db

Units keep inline math and display equations as raw LaTeX, so formulas can be
imitated as well as prose. Each display equation stores the sentence before it
and the sentence after it (usually the "where ..." clause).
"""
import glob, os, re, sqlite3, sys

ROOT = os.path.abspath(sys.argv[1])
SRC = os.path.join(ROOT, '_src')
DB = os.path.join(ROOT, '_index', 'corpus.db')
os.makedirs(os.path.dirname(DB), exist_ok=True)

# ---------------------------------------------------------------- reading
def read(p):
    with open(p, 'rb') as fh:
        b = fh.read()
    for enc in ('utf-8', 'latin-1'):
        try:
            return b.decode(enc)
        except UnicodeDecodeError:
            pass

def strip_comments(t):
    out = []
    for line in t.split('\n'):
        m = re.search(r'(?<!\\)%', line)
        if m:
            line = line[:m.start()]
            if not line.strip():
                continue          # a comment-only line is not a paragraph break
        out.append(line)
    return '\n'.join(out)

def find_main(d):
    texs = glob.glob(os.path.join(d, '**', '*.tex'), recursive=True)
    cands = []
    for p in texs:
        t = read(p) or ''
        if re.search(r'\\begin\{document\}', strip_comments(t)):
            cands.append((len(t), p))
    if not cands:
        return None
    # prefer main.tex / ms.tex style names, else the largest
    for _, p in cands:
        if os.path.basename(p).lower() in ('main.tex', 'ms.tex', 'paper.tex'):
            return p
    return max(cands)[1]

def inline_inputs(t, base, depth=0):
    if depth > 6:
        return t
    def rep(m):
        name = m.group(2).strip()
        for cand in (name, name + '.tex'):
            p = os.path.join(base, cand)
            if os.path.isfile(p):
                sub = strip_comments(read(p) or '')
                if '\\begin{document}' in sub:          # subfiles: drop the child's preamble
                    sub = sub.partition('\\begin{document}')[2].split('\\end{document}')[0]
                return inline_inputs(sub, base, depth + 1)
        return ''
    t = re.sub(r'\\(?:sub)?import\s*\{([^}]*)\}\s*\{([^}]*)\}',
               lambda m: rep(_Fake(os.path.join(m.group(1), m.group(2)))), t)
    t = re.sub(r'\\(input|include|subfile)\s*\{([^}]*)\}', rep, t)
    return re.sub(r'\\(input)\s+([A-Za-z0-9_./-]+)', rep, t)


class _Fake:
    """Match-like object so \\import{dir}{file} can reuse rep()."""
    def __init__(self, path):
        self.path = path
    def group(self, i):
        return self.path

# ---------------------------------------------------------------- brace utils
def match_brace(t, i):
    """t[i] == '{'; return index after the matching '}'."""
    depth = 0
    n = len(t)
    while i < n:
        c = t[i]
        if c == '\\':
            i += 2
            continue
        if c == '{':
            depth += 1
        elif c == '}':
            depth -= 1
            if depth == 0:
                return i + 1
        i += 1
    return n

def cmd_arg(t, cmd):
    m = re.search(r'\\' + cmd + r'\*?\s*(\[[^\]]*\])?\s*\{', t)
    if not m:
        return None
    s = m.end() - 1
    return t[s + 1:match_brace(t, s) - 1]

def replace_cmd(t, cmd, fn):
    """Replace \\cmd{arg} (optionally starred / with [opt]) by fn(arg)."""
    pat = re.compile(r'\\' + cmd + r'\*?\s*(?:\[[^\]]*\])?\s*\{')
    out, pos = [], 0
    while True:
        m = pat.search(t, pos)
        if not m:
            out.append(t[pos:]); break
        s = m.end() - 1
        e = match_brace(t, s)
        out.append(t[pos:m.start()])
        out.append(fn(t[s + 1:e - 1]))
        pos = e
    return ''.join(out)

# ---------------------------------------------------------------- macros
def collect_macros(t):
    defs = []
    for m in re.finditer(r'\\(newcommand|renewcommand|providecommand|DeclareMathOperator)\*?\s*\{?\\[A-Za-z]+\}?', t):
        s = m.end()
        # include optional [n] and the body {...}
        j = s
        while j < len(t) and t[j] in ' \t[0123456789]':
            j += 1
        if j < len(t) and t[j] == '{':
            e = match_brace(t, j)
            defs.append(t[m.start():e])
    for m in re.finditer(r'\\def\\[A-Za-z]+[^{]*\{', t):
        e = match_brace(t, m.end() - 1)
        defs.append(t[m.start():e])
    return '\n'.join(d for d in defs if len(d) < 300)

# ---------------------------------------------------------------- prose cleanup
SIMPLE_DROP = ['label', 'vspace', 'hspace', 'bibliographystyle', 'bibliography',
               'thanks', 'IEEEauthorrefmark', 'markboth', 'pagestyle', 'thispagestyle',
               'setlength', 'addtolength', 'linespread', 'IEEEpeerreviewmaketitle',
               'balance', 'nocite', 'index', 'graphicspath', 'pgfplotsset']
KEEP_ARG = ['textbf', 'textit', 'emph', 'underline', 'textrm', 'textsf', 'texttt',
            'textsc', 'mbox', 'text', 'textnormal', 'uline', 'hl', 'textcolor', 'color']

def clean_prose(s):
    s = re.sub(r'~', ' ', s)
    s = replace_cmd(s, r'(?:cite[pt]?|citep|citet|citealp|citeauthor|citeyear|parencite|autocite)', lambda a: '[CITE]')
    s = replace_cmd(s, r'(?:eqref)', lambda a: '([REF])')
    s = replace_cmd(s, r'(?:ref|autoref|cref|Cref|pageref)', lambda a: '[REF]')
    s = replace_cmd(s, r'(?:url|href)', lambda a: '[URL]')
    s = replace_cmd(s, r'footnote', lambda a: '')
    for c in SIMPLE_DROP:
        s = replace_cmd(s, c, lambda a: '')
    s = re.sub(r'\\textcolor\s*\{[^}]*\}', r'\\textcolor', s)
    for c in KEEP_ARG:
        s = replace_cmd(s, c, lambda a: a)
    s = re.sub(r'\\(noindent|par|newline|linebreak|smallskip|medskip|bigskip|centering|item|clearpage|newpage|indent|vfill|hfill|small|footnotesize|normalsize|large|Large|scriptsize|bf|it|em)\b(\[[^\]]*\])?', ' ', s)
    s = s.replace('\\\\', ' ')
    s = re.sub(r'\{\}', '', s)
    s = re.sub(r'\s+', ' ', s).strip()
    return s

# ---------------------------------------------------------------- sentence split
ABBR = r'(?:e\.g|i\.e|et al|etc|vs|Fig|Figs|fig|figs|Eq|Eqs|eq|eqs|Sec|Secs|Ref|Refs|ref|refs|Tab|Thm|Def|Prop|Lem|resp|cf|approx|No|Dr|Prof|Mr|Ms|St|Corp|Inc|Ltd|Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec|al|w\.r\.t|a\.k\.a)'

def mask_math(s):
    s = s.replace('\ue000', '').replace('\ue001', '')
    store = []
    def keep(m):
        store.append(m.group(0))
        return f'\ue000{len(store)-1}\ue001'
    s = re.sub(r'\$\$.*?\$\$|\$(?:\\.|[^$\\])+\$|\\\((?:.|\n)*?\\\)', keep, s)
    return s, store

def unmask(s, store):
    return re.sub('\ue000(\\d+)\ue001', lambda m: store[int(m.group(1))], s)

def split_sentences(par):
    s, store = mask_math(par)
    parts, buf = [], ''
    tokens = re.split(r'(?<=[.!?])(\)?\s+)(?=[A-Z\ue000\\(\[])', s)
    # re.split with a group returns [text, sep, text, sep, ...]
    pieces = []
    for i in range(0, len(tokens), 2):
        pieces.append(tokens[i] + (tokens[i + 1] if i + 1 < len(tokens) else ''))
    for p in pieces:
        buf += p
        if re.search(r'\b' + ABBR + r'\.\)?\s*$', buf) or re.search(r'\b[A-Z]\.\s*$', buf):
            continue
        parts.append(buf.strip()); buf = ''
    if buf.strip():
        parts.append(buf.strip())
    return [unmask(p, store) for p in parts if p]

# ---------------------------------------------------------------- body walk
MAX_EQ = 8000
MATH_ENVS = r'equation|align|gather|multline|eqnarray|flalign|alignat|subequations|dmath|IEEEeqnarray'
FLOAT_ENVS = r'figure|table|algorithm|algorithmic|algorithm2e|tikzpicture|tabular|tabularx|wrapfigure|lstlisting|verbatim|minipage'
THEOREM_ENVS = {'theorem', 'lemma', 'proposition', 'corollary', 'definition', 'assumption',
                'remark', 'example', 'proof', 'problem', 'hypothesis', 'observation', 'claim', 'property'}

def env_end(t, name, start):
    """Return (content_end, after_end) for \\begin{name} whose body starts at start."""
    depth = 1
    pat = re.compile(r'\\(begin|end)\{' + re.escape(name) + r'\}')
    for m in pat.finditer(t, start):
        depth += 1 if m.group(1) == 'begin' else -1
        if depth == 0:
            return m.start(), m.end()
    return len(t), len(t)

TOKEN = re.compile(
    r'(?m)\\(?P<sec>part|chapter|section|subsection|subsubsection|paragraph)\*?\s*(?:\[[^\]]*\])?\s*\{'
    r'|\\begin\{(?P<env>[A-Za-z0-9*]+)\}'
    r'|(?P<dm>(?<!\\)\\\[|(?:(?<=\s)|^)\$\$)'
    r'|(?P<app>\\appendix\b|\\begin\{appendices\})'
    r'|(?P<bib>\\begin\{thebibliography\}|\\bibliography\{|\\printbibliography)'
    r'|(?P<blank>\n\s*\n)'
)

def walk(body):
    """Yield (kind, payload, section, subsection, env) in document order."""
    sec, sub, env_stack = 'Front', '', []
    appendix = False
    i, n, buf = 0, len(body), []
    units = []

    def flush():
        txt = ''.join(buf).strip()
        buf.clear()
        if txt:
            units.append(('para', txt, sec, sub, env_stack[-1] if env_stack else ''))

    while i < n:
        m = TOKEN.search(body, i)
        if not m:
            buf.append(body[i:]); break
        buf.append(body[i:m.start()])
        if m.group('sec'):
            flush()
            s = m.end() - 1
            e = match_brace(body, s)
            title = clean_prose(body[s + 1:e - 1])
            lvl = m.group('sec')
            if lvl in ('part', 'chapter', 'section'):
                sec, sub = ('Appendix: ' if appendix else '') + title, ''
            else:
                sub = title
            i = e
        elif m.group('bib'):
            flush(); break
        elif m.group('app'):
            flush(); appendix = True; sec = 'Appendix'; i = m.end()
        elif m.group('blank'):
            flush(); i = m.end()
        elif m.group('dm'):
            flush()
            closer = r'\]' if m.group('dm') == r'\[' else '$$'
            e = body.find(closer, m.end(), m.end() + MAX_EQ)
            if e < 0:                     # no closer nearby: not display math after all
                buf.append(m.group(0)); i = m.end(); continue
            units.append(('equation', body[m.start():e + len(closer)].strip(), sec, sub, ''))
            i = e + len(closer)
        else:
            name = m.group('env')
            base = name.rstrip('*')
            cs, ae = env_end(body, name, m.end())
            content = body[m.end():cs]
            if cs - m.end() > MAX_EQ and (re.fullmatch(MATH_ENVS, base) or re.fullmatch(FLOAT_ENVS, base)):
                buf.append(m.group(0)); i = m.end(); continue   # unclosed environment
            if re.fullmatch(MATH_ENVS, base):
                flush()
                units.append(('equation', body[m.start():ae].strip(), sec, sub, ''))
                i = ae
            elif base == 'abstract':
                flush()
                units.append(('para', content, 'Abstract', '', ''))
                i = ae
            elif re.fullmatch(FLOAT_ENVS, base):
                flush()
                for cap in re.finditer(r'\\caption', content):
                    j = content.find('{', cap.end())
                    if j >= 0 and content[cap.end():j].strip() in ('', ) or content[cap.end():j].strip().startswith('['):
                        e2 = match_brace(content, j)
                        units.append(('caption', content[j + 1:e2 - 1], sec, sub, base))
                if base.startswith('algorithm'):
                    units.append(('algorithm', content.strip(), sec, sub, base))
                i = ae
            elif base in THEOREM_ENVS:
                flush()
                env_stack.append(base)
                for u in walk_inner(content, sec, sub, base):
                    units.append(u)
                env_stack.pop()
                i = ae
            elif base in ('itemize', 'enumerate', 'description'):
                flush()
                for item in re.split(r'\\item\b(?:\[[^\]]*\])?', content)[1:]:
                    units.append(('para', item, sec, sub, 'item'))
                i = ae
            else:
                buf.append(body[m.start():m.end()])  # unknown env: keep its text
                i = m.end()
    flush()
    return units

def walk_inner(content, sec, sub, env):
    out = []
    for u in walk(content):
        k, p, _, _, e = u
        out.append((k, p, sec, sub, env))
    return out

# ---------------------------------------------------------------- paper meta
# arXiv ids (2103.01234) and Nature-family articles (nat-s41586-023-06924-6)
ID_RE = re.compile(r'(\d{4}\.\d{4,5}|nat-[A-Za-z0-9-]+?)(?=_|\.txt$)')

def paper_meta(aid):
    files = sorted(glob.glob(os.path.join(ROOT, aid + '_*.txt')) + glob.glob(os.path.join(ROOT, aid + '.txt')))
    fname = os.path.basename(files[0]) if files else ''
    stem = fname[:-4]
    venue = ''
    m = re.match(re.escape(aid) + r'_([A-Za-z]+\d{4}|VenueUnconfirmed|notIEEE)', stem)
    if m:
        venue = m.group(1)
    return fname, venue

def guess_venue(src):
    m = re.search(r'IEEE\s+TRANSACTIONS\s+ON\s+[A-Z ,&]+', src, re.I)
    return re.sub(r'\s+', ' ', m.group(0)).strip()[:80] if m else ''

# ---------------------------------------------------------------- db
SCHEMA = '''
CREATE TABLE papers(id TEXT PRIMARY KEY, title TEXT, venue TEXT, venue_hint TEXT,
                    txt_file TEXT, source TEXT, macros TEXT);
CREATE TABLE units(uid INTEGER PRIMARY KEY, paper TEXT, pos INTEGER, kind TEXT,
                   section TEXT, subsection TEXT, env TEXT, text TEXT,
                   prev_text TEXT, next_text TEXT);
CREATE VIRTUAL TABLE units_fts USING fts5(text, content='units', content_rowid='uid',
                   tokenize="unicode61 tokenchars '\\_^'");
'''

def main():
    keep = {}   # labels survive a rebuild: keyed by (paper, kind, text), since uids change
    if os.path.exists(DB):
        old = sqlite3.connect(DB)
        try:
            keep = {(p, k, t): (lab, m) for p, k, t, lab, m in old.execute(
                'SELECT u.paper, u.kind, u.text, l.label, l.model FROM labels l JOIN units u ON u.uid = l.uid')}
        except sqlite3.OperationalError:
            pass
        old.close()
        os.remove(DB)
    db = sqlite3.connect(DB)
    db.executescript(SCHEMA)
    ids = sorted({ID_RE.match(os.path.basename(f)).group(1)
                  for f in glob.glob(os.path.join(ROOT, '*.txt'))
                  if ID_RE.match(os.path.basename(f))})
    stats = {'latex': 0, 'txt': 0, 'units': 0}
    for aid in ids:
        fname, venue = paper_meta(aid)
        d = os.path.join(SRC, aid)
        main_tex = find_main(d) if os.path.isdir(d) else None
        if main_tex:
            raw = strip_comments(read(main_tex) or '')
            raw = inline_inputs(raw, os.path.dirname(main_tex))
            pre, _, rest = raw.partition('\\begin{document}')
            body = rest.split('\\end{document}')[0]
            title = clean_prose(cmd_arg(raw, 'title') or '')
            macros = collect_macros(pre + body[:2000])
            units = walk(body)
            source = 'latex'
            hint = guess_venue(raw[:20000])
        else:
            txt = read(os.path.join(ROOT, fname)) or ''
            txt = re.sub(r'-\n(?=[a-z])', '', txt)
            title, macros, hint, source = '', '', '', 'txt'
            units = [('para', p.replace('\n', ' '), '', '', '') for p in re.split(r'\n\s*\n', txt)]
            if len(units) < 20:   # PDF text with no blank lines: one big paragraph
                units = [('para', txt.replace('\n', ' '), '', '', '')]
        stats[source] += 1
        db.execute('INSERT INTO papers VALUES (?,?,?,?,?,?,?)',
                   (aid, title, venue, hint, fname, source, macros))
        # expand paragraphs into sentences
        flat = []
        for kind, payload, sec, sub, env in units:
            if kind == 'para':
                for s in split_sentences(clean_prose(payload)):
                    if sec == 'Front' and s[:1] in '\\{':
                        continue   # title/author/markboth commands before the abstract
                    if '\\bibitem' in s or s.startswith('\\IEEEbiography'):
                        continue
                    if len(s) >= 25 and re.search(r'[a-z]{3}', s):
                        flat.append(['sentence', s, sec, sub, env])
            elif kind == 'caption':
                c = clean_prose(payload)
                if c:
                    flat.append(['caption', c, sec, sub, env])
            else:
                flat.append([kind, payload.strip(), sec, sub, env])
        for pos, (kind, text, sec, sub, env) in enumerate(flat):
            prev_t = next_t = None
            if kind == 'equation':
                prev_t = next((f[1] for f in reversed(flat[:pos]) if f[0] == 'sentence'), None)
                nxt = [f[1] for f in flat[pos + 1:pos + 4] if f[0] == 'sentence']
                next_t = nxt[0] if nxt else None
            db.execute('INSERT INTO units(paper,pos,kind,section,subsection,env,text,prev_text,next_text) '
                       'VALUES (?,?,?,?,?,?,?,?,?)', (aid, pos, kind, sec, sub, env, text, prev_t, next_t))
        stats['units'] += len(flat)
        txt_path = os.path.join(ROOT, fname)
        if source == 'latex' and fname and (read(txt_path) or '').startswith('STUB:'):
            with open(txt_path, 'w') as fh:   # plain-text copy for grep / find_sentence.py
                fh.write('\n'.join(f[1] for f in flat if f[0] != 'algorithm'))
    db.execute('CREATE TABLE labels(uid INTEGER PRIMARY KEY, label TEXT, model TEXT)')
    restored = 0
    for uid, p, k, t in db.execute('SELECT uid, paper, kind, text FROM units').fetchall():
        if (p, k, t) in keep:
            db.execute('INSERT INTO labels VALUES (?,?,?)', (uid,) + keep[(p, k, t)]); restored += 1
    print('labels restored:', restored)
    db.execute("INSERT INTO units_fts(units_fts) VALUES('rebuild')")
    db.commit()
    print(stats)
    for row in db.execute('SELECT kind, count(*) FROM units GROUP BY kind'):
        print(row)

if __name__ == '__main__':
    main()
