#!/usr/bin/env python3
"""make_core_pages.py -- the "core" page of the held-out confirmation (docs 8.6/8.7).

A core page is the v4 page with every block removed except "Running tests here" (run card) and "Where this task lands".
Pure deletion: no model call, no new text. Output: <out>/reb_pages_core/<task>.md

Usage: python3 reb_obtain/make_core_pages.py TASKS.json
"""
import json, os, sys
import rc_paths

O = rc_paths.DATA + '/out'
SRC, DST = f'{O}/reb_pages_v4', f'{O}/reb_pages_core'
KEEP = ('Running tests here', 'Where this task lands')


def core(page):
    out, blocks, cur, keep = [], [], None, True
    for line in page.split('\n'):
        s = line.strip()
        if s and not s.startswith('- ') and s.endswith(':') and not s.startswith('#'):
            cur = s
            keep = s.startswith(KEEP)
            blocks.append((s, keep))
        if cur is None or keep:          # text before the first block (the page header) is kept as is
            out.append(line)
    text = '\n'.join(out)
    while '\n\n\n' in text:
        text = text.replace('\n\n\n', '\n\n')
    return text.rstrip() + '\n', blocks


if __name__ == '__main__':
    tasks = json.load(open(sys.argv[1]))
    os.makedirs(DST, exist_ok=True)
    rows = []
    for t in tasks:
        page = open(f'{SRC}/{t}.md').read()
        text, blocks = core(page)
        kept = [b for b, k in blocks if k]
        open(f'{DST}/{t}.md', 'w').write(text)
        rows.append((t, len(page), len(text), len(kept), [b[:28] for b, k in blocks if not k]))
    n2 = sum(1 for r in rows if r[3] == 2)
    print(f'{len(rows)} pages written to {DST}; with both kept blocks: {n2}; median chars v4 {sorted(r[1] for r in rows)[len(rows)//2]} -> core {sorted(r[2] for r in rows)[len(rows)//2]}')
    for r in rows:
        if r[3] != 2:
            print('  not both blocks:', r[0], r[3])
