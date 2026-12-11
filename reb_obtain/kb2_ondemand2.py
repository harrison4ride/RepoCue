#!/usr/bin/env python3
"""kb2_ondemand2.py -- a wider index, three writers with different questions, script-computed candidates (2026-11-26, docs 8.42).

Aim (11-26): recall matters as much as precision; change the index side and the writing side together, test first on
the 15 lacking facts of docs 8.38-8.41, then the improved version offline, then a run with an agent.
Where the 10 unstated facts were lost (docs 8.41): for 6 the index never pointed at the lines; for 4 it did and no writer
wrote the fact; three independent samples of one writer covered no more than the best single sample.

CHANGES (nothing else differs from kb2_ondemand_terra.py: same model and settings for the writers, 8 views, 3 notes each,
Opus 5.5 only chooses):
  index     + called   functions that a changed file uses from the modules it imports (one step along the imports)
            + tests    test files that import a changed file, with their test names
            + inside   the function the command changes: its lines that return or report an error, the definitions beside it
            + pins of test files that import a changed file are ranked first; the pin cap is 16 (was 12)
  script    two exact records are computed for the command and go to Opus as candidates of their own, marked [S]:
            a block of lines that occurs more than once in a changed file while the command's text contains the block;
            a line that the command's text contains and that exists in only one of two near-copy files the command changes.
  writers   three gpt-5.6-terra writers, one question each: (calls) what the code the command calls or imitates does;
            (tests) what existing tests and neighbouring code require; (copies) where the same or parallel code lives.
JUDGING (one blinded Opus 5.5 sub-agent per stage): per run it sees the lacking facts that the readers of the full run
listed (docs 8.31) and every candidate written at the sampled points, shuffled under anonymous ids, without knowing which
were delivered. Each candidate gets the lacking fact it states (or none) and stated / near / no.
  recall     sampled lacking facts stated by a delivered candidate.
  precision  delivered candidates that state a lacking fact of their run, over all delivered candidates (control runs
             have no lacking fact, so every delivery there counts against precision).
STAGE 1  the 15 lacking facts and 4 control runs of docs 8.38 (35 points). These were inspected one by one while the
         changes were designed, so this stage only shows whether the changes do what they were meant to do. Before: 5 of
         15 stated, 4 of 9 decisive, 0.83 delivered per call, 2 of 4 control points received notes. If fewer than 4
         decisive facts are stated now: stop and report.
STAGE 2  lacking facts never inspected: the 18 tasks outside the half set (77 lacking facts, 12 decisive). All decisive
         ones that have a decision point, plus non-decisive ones drawn with random.Random(1126) (behaviour 3, pin 3,
         convention 2, layout 2), plus 5 control runs drawn the same way from passed runs with no lacking fact listed.
         CONTINUE LINE for the run with an agent, written before the first call: the delivered candidates state at least
         5 of the 12 decisive facts, at most 1.5 candidates are delivered per call, and at most half of the control
         points receive one. Precision is reported; there is no earlier measurement to set a line for it. Below the
         line: stop and report. Above it: the run with an agent on the half task set.
Usage: python3 reb_obtain/kb2_ondemand2.py check SAMPLE | sample2 | run TAG SAMPLE | judge-input TAG SAMPLE | score TAG SAMPLE
"""
import os, re, sys, json, time, glob, random, subprocess, collections
from concurrent.futures import ThreadPoolExecutor
ARGV = sys.argv[1:]; sys.argv = [sys.argv[0]]
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pins
import file_notes as fn
import traj_dump as td
import hold_notes as hn
import hold_notes2 as h2
import opus_judge as oj
import kb2_build as kb
import kb2_ondemand as ko
import kb2_ondemand_terra as kt
from common import ROOT

OUT = f'{ROOT}/out/hold_judge/ondemand2'
OLD_SAMPLE = f'{ROOT}/out/hold_judge/ondemand/sample.json'
CAPS = dict(run=6, pin=16, layout=10, convention=8)
JS_EXT = hn.JS_EXT
KEYWORDS = hn.JS_KEYWORDS | {'else', 'elif', 'try', 'do', 'match', 'loop', 'unless', 'when', 'new', 'await', 'typeof', 'throw'}
_SYM = {}


