#!/usr/bin/env python3
"""Fetch open-access Nature-family articles and convert them to LaTeX-like source.

Usage: python3 -I fetch_nature.py <doi_suffix_list.txt> <collection_dir>
  doi suffix = the part after 10.1038/, e.g. s41586-022-05172-4
Writes <collection_dir>/_src/nat-<suffix>/main.tex and a plain-text copy
<collection_dir>/nat-<suffix>_<Journal><Year>_<Short_Title>.txt.
Articles whose full text is not open access are listed in _src/_nature_closed.txt.
"""
import json, os, re, sys, time, urllib.request
from bs4 import BeautifulSoup, NavigableString, Tag

ids = [l.split('#')[0].strip() for l in open(sys.argv[1]) if l.split('#')[0].strip()]
root = os.path.abspath(sys.argv[2])
SKIP = re.compile(r'references|acknowledg|author information|ethics|additional information|'
                  r'rights and permissions|about this article|supplementary|peer review|'
                  r'competing interests|contributions|source data|change history|reporting summary|comments|'
                  r'data availability|code availability', re.I)
JOURNAL_TAG = {'Nature': 'Nature', 'Nature Machine Intelligence': 'NatMachIntell',
               'Nature Communications': 'NatCommun', 'Nature Computational Science': 'NatComputSci',
               'Nature Medicine': 'NatMed', 'Nature Physics': 'NatPhys', 'Nature Methods': 'NatMethods',
               'Nature Biotechnology': 'NatBiotechnol', 'Nature Human Behaviour': 'NatHumBehav',
               'Nature Reviews Physics': 'NatRevPhys', 'npj Digital Medicine': 'npjDigitMed'}

def esc(s):
    return s.replace('\\', '\\textbackslash{}').replace('%', '\\%').replace('$', '\\$').replace('&', '\\&').replace('#', '\\#')

def render(node):
    """Render an HTML node's inline content to LaTeX-like text."""
    out = []
    for ch in node.children:
        if isinstance(ch, NavigableString):
            out.append(esc(str(ch)))
            continue
        if not isinstance(ch, Tag):
            continue
        cls = ' '.join(ch.get('class', []))
        if 'mathjax-tex' in cls:
            out.append(ch.get_text())
        elif ch.name == 'sup' and ch.find('a', attrs={'data-test': 'citation-ref'}):
            out.append('\\cite{x}')
        elif ch.name == 'sup':
            out.append('^{' + render(ch) + '}')
        elif ch.name == 'sub':
            out.append('_{' + render(ch) + '}')
        elif ch.name in ('script', 'style', 'button'):
            continue
        else:
            out.append(render(ch))
    return ''.join(out)

def block(el, lines):
    """Walk a section content element and emit LaTeX lines."""
    for ch in el.children:
        if not isinstance(ch, Tag):
            continue
        cls = ' '.join(ch.get('class', []))
        if ch.name == 'p':
            lines += [render(ch).strip(), '']
        elif 'c-article-equation' in cls and ch.name == 'div':
            m = ch.find('span', class_='mathjax-tex')
            if m:
                tex = m.get_text().strip()
                if tex.startswith('$$'):
                    tex = '\\[' + tex[2:-2] + '\\]'
                lines += [tex, '']
        elif ch.name in ('h3', 'h4'):
            cmd = 'subsection' if ch.name == 'h3' else 'subsubsection'
            lines += [f'\\{cmd}{{{esc(ch.get_text().strip())}}}', '']
        elif ch.name == 'figure' or 'c-article-section__figure' in cls or 'c-article-table' in cls:
            cap = ch.find(class_=re.compile('c-article-section__figure-caption|c-article-table__caption'))
            desc = ch.find(class_=re.compile('c-article-section__figure-description|c-article-table__description'))
            text = ' '.join(render(x).strip() for x in (cap, desc) if x)
            if text:
                lines += ['\\begin{figure}', f'\\caption{{{text}}}', '\\end{figure}', '']
        elif ch.name in ('ul', 'ol'):
            lines.append('\\begin{itemize}')
            for li in ch.find_all('li', recursive=False):
                lines.append('\\item ' + render(li).strip())
            lines += ['\\end{itemize}', '']
        elif ch.name in ('div', 'section'):
            block(ch, lines)

def short(title):
    words = re.findall(r'[A-Za-z0-9]+', title)
    return '_'.join(w[:1].upper() + w[1:] for w in words[:7])

closed = []
manifest = os.path.join(root, '_src', '_nature_manifest.jsonl')
for i, suf in enumerate(ids):
    out_dir = os.path.join(root, '_src', 'nat-' + suf)
    if os.path.isfile(os.path.join(out_dir, 'main.tex')):
        continue
    url = f'https://www.nature.com/articles/{suf}'
    req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)'})
    try:
        html = urllib.request.urlopen(req, timeout=60).read().decode('utf-8', 'ignore')
    except Exception as e:
        print(f'[{i+1}/{len(ids)}] {suf} FAILED {e}', flush=True); time.sleep(3); continue
    soup = BeautifulSoup(html, 'html.parser')
    meta = lambda n: (soup.find('meta', attrs={'name': n}) or {}).get('content', '')
    title, journal = meta('citation_title'), meta('citation_journal_title')
    date = meta('citation_publication_date') or meta('citation_online_date') or meta('dc.date')
    year = date[:4]
    sections = soup.select('section[data-title]')
    body_secs = [s for s in sections if not SKIP.search(s['data-title'])]
    n_par = sum(len(s.find_all('p')) for s in body_secs if s['data-title'].strip().lower() != 'abstract')
    if n_par < 8:
        closed.append(f'{suf}\t{journal}\t{title}')
        print(f'[{i+1}/{len(ids)}] {suf} NOT OPEN ({n_par} paragraphs) {title[:60]}', flush=True)
        time.sleep(3); continue
    lines = ['\\documentclass{article}', f'\\title{{{esc(title)}}}', '\\begin{document}', '']
    for s in body_secs:
        name = s['data-title'].strip()
        content = s.find(class_='c-article-section__content') or s
        if name.lower() == 'abstract':
            lines += ['\\begin{abstract}', render(content).strip(), '\\end{abstract}', '']
            continue
        lines += [f'\\section{{{esc(name)}}}', '']
        block(content, lines)
    lines.append('\\end{document}')
    os.makedirs(out_dir, exist_ok=True)
    tex = '\n'.join(lines)
    open(os.path.join(out_dir, 'main.tex'), 'w').write(tex)
    tag = JOURNAL_TAG.get(journal, re.sub(r'\W', '', journal))
    txt_name = f'nat-{suf}_{tag}{year}_{short(title)}.txt'
    plain = BeautifulSoup(html, 'html.parser')
    open(os.path.join(root, txt_name), 'w').write(
        '\n\n'.join(p.get_text(' ', strip=True) for s in body_secs for p in s.find_all(['p', 'h2', 'h3'])))
    with open(manifest, 'a') as fh:
        fh.write(json.dumps({'id': 'nat-' + suf, 'doi': '10.1038/' + suf, 'title': title,
                             'journal': journal, 'year': year, 'txt': txt_name}) + '\n')
    print(f'[{i+1}/{len(ids)}] {suf} OK {journal} {year} {title[:60]}', flush=True)
    time.sleep(3)

if closed:
    with open(os.path.join(root, '_src', '_nature_closed.txt'), 'a') as fh:
        fh.write('\n'.join(closed) + '\n')