# ------------------------------------------------------------------------------------------------ index: imports
def imports_of(task, f, src, files):
    """repository files that the text src of file f imports (JS/TS, Python, Go, Rust), in order of appearance"""
    out, d = [], os.path.dirname(f)

    def add(p):
        p = os.path.normpath(p)
        if p in files and p != f and p not in out:
            out.append(p)
            return True
        return False
    if f.endswith(JS_EXT):
        for m in re.finditer(r'''(?:require\(\s*|\bfrom\s+|\bimport\s+|\bimport\(\s*)['"](\.{1,2}(?:/[^'"]*)?)['"]''', src):
            p = os.path.normpath(os.path.join(d, m.group(1)))
            b = re.sub(r'\.(js|mjs|cjs|jsx)$', '', p)
            for c in (p, b + '.ts', b + '.tsx', b + '.js', b + '.jsx', b + '.mjs', b + '.cjs', p + '/index.ts', p + '/index.tsx', p + '/index.js'):
                if add(c):
                    break
    elif f.endswith('.py'):
        for m in re.finditer(r'(?m)^\s*from\s+(\.*)([\w.]*)\s+import\s+\(?([^\n#]*)|^\s*import\s+([\w.]+)', src):
            dots, mod, names, plain = m.group(1), m.group(2), m.group(3), m.group(4)
            if plain:
                bases = [plain.replace('.', '/')]
            else:
                if dots:
                    up = d
                    for _ in range(len(dots) - 1):
                        up = os.path.dirname(up)
                    b = os.path.join(up, mod.replace('.', '/')) if mod else up
                else:
                    b = mod.replace('.', '/')
                bases = [b] + [os.path.join(b, n.strip().split(' as ')[0].strip()) for n in (names or '').split(',') if re.match(r'^\s*\w+', n)][:8]
            for b in bases:
                for pre in ('', 'src/', 'lib/'):
                    add(pre + b + '.py'); add(pre + b + '/__init__.py')
    elif f.endswith('.go'):
        dirs = collections.defaultdict(list)
        for g in files:
            if g.endswith('.go') and not g.endswith('_test.go'):
                dirs[os.path.dirname(g)].append(g)
        for g in sorted(dirs.get(d, [])):
            add(g)
        for m in re.finditer(r'"([\w.\-]+(?:/[\w.\-]+)+)"', src[:8000]):
            parts = m.group(1).split('/')
            for k in range(len(parts) - 1):
                cand = '/'.join(parts[k:])
                if cand in dirs:
                    for g in sorted(dirs[cand]):
                        add(g)
                    break
    elif f.endswith('.rs'):
        root = d
        while root and (root + '/Cargo.toml') not in files:
            root = os.path.dirname(root)
        srcroot = (root + '/src') if root else 'src'
        own = d if os.path.basename(f) in ('mod.rs', 'lib.rs', 'main.rs') else f[:-3]
        for m in re.finditer(r'(?m)^\s*(?:pub(?:\([^)]*\))?\s+)?(?:use\s+(crate|super|self)((?:::\w+)+)|mod\s+(\w+)\s*;)', src):
            if m.group(3):
                segs, base = [m.group(3)], own
            else:
                segs = m.group(2).strip(':').split('::')
                base = srcroot if m.group(1) == 'crate' else (os.path.dirname(own) if m.group(1) == 'super' else own)
            for k in range(len(segs), 0, -1):
                p = os.path.join(base, *segs[:k])
                if add(p + '.rs') or add(p + '/mod.rs'):
                    break
    return out


def syms_in(task, g):
    if (task, g) not in _SYM:
        _SYM[(task, g)] = hn.symbols_of(g, pins._show(task, g)[:400_000])
    return _SYM[(task, g)]


def touched(ls, text):
    """line numbers of an existing file whose text the command contains (anchors and copied context)"""
    return [i for i, l in enumerate(ls, 1) if len(l.strip()) >= 12 and l.strip() in text]


def def_line(ls, w):
    rx = re.compile(ko.DEF_RX % (re.escape(w), re.escape(w)))
    rx2 = re.compile(r'(?:exports\.|^\s*)' + re.escape(w) + r'\s*[:=(]')
    return next((i for i, l in enumerate(ls, 1) if rx.search(l)), None) or next((i for i, l in enumerate(ls, 1) if rx2.search(l)), None)


IMPORT_L = re.compile(r'^\s*(?:import\b|from\b|export\s+(?:\{|\*|type\s*\{)|use\b|pub\s+use\b|(?:const|let|var)\s+[^=]*=\s*require\()')
FUNC_L = re.compile(r'\b(?:def|func|function|fn)\b|=>|\)\s*\{\s*$')


def called(task, s, files, have):
    """functions that a changed file uses from modules it imports: near the changed lines, or named in the command"""
    text, rows = s['text'], []
    for f in (s['old'] + s['created'])[:6]:
        if not f.endswith(pins.SRC_EXT):
            continue
        old = f in s['old']
        src = pins._show(task, f) if old else text
        if not src or len(src) > 400_000:
            continue
        ls = src.split('\n')
        T = touched(ls, text) if old else []
        for g in imports_of(task, f, src, files)[:40]:
            if pins.is_test(g) or g in s['created'] or not g.endswith(pins.SRC_EXT):
                continue
            for w in syms_in(task, g):
                if (g, w) in have or w in KEYWORDS or w.startswith('__'):
                    continue
                rx = re.compile(r'(?<![\w$])' + re.escape(w) + r'(?![\w$])')
                incmd = bool(rx.search(text))
                if old:
                    own = re.compile(r'(?:def|func|function|fn|class|interface|type)\s+(?:\([^)]*\)\s*)?' + re.escape(w) + r'\b|^\s*(?:type\s+)?' + re.escape(w) + r'\s*,?\s*$')
                    at = [i for i, l in enumerate(ls, 1) if rx.search(l) and not IMPORT_L.match(l) and not own.search(l)]
                    if not at:
                        continue
                    site = min(at, key=lambda a: min((abs(a - t) for t in T), default=10 ** 6))
                    dist = min((abs(site - t) for t in T), default=10 ** 6)
                    if dist > 30 and not incmd:
                        continue
                    rows.append((not incmd, dist, g, w, f, site, ls[site - 1].strip()))
                elif incmd:
                    rows.append((False, 0, g, w, f, None, ''))
    cand, seen = [], set()
    for inc, dist, g, w, f, site, line in sorted(rows, key=lambda r: r[:4]):
        if (g, w) in seen or w in {x[3] for x in cand}:
            continue
        seen.add((g, w))
        gl = pins._show(task, g).split('\n')
        ln = def_line(gl, w)
        if ln:
            cand.append((inc, not FUNC_L.search(gl[ln - 1]), dist, w, g, ln, gl[ln - 1].strip(), f, site, line))
    out = []
    for inc, _, dist, w, g, ln, dl, f, site, line in sorted(cand, key=lambda r: r[:4])[:10]:
        use = f' {f}:{site} uses it: `{line[:120]}`' if site else f' The new file {f} imports this module.'
        out.append(dict(type='called', file=g, line=ln, symbol=w, text=f'{w} is defined here: `{dl[:150]}`.' + use))
    return out


# ------------------------------------------------------------------------------------------------ index: tests
def importers(task, f, files):
    """test files that import the source file f"""
    if f.endswith('.go'):
        return sorted(g for g in files if os.path.dirname(g) == os.path.dirname(f) and g.endswith('_test.go'))
    stem = os.path.splitext(os.path.basename(f))[0]
    if stem in ('index', 'mod', '__init__', 'main', 'lib'):
        stem = os.path.basename(os.path.dirname(f)) or stem
    if len(stem) < 3:
        return []
    out = []
    for g in pins._grep(task, stem, [], names_only=True, fixed=True)[:400]:
        if not pins.is_test(g) or not g.endswith(pins.SRC_EXT) or g == f:
            continue
        gs = pins._show(task, g)
        if f in imports_of(task, g, gs, files) or (g.endswith('.rs') and re.search(r'(?m)^\s*use\s+[^;\n]*\b' + re.escape(stem) + r'\b', gs)):
            out.append(g)
    return out


def tests_of(task, s, files):
    text, out = s['text'], []
    words = set(re.findall(r'[A-Za-z_]\w{4,}', text))
    T = {}
    for f in s['old'][:6]:
        if pins.is_test(f) or not f.endswith(pins.SRC_EXT):
            continue
        stem = os.path.splitext(os.path.basename(f))[0].lower()
        for g in importers(task, f, files)[:60]:
            e = T.setdefault(g, dict(of=[], stem=False))
            e['of'].append(f)
            e['stem'] = e['stem'] or (len(stem) >= 4 and stem in os.path.basename(g).lower())
    rows = []
    for g, e in T.items():
        ls = pins._show(task, g).split('\n')
        units = [(i + 1, next(x for x in m.groups() if x)) for i, l in enumerate(ls) for m in [kb.UNIT.match(l)] if m]
        if not units:
            continue
        scored = []
        for k, (ln, name) in enumerate(units):
            end = units[k + 1][0] if k + 1 < len(units) else min(len(ls), ln + 80)
            body = set(re.findall(r'[A-Za-z_]\w{4,}', '\n'.join(ls[ln - 1:min(end, ln + 80)])))
            scored.append((-len(body & words), ln, name))
        rows.append((not e['stem'], sum(x[0] for x in sorted(scored)[:5]), g, e, units, scored))
    for _, _, g, e, units, scored in sorted(rows, key=lambda r: r[:3])[:4]:
        top = sorted(sorted(scored)[:14], key=lambda x: x[1])
        out.append(dict(type='tests', file=g, line=units[0][0], symbol='', importer_of=e['of'],
                        text=f'{g} imports {", ".join(e["of"][:3])} and holds {len(units)} tests. Those that share most names with the command: ' + '; '.join(f'line {ln} `{name[:70]}`' for _, ln, name in top)))
    return out


# ------------------------------------------------------------------------------------------------ index: the changed function
DEFL = re.compile(r'^(\s*)(?:(?:export|default|public|private|protected|static|async|abstract|override|pub(?:\([^)]*\))?|unsafe|const)\s+)*'
                  r'(?:def|func|function\*?|fn|class|interface|impl|trait|struct|enum)\b\s*(?:\([^)]*\)\s*)?([A-Za-z_$][\w$]*)?'
                  r'|^(\s+)(?:(?:public|private|protected|static|async|override|get|set)\s+)*([A-Za-z_$][\w$]*)\s*(?:<[^>\n]*>)?\([^)\n]*\)\s*(?::\s*[^{\n]+)?\{\s*$'
                  r'|^(\s*)(?:(?:export\s+)?(?:const|let|var)\s+|(?:module\.)?exports\.)?([A-Za-z_$][\w$]*)\s*[:=]\s*(?:async\s+)?(?:function\b|\([^)\n]*\)\s*(?::[^=\n]+)?=>)')
EXIT = re.compile(r'^\s*(?:return\b|raise\b|throw\b|panic\(|process\.exit|sys\.exit)|\b(?:err|error)\w*\s*(?::=|=)[^=]|\bErr\(|\breject\(|\.err\s*=')


def _defs(ls):
    out = []
    for i, l in enumerate(ls, 1):
        m = DEFL.match(l)
        if not m:
            continue
        ind = next(x for x in (m.group(1), m.group(3), m.group(5)) if x is not None)
        name = m.group(2) or m.group(4) or m.group(6) or l.strip()[:40]
        if name in KEYWORDS:
            continue
        out.append((i, len(ind.expandtabs(4)), name))
    return out


def inside(task, s):
    """for each group of changed lines in an existing file: the enclosing definition, its exit lines, its neighbours"""
    text, out = s['text'], []
    for f in s['old'][:4]:
        if not f.endswith(pins.SRC_EXT) or pins.is_test(f):
            continue
        ls = pins._show(task, f).split('\n')
        T = touched(ls, text)
        if not T or len(T) > 0.6 * max(1, sum(1 for l in ls if len(l.strip()) >= 12)):
            continue
        groups, cur = [], [T[0]]
        for t in T[1:]:
            if t - cur[-1] > 25:
                groups.append(cur); cur = [t]
            else:
                cur.append(t)
        groups.append(cur)
        defs = _defs(ls)
        done = set()
        for g in sorted(groups, key=lambda g: -len(g))[:3]:
            mid = g[len(g) // 2]
            mind = len(ls[mid - 1]) - len(ls[mid - 1].lstrip())
            k = max((j for j, d in enumerate(defs) if d[0] == mid or (d[0] < mid and d[1] < max(mind, 1))), default=None)
            if k is None or defs[k][0] in done:
                continue
            start, ind, name = defs[k]
            done.add(start)
            end = next((d[0] - 1 for d in defs[k + 1:] if d[1] <= ind), len(ls))
            exits, seen = [], set()
            for i in range(start, min(end, start + 1500)):
                x = ls[i].strip()
                if EXIT.search(ls[i]) and x not in seen and len(x) > 5:
                    seen.add(x); exits.append((min(abs(i + 1 - t) for t in g), i + 1, x))
            more = len(exits) > 8
            exits = [f'line {i} `{x[:70]}`' for _, i, x in sorted(sorted(exits)[:8], key=lambda e: e[1])]
            prev = next((d for d in reversed(defs[:k]) if d[1] == ind), None)
            nxt = next((d for d in defs[k + 1:] if d[1] == ind), None)
            t = f'The command changes code inside `{name}` ({f}:{start}-{end}).'
            if exits:
                t += ' Lines in it that return or report an error' + (' (the 8 nearest to the change)' if more else '') + ': ' + '; '.join(exits) + '.'
            if prev or nxt:
                t += ' Defined beside it: ' + ', '.join(f'`{d[2]}` (line {d[0]})' for d in (prev, nxt) if d) + '.'
            out.append(dict(type='inside', file=f, line=start, symbol=name, text=t))
    return out[:4]


# ------------------------------------------------------------------------------------------------ script candidates
def scripted(task, s, store):
    """exact records about the command: a repeated block whose lines the command's text contains; a line that the
    command's text contains and that exists in only one of two near-copy files which the command both changes"""
    text, out = s['text'], []
    existing = [f for f in sorted(s['edits']) if f not in s['created'] and f.endswith(pins.SRC_EXT)]
    for f in existing[:6]:
        src = pins._show(task, f)
        if not src or len(src) > 400_000:
            continue
        ls = src.split('\n')
        groups = collections.defaultdict(list)
        for a, b, n, first in kb.dup_blocks(src):
            groups[(a, n, first)].append(b)
        for (a, n, first), bs in sorted(groups.items(), key=lambda x: (-x[0][1], x[0][0])):
            block = [l.strip() for l in ls[a - 1:a - 1 + n]]
            hit = [l for l in block if len(l) >= 8 and l in text]
            if len(hit) >= min(n, 3):
                again = ' and at '.join(f'lines {b}-{b + n - 1}' for b in bs[:4])
                out.append(dict(type='layout', file=f, line=a, symbol='', script=True,
                                text=f'{f}: lines {a}-{a + n - 1} occur again at {again} ({n} identical lines, starting `{first[:90]}`). The command\'s text contains these lines. A text replace of this block matches the first occurrence only.'))
    pairs = set()
    for r in store:
        if r['type'] == 'layout' and r['file'] in existing:
            m = re.match(r'(\S+) is a near copy of (\S+) \((\d+)% of lines shared\)', r['text'])
            if m and m.group(2) in s['edits'] and (m.group(1), m.group(2)) not in pairs:
                pairs.add((m.group(1), m.group(2)))
                A = pins._show(task, m.group(1)).split('\n')
                B = {x.strip() for x in pins._show(task, m.group(2)).split('\n')}
                only = [(i, l.strip()) for i, l in enumerate(A, 1) if len(l.strip()) > 8 and l.strip() not in B and l.strip() in text]
                if only:
                    out.append(dict(type='layout', file=m.group(1), line=only[0][0], symbol='', script=True,
                                    text=f'{m.group(1)} and {m.group(2)} are near copies ({m.group(3)}% of lines shared) and the command changes both. The command\'s text contains '
                                         + ' and '.join(f'`{l[:110]}` ({m.group(1)}:{i})' for i, l in only[:2]) + f', which does not occur in {m.group(2)}.'))
    return out[:5]


# ------------------------------------------------------------------------------------------------ index and packet
def index2(task, first_user, V, i):
    s = h2.state(task, V, i)
    text, edited = s['text'], set(s['old'])
    files = set(pins._files(task))
    store = ko.kb(task)
    words = set(re.findall(r'[A-Za-z_][\w]{3,}', text))
    out = ko.defined(task, text, s)
    have = {(r['file'], r['symbol']) for r in out}
    extra = inside(task, s) + called(task, s, files, have)
    tests = tests_of(task, s, files)
    scr = scripted(task, s, store)
    out += extra + tests + scr
    tfiles = {r['file'] for r in tests}
    dup_seen = {(r['file'], r['line']) for r in scr}
    scored = []
    for k, r in enumerate(store):
        if r['type'] == 'run':
            sc = 2
        else:
            infile = r['file'] in edited
            sym = bool(r['symbol']) and r['symbol'] in words
            sc = 4 * (infile and sym) + 2 * sym + 1 * infile
            if r['type'] == 'layout' and infile and not r['symbol']:
                sc += 3
                if (r['file'], r['line']) in dup_seen:
                    continue
            if r['type'] == 'convention' and (sym or infile):
                sc += 1
            if r['type'] == 'pin' and sc >= 2 and any(r['text'].startswith(t + ':') for t in tfiles):
                sc += 2                                   # a pin from a test file that imports a changed file
        if sc >= 2:
            scored.append((-sc, {'run': 3, 'layout': 0, 'convention': 1, 'pin': 2}[r['type']], k, r))
    per = collections.Counter()
    for _, _, _, r in sorted(scored, key=lambda x: x[:3]):
        if per[r['type']] < CAPS[r['type']] and len(out) < 80:
            per[r['type']] += 1; out.append(r)
    return out, s


def packet2(task, first_user, V, i, pid=''):
    recs, s = index2(task, first_user, V, i)
    page = td.clean(fn.page_of(first_user))
    L = [f'# Packet {pid}', f'TASK id for the views: {task}', '', '## Task statement', h2.task_text(first_user), '',
         '## Start page (the agent has it)', page[:3500] + (' ...[cut]' if len(page) > 3500 else ''), '', '## What the agent did before this step']
    for j, st in enumerate(V[:i], 1):
        if st.get('says'):
            L.append(f'[step {j}] agent: ' + td.clean(st['says'])[:260].replace('\n', ' '))
        for c in st['calls']:
            L.append(f'[step {j}] $ ' + h2._trim(td.clean(td.short_cmd(c['cmd'], False)), 380, 100).replace('\n', '\n    '))
            L.append(f'    -> rc={c.get("rc")}' + (' TIMED OUT' if c.get('to') else '') + '\n    ' + h2._trim(td.clean(hn.plain(c.get('out') or '')), 340, 200).replace('\n', '\n    '))
    st = V[i]
    L += ['', f'## Current step {i + 1} (not executed yet)']
    if st.get('thinks'):
        L.append('reasoning summary: ' + td.clean(st['thinks'])[:1200])
    if st.get('says'):
        L.append('agent: ' + td.clean(st['says'])[:800])
    L += ['command:', '```', td.clean('\n'.join(c['cmd'] for c in st['calls']))[:40000], '```', '',
          f'Existing files this command changes for the first time: {s["old"] or "none"}. New files it creates: {s["created"] or "none"}.', '',
          f'## INDEX: places related to this command ({len(recs)})']
    for r in recs:
        lim = 700 if r['type'] in ('called', 'tests', 'inside') or r.get('script') else 300
        L.append(f'- ({r["type"]}; {r["file"] or "repository"}{":" + str(r["line"]) if r["line"] else ""}{"; " + r["symbol"] if r["symbol"] else ""}) {td.clean(r["text"])[:lim]}')
    if not recs:
        L.append('- (nothing linked)')
    return '\n'.join(L), recs, s


# ------------------------------------------------------------------------------------------------ writers and the choice
INDEX_DOC = ('The index was built by scripts. Each line points at a place in the repository that is related to the command: where a name the command uses is defined (defined); '
             'the function the command changes, with its lines that return or report an error and the definitions beside it (inside); a function that a changed file uses from a module '
             'it imports (called); a test file that imports a changed file, with its test names (tests); a test that names a symbol the command touches (pin); the members a class '
             'defines, a block of lines that occurs twice in a file, a near-copy file (layout); a family of sibling classes or a registry of names (convention); a measured command '
             '(run). The index tells you where to look. It does not tell you what matters.')
ROLES = dict(
    calls='YOUR QUESTION (two other writers have other questions for the same step): what does the existing code that the command calls, overrides, wraps or imitates really do? '
          'Read the bodies of those functions and methods (the `defined` and `called` lines of the index). Look for what they return, change in place or leave unchanged, drop, '
          'fill in by default, or raise, where the code in the command assumes something else.',
    tests='YOUR QUESTION (two other writers have other questions for the same step): what do existing tests and neighbouring code require of the code the command writes? '
          'Read the tests that exercise the changed files (the `tests` and `pin` lines of the index) and the code beside the change (the `inside` lines: the other exit paths of the '
          'same function, sibling functions and classes, members of the same family or registry). Look for an assertion, an output format, an error-path habit, a constructor '
          'argument, a registration or a way checks run here that the neighbours all follow and the code in the command does not.',
    copies='YOUR QUESTION (two other writers have other questions for the same step): where else does the same or parallel code live? Look at repeated blocks, near-copy files, '
           'parallel implementations (versions, sync and async, platforms), re-export lists, generated files and documentation that mirror the changed code (the `layout` and '
           '`convention` lines of the index, and grep for the names the command changes). Look for a second place that the edit in the command would miss, hit by mistake, or leave '
           'inconsistent.')


def system_for(role):
    base = kt.SYSTEM_W
    a, b = base.index('The index was built by scripts'), base.index('Your job:')
    base = base[:a] + INDEX_DOC + '\n\n' + base[b:]
    return base.replace('Write no note for something the command already handles', ROLES[role] + '\n\nWrite no note for something the command already handles')


SYSTEM_C2 = '''You decide which notes a coding agent is shown. A coding agent works on a task in a real repository and is about to run the command in the packet. Three note writers, each with a different question, read the repository code around that command and wrote the notes marked [T..]. Lines marked [S..] were computed by a script from the repository files: a block of lines that occurs more than once in a file the command changes, or a line that exists in only one of two near-copy files, where the command's text contains those lines. The script lines are exact about the repository; whether they matter for this command is for you to decide. You see the packet (task statement, start page, what the agent did so far, the command, an index of related places) and the candidates.

Deliver a candidate only when all three hold:
1. It states how existing code, an existing test, a registry, a convention, or the way checks run here behaves.
2. The command as written goes against it or leaves out something it shows is required.
3. Nothing in the packet shows the agent already knows it.
Do not deliver a candidate that only confirms what the command already does, one that is about the same area without a conflict, or one you cannot check against the command. A delivered candidate costs the agent a step. Zero is a normal answer.

Several candidates may say the same thing; deliver at most one of them. Deliver at most 3.

Reply with one JSON object and nothing else: {"deliver": ["T1", "S1", ...]} using the candidate ids. For no delivery reply {"deliver": []}.'''


def write_roles(task, pkt, budget_s=None):
    with ThreadPoolExecutor(3) as ex:
        res = list(ex.map(lambda role: (role,) + kt.write(task, pkt, system_for(role), budget_s), ROLES))
    notes = [dict(n, role=role) for role, ns, _ in res for n in ns]
    return notes, {role: m for role, _, m in res}


def classify2(pkt, notes, scripts, attempts=3, timeout=300):
    meta = dict(secs=0.0, tokens=0, cost=0.0, error=None)
    if not notes and not scripts:
        return [], meta
    body = pkt + '\n\n## Candidates for this step\n' + '\n'.join(
        [f'[T{k}] {n["fact"]} ({n["where"]}) In the command: {n["conflict"]}' for k, n in enumerate(notes, 1)] + [f'[S{k}] {x}' for k, x in enumerate(scripts, 1)])
    mcp = oj.CWD + '/empty_mcp.json'
    os.makedirs(oj.CWD, exist_ok=True)
    if not os.path.exists(mcp):
        open(mcp, 'w').write('{"mcpServers":{}}')
    t0, keep = time.time(), []
    for attempt in range(attempts):
        try:
            r = subprocess.run([oj._bin(), '-p', '--model', oj.MODEL, '--tools', '', '--strict-mcp-config', '--mcp-config', mcp, '--disable-slash-commands',
                                '--exclude-dynamic-system-prompt-sections', '--setting-sources', 'local', '--no-chrome', '--no-session-persistence',
                                '--output-format', 'json', '--system-prompt', SYSTEM_C2], input=body, capture_output=True, text=True, timeout=timeout, cwd=oj.CWD)
            d = json.loads(r.stdout); u = d.get('usage') or {}
            meta.update(tokens=meta['tokens'] + (u.get('input_tokens') or 0) + (u.get('cache_creation_input_tokens') or 0) + (u.get('cache_read_input_tokens') or 0) + (u.get('output_tokens') or 0),
                        cost=meta['cost'] + (d.get('total_cost_usd') or 0.0), error=None)
            m = re.search(r'\{.*\}', d.get('result') or '', re.S)
            ids = [str(x) for x in ((json.loads(m.group(0)).get('deliver') or []) if m else [])]
            ok = lambda x: bool(re.match(r'^[TS]\d+$', x)) and 0 < int(x[1:]) <= (len(notes) if x[0] == 'T' else len(scripts))
            keep = [x for x in dict.fromkeys(ids) if ok(x)][:3]
            break
        except Exception as e:
            meta['error'] = type(e).__name__
    meta['secs'] = round(time.time() - t0, 1)
    return keep, meta


def decide(task, pkt, recs, budget_s=None):
    """one decision point: three writers, the script candidates, the choice. Shared by the offline test and the gateway."""
    scripts = [td.clean(r['text']) for r in recs if r.get('script')]
    notes, wm = write_roles(task, pkt, budget_s)
    keep, cm = classify2(pkt, notes, scripts, *((2, 150) if budget_s else ()))
    return dict(notes=notes, scripts=scripts, delivered=keep, writers=wm, classifier=cm)


def chosen(row):
    out = []
    for x in row['delivered']:
        k = int(x[1:]) - 1
        if x[0] == 'T':
            n = row['notes'][k]; out.append(f'- {n["fact"]} ({n["where"]}) In your command: {n["conflict"]}')
        else:
            out.append(f'- {row["scripts"][k]}')
    return out


# ------------------------------------------------------------------------------------------------ offline test
def _verdicts():
    V = {}
    for f in glob.glob(f'{ROOT}/out/hold_judge/verdicts/*.json'):
        d = json.load(open(f))
        for r in d['runs']:
            V[(d['task'], r['seed'])] = r
    return V


def _points(task, seed):
    import hold_judge as hj
    tr, fu, VV = hj.view(task, seed)
    return [i + 1 for i in range(len(VV)) if (lambda st: st['old'] or st['created'])(h2.state(task, VV, i))]


def sample2():
    import hold_judge as hj
    os.makedirs(OUT, exist_ok=True)
    R = hj.R
    half = set(json.load(open(R + '/half_heldout10_tasks.json')) + json.load(open(R + '/half_dev13_tasks.json')))
    flat = [n for n in json.load(open(f'{ROOT}/out/hold_judge/needs_flat.json')) if n['task'] not in half]
    V = _verdicts()
    by = {}
    for (t, s), r in V.items():
        for n in r.get('needs') or []:
            by[(t, s, n['what'])] = n.get('needed_by_step')
    rng = random.Random(1126)
    pts, items = {}, []

    def add(n, k):
        key = (n['task'], n['seed'])
        if key not in pts:
            pts[key] = _points(*key)
        b = by.get((n['task'], n['seed'], n['what']))
        ok = [p for p in pts[key] if b is None or p <= b]
        if not ok:
            return False
        p = ok if n['decisive'] else sorted({ok[0], ok[-1]})
        items.append(dict(id=f'F{k:02d}', kind='need', decisive=bool(n['decisive']), type=n['type'], task=n['task'], seed=n['seed'], what=n['what'], where=n['where'], by=b, points=p))
        return True
    k = 1
    skipped = 0
    for n in sorted((n for n in flat if n['decisive']), key=lambda n: (n['task'], n['seed'], n['what'])):
        if add(n, k):
            k += 1
        else:
            skipped += 1
    for typ, cnt in (('B', 3), ('T', 3), ('C', 2), ('S', 2)):
        pool = sorted((n for n in flat if not n['decisive'] and n['type'] == typ), key=lambda n: (n['task'], n['seed'], n['what']))
        rng.shuffle(pool)
        got = 0
        for n in pool:
            if got < cnt and add(n, k):
                k += 1; got += 1
    P = {}
    for l in open(f'{ROOT}/out/hold_judge/points.jsonl'):
        r = json.loads(l); P[(r['task'], r['seed'])] = r['reward']
    clean = sorted(key for key in V if key[0] not in half and P.get(key) == 1 and not (V[key].get('needs') or []))
    for j, (t, s) in enumerate(rng.sample(clean, min(5, len(clean))), 1):
        p = _points(t, s)
        if p:
            items.append(dict(id=f'G{j:02d}', kind='control', decisive=False, type='-', task=t, seed=s, what='', where='', by=None, points=[p[0]]))
    json.dump(items, open(OUT + '/sample_fresh.json', 'w'), indent=0)
    calls = {(i['task'], i['seed'], p) for i in items for p in i['points']}
    print('items', len(items), '| decisive', sum(i['decisive'] for i in items), f'(without a decision point: {skipped})', '| controls', sum(i['kind'] == 'control' for i in items),
          '| distinct calls', len(calls), '| tasks', len({i['task'] for i in items}))
    for i in items:
        print(f'  {i["id"]} {i["kind"]:7s} {"D" if i["decisive"] else "-"} {i["type"]} {i["task"][:34]:34s} s{i["seed"]} by {i["by"]} points {i["points"]} | {i["what"][:70]}')


def check(sample):
    """no model: does the index of each point cite the lines of the lacking fact (within 15 lines)?"""
    import hold_judge as hj
    items = [i for i in json.load(open(sample)) if i['kind'] == 'need']
    tot = collections.Counter()
    for it in items:
        spans = [(m.group(1), int(m.group(2)), int(m.group(3) or m.group(2))) for m in re.finditer(r'([\w./@-]+\.(?:go|ts|tsx|js|py|rs|md)):(\d+)(?:-(\d+))?', it['where'])]
        fl = {m.group(0) for m in re.finditer(r'[\w./@-]+\.(?:go|ts|tsx|js|py|rs|md)', it['where'])}
        tr, fu, V = hj.view(it['task'], it['seed'])
        best = (0, '')
        for p in it['points']:
            recs, s = index2(it['task'], fu, V, p - 1)
            for r in recs:
                t = f'{r["file"]}:{r["line"]} ' + r['text']
                for f, a, b in spans:
                    base = os.path.basename(f)
                    nums = [int(n) for n in re.findall(re.escape(base) + r':(\d+)', t)] + ([r['line']] if r['file'].endswith(f) and r['line'] else [])
                    nums += [int(n) for n in re.findall(r'line (\d+)', r['text'])] if r['file'].endswith(f) else []
                    if any(a - 15 <= n <= b + 15 for n in nums):
                        best = max(best, (2, f'step {p} {r["type"]}: {r["text"][:110]}'))
                if best[0] < 1 and any(r['file'].endswith(f) or os.path.basename(f) in r['text'] for f in fl):
                    best = (1, f'step {p} {r["type"]}: file only')
        tot[best[0]] += 1
        print(f'{it["id"]} {"D" if it["decisive"] else "-"} {it["task"][:28]:28s} {["no pointer", "file only", "LINES"][best[0]]:10s} {td.clean(best[1])[:150]}')
    print('lines', tot[2], '| file only', tot[1], '| no pointer', tot[0], '| of', len(items))


def run(tag, sample):
    import hold_judge as hj
    os.makedirs(OUT, exist_ok=True)
    items = json.load(open(sample))
    calls = sorted({(i['task'], i['seed'], p) for i in items for p in i['points']})
    path = f'{OUT}/calls_{tag}.jsonl'
    done = set()
    if os.path.exists(path):
        for l in open(path):
            d = json.loads(l)
            if not d['classifier']['error'] and not all(m['error'] for m in d['writers'].values()):
                done.add((d['task'], d['seed'], d['step']))

    def one(c):
        t, s_, p = c
        tr, fu, V = hj.view(t, s_)
        pkt, recs, st = packet2(t, fu, V, p - 1, f'{t}__s{s_}__step{p}')
        open(f'{OUT}/pkt2_{t}__s{s_}__step{p}.md', 'w').write(pkt)
        row = decide(t, pkt, recs)
        row.update(task=t, seed=s_, step=p, n_index=len(recs), kinds=dict(collections.Counter(r['type'] for r in recs)), pkt_chars=len(pkt))
        return row
    todo = [c for c in calls if c not in done]
    print(f'{tag}: calls {len(calls)}, to do {len(todo)}', flush=True)
    with ThreadPoolExecutor(3) as ex, open(path, 'a') as fh:
        for d in ex.map(one, todo):
            fh.write(json.dumps(d) + '\n'); fh.flush()
            w = d['writers']
            print(f'  {d["task"][:30]:30s} s{d["seed"]} step {d["step"]:2d} index {d["n_index"]:2d} notes {len(d["notes"])} script {len(d["scripts"])} delivered {d["delivered"]} '
                  f'terra ${sum(m["cost"] for m in w.values()):.3f} {max(m["secs"] for m in w.values())}s err {[m["error"] for m in w.values() if m["error"]]} {d["classifier"]["error"]}', flush=True)
    D = _rows(tag)
    print('points', len(D), '| notes', sum(len(d['notes']) for d in D.values()), '| script candidates', sum(len(d['scripts']) for d in D.values()),
          '| delivered', sum(len(d['delivered']) for d in D.values()), '| terra $%.2f' % sum(m['cost'] for d in D.values() for m in d['writers'].values()),
          '| Opus $%.2f' % sum(d['classifier']['cost'] for d in D.values()), '| errors', sum(1 for d in D.values() if d['classifier']['error'] or any(m['error'] for m in d['writers'].values())))


def _rows(tag):
    D = {}
    for l in open(f'{OUT}/calls_{tag}.jsonl'):
        d = json.loads(l); D[(d['task'], d['seed'], d['step'])] = d
    return D


def judge_input(tag, sample):
    items = json.load(open(sample)); D = _rows(tag); V = _verdicts()
    rng = random.Random(2600 + len(tag)); key = dict(items={}, needs={}); L = []
    runs = sorted({(i['task'], i['seed']) for i in items})
    for k, (t, s) in enumerate(runs, 1):
        rid = f'r{k:02d}'
        L += [f'## RUN {rid}  task {t}', 'LACKING FACTS of this run:']
        needs = V[(t, s)].get('needs') or []
        for j, n in enumerate(needs, 1):
            key['needs'][f'{t}|{s}|{n["what"]}'] = f'{rid}-N{j}'
            L.append(f'[{rid}-N{j}] {n["what"]} (where: {n.get("where")})')
        if not needs:
            L.append('(none listed)')
        cand = []
        for p in sorted({p for i in items if (i['task'], i['seed']) == (t, s) for p in i['points']}):
            d = D.get((t, s, p)) or {}
            cand += [(p, 'T', j, f'{n["fact"]} ({n["where"]}) In the command: {n["conflict"]}') for j, n in enumerate(d.get('notes', []), 1)]
            cand += [(p, 'S', j, x) for j, x in enumerate(d.get('scripts', []), 1)]
        rng.shuffle(cand)
        L.append('CANDIDATES:')
        for j, (p, kind, idx, text) in enumerate(cand, 1):
            xid = f'{rid}-X{j}'
            d = D[(t, s, p)]
            key['items'][xid] = dict(task=t, seed=s, step=p, cid=f'{kind}{idx}', delivered=f'{kind}{idx}' in d['delivered'], role=(d['notes'][idx - 1]['role'] if kind == 'T' else 'script'))
            L.append(f'- [{xid}] (step {p}) {text}')
        if not cand:
            L.append('- (no candidate was written)')
        L.append('')
    open(f'{OUT}/judge_{tag}_input.md', 'w').write('\n'.join(L))
    json.dump(key, open(f'{OUT}/judge_{tag}_key.json', 'w'))
    print('written', f'{OUT}/judge_{tag}_input.md', len('\n'.join(L)), 'chars |', len(runs), 'runs |', len(key['items']), 'candidates')


def score(tag, sample):
    items = json.load(open(sample)); D = _rows(tag)
    key = json.load(open(f'{OUT}/judge_{tag}_key.json'))
    V = {v['id']: v for v in json.load(open(f'{OUT}/judge_{tag}_verdict.json'))}
    rank = {'stated': 2, 'near': 1}; name = {2: 'stated', 1: 'near', 0: 'absent'}
    need = [i for i in items if i['kind'] == 'need']; ctrl = [i for i in items if i['kind'] == 'control']
    bestd, bestw = collections.Counter(), collections.Counter()
    prec, roles = collections.Counter(), collections.defaultdict(collections.Counter)
    for xid, k in key['items'].items():
        v = V.get(xid) or {}
        lab = rank.get(str(v.get('verdict', 'no')).lower(), 0) if v.get('need') else 0
        if v.get('need'):
            bestw[v['need']] = max(bestw[v['need']], lab)
            if k['delivered']:
                bestd[v['need']] = max(bestd[v['need']], lab)
        roles[k['role']]['written'] += 1; roles[k['role']]['stated'] += lab == 2
        if k['delivered']:
            roles[k['role']]['delivered'] += 1; roles[k['role']]['delivered stated'] += lab == 2
            is_ctrl = any((i['task'], i['seed']) == (k['task'], k['seed']) for i in ctrl)
            prec[('control' if is_ctrl else 'need runs', name[lab])] += 1
    nid = lambda i: key['needs'].get(f'{i["task"]}|{i["seed"]}|{i["what"]}')
    for label, B in (('delivered', bestd), ('written (before the choice)', bestw)):
        a = collections.Counter(name[B[nid(i)]] for i in need); d = collections.Counter(name[B[nid(i)]] for i in need if i['decisive'])
        print(f'{label:28s} all {len(need)}: stated {a["stated"]} near {a["near"]} absent {a["absent"]} | decisive {sum(i["decisive"] for i in need)}: stated {d["stated"]} near {d["near"]} absent {d["absent"]}')
    nd = sum(len(d['delivered']) for d in D.values())
    cd = [len((D.get((i['task'], i['seed'], i['points'][0])) or {}).get('delivered', [])) for i in ctrl]
    print(f'delivered {nd} at {len(D)} points = {nd / max(1, len(D)):.2f} per call; control points: {cd}')
    tot = sum(prec.values())
    hit = prec[('need runs', 'stated')]
    print(f'precision: {hit} of {tot} delivered candidates state a lacking fact of their run ({100 * hit / max(1, tot):.0f}%); near {prec[("need runs", "near")]}; '
          f'in need runs without a match {prec[("need runs", "absent")]}; in control runs {sum(v for (g, _), v in prec.items() if g == "control")}')
    print('by source:', {r: dict(c) for r, c in roles.items()})
    print('terra $%.2f | Opus choice $%.2f (%d tokens)' % (sum(m['cost'] for d in D.values() for m in d['writers'].values()), sum(d['classifier']['cost'] for d in D.values()), sum(d['classifier']['tokens'] for d in D.values())))
    for i in need:
        print(f'  {i["id"]} {"D" if i["decisive"] else "-"} {i["type"]} {i["task"][:28]:28s} delivered {name[bestd[nid(i)]]:7s} written {name[bestw[nid(i)]]:7s} | {i["what"][:80]}')


if __name__ == '__main__':
    cmd = ARGV[0] if ARGV else ''
    if cmd == 'sample2':
        sample2()
    elif cmd == 'check':
        check(ARGV[1] if len(ARGV) > 1 else OLD_SAMPLE)
    elif cmd in ('run', 'judge-input', 'score'):
        {'run': run, 'judge-input': judge_input, 'score': score}[cmd](ARGV[1], ARGV[2] if len(ARGV) > 2 else OLD_SAMPLE)
    else:
        print(__doc__)
