#!/usr/bin/env python3
"""kb2_build.py -- the second knowledge store: four classes taken by script, no model (2026-11-25, docs 8.37).

Plan (11-25): build the classes that scripts can take, check offline, then run with Opus 5.5 as the
decision maker on the half task set; the behaviour class (taken on demand by a strong model) is the next level.
Classes come from the reading of docs 8.31 (154 lacking facts) and the related work summary of docs 8.36.

  run         how checks run here. measured: the container probe records (runcard_probe2_records_v2.json).
              static: the lines of configuration files that govern running checks (package.json scripts and packageManager,
              tsconfig include/references, pytest addopts / xfail_strict / testpaths, coverage thresholds, rustfmt and
              eslint settings, format scripts, Makefile test targets), copied as they stand.
  pin         what an existing test, snapshot or doc check asserts about a source symbol: for every test unit, the
              assertion lines, filed under each source symbol the unit names (symbol index out/reb_symbol_index); plus
              the constraint table rows of reb_static (public-surface tests, golden files, doctests, generated files).
  layout      per source file: the members each class defines with their lines; blocks of 4 or more lines that occur
              twice in the file; files that are near copies of another file.
  convention  families: classes sharing a base (or implementations of one trait) and the methods all members define;
              module-level collections of names (registries); directory families and their hub from reb_static.
Every record: {ref, type, file, line, symbol, text, evidence, source}. Text states what is there; no instruction.

CONTINUE LINE, written before the first build: on the half task set the readers listed 55 lacking facts of these four
classes (run 32, pin 12, convention 6, layout 5; 6 of them decisive). An independent judge marks, for each, whether the
new store states it. The run with an agent starts only if the store states at least 22 of the 55 (40%) and at least 3
of the 6 decisive ones. The first store stated 3 of the 55. Below the line: stop and report.
Usage: python3 reb_obtain/kb2_build.py TASKS.json [TASKS.json ...]      -> out/reb_kb2/<task>.json
"""
import os, re, sys, ast, json, hashlib, collections

ARGV = sys.argv[1:]; sys.argv = [sys.argv[0]]
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pins
import hold_notes as hn
from common import ROOT

OUT = f'{ROOT}/out/reb_kb2'
STATIC = f'{ROOT}/out/reb_static'
PROBE = json.load(open(f'{ROOT}/out/runcard_probe2_records_v2.json'))['records']
ASSERT = re.compile(r'\bassert\w*\b|expect\(|\.to(Be|Equal|StrictEqual|Match|Throw|Contain|HaveLength)\w*\(|t\.(Error|Fatal|Errorf|Fatalf)\(|assert_eq!|assert!|assert_ne!|require\.\w+\(|should\.|\bEqual\(|pytest\.raises|toMatchSnapshot|toMatchInlineSnapshot')
UNIT = re.compile(r'^\s*(?:async\s+)?def\s+(test\w*)\s*\(|^func\s+(Test\w+)\s*\(|^\s*(?:it|test)(?:\.\w+)*\(\s*[\'"`]([^\'"`]{3,90})|^\s*(?:pub\s+)?(?:async\s+)?fn\s+(\w+)\s*\(')
MAXB = 400_000


def ref(*parts):
    return hashlib.sha1('|'.join(str(p) for p in parts).encode()).hexdigest()[:6]


def rec(R, typ, file, line, symbol, text, evidence, source):
    text = ' '.join(str(text).split())[:420]
    R.append(dict(ref=ref(typ, file, line, symbol, text[:80]), type=typ, file=file or '', line=line, symbol=symbol or '', text=text, evidence=evidence, source=source))


def show(task, f):
    s = pins._show(task, f)
    return s if len(s) <= MAXB else ''


# ------------------------------------------------------------------------------------------------ run
def run_records(task, files, R):
    for r in PROBE.get(task) or []:
        if r.get('kind') != 'harness':
            rec(R, 'run', '', None, '', r['text'], 'container probe (measured)', 'measured')
    for f in files:
        b = os.path.basename(f)
        depth = f.count('/')
        if b == 'package.json' and depth <= 3 and 'node_modules' not in f:
            try:
                d = json.loads(show(task, f))
            except Exception:
                continue
            sc = d.get('scripts') or {}
            keep = {k: v for k, v in sc.items() if re.search(r'test|build|lint|check|type|format|prepare|ci', k)}
            if keep:
                rec(R, 'run', f, None, '', f'{f} scripts: ' + '; '.join(f'`{k}` = `{str(v)[:90]}`' for k, v in list(keep.items())[:9])
                    + ('' if 'test' in sc else '. There is no `test` script.'), f, 'static')
            if d.get('packageManager'):
                rec(R, 'run', f, None, '', f'{f} pins the package manager: packageManager = "{d["packageManager"]}".', f, 'static')
        elif re.match(r'tsconfig.*\.json$', b) and depth <= 3:
            s = show(task, f)
            if re.search(r'"include"\s*:\s*\[\s*\]', s):
                refs = re.findall(r'"path"\s*:\s*"([^"]+)"', s)
                rec(R, 'run', f, None, '', f'{f} has "include": [] and only project references ({", ".join(refs[:5]) or "none"}); `tsc -p {f}` type-checks no files by itself.', f, 'static')
        elif b in ('setup.cfg', 'pytest.ini', 'tox.ini', 'pyproject.toml') and depth <= 1:
            s = show(task, f)
            for key in ('addopts', 'xfail_strict', 'testpaths', 'fail_under', 'filterwarnings'):
                m = re.search(r'(?m)^\s*' + key + r'\s*=\s*(.+(?:\n[ \t]+.+)*)', s)
                if m:
                    ln = s[:m.start()].count('\n') + 1
                    rec(R, 'run', f, ln, key, f'{f}:{ln} sets {key} = {" ".join(m.group(1).split())[:260]}', f'{f}:{ln}', 'static')
        elif re.match(r'(vitest|jest|vite)\.config\.\w+$', b) and depth <= 3:
            s = show(task, f)
            m = re.search(r'(thresholds?|coverageThreshold)\s*:\s*\{[^}]*\}', s, re.S)
            if m:
                ln = s[:m.start()].count('\n') + 1
                rec(R, 'run', f, ln, 'coverage', f'{f}:{ln} sets coverage thresholds: {" ".join(m.group(0).split())[:240]}', f'{f}:{ln}', 'static')
        elif b in ('.rustfmt.toml', 'rustfmt.toml') and depth <= 1:
            rec(R, 'run', f, 1, '', f'{f} holds: {" ".join(show(task, f).split())[:260]}', f, 'static')
        elif re.match(r'\.eslintrc(\.\w+)?$|eslint\.config\.\w+$', b) and depth <= 2:
            s = show(task, f)
            m = re.search(r'extends[\'"]?\s*[:=]\s*(\[[^\]]*\]|[\'"][^\'"]+[\'"])', s, re.S)
            m2 = re.findall(r'plugin:[\w@/-]+', s)
            if m or m2:
                rec(R, 'run', f, None, '', f'{f} extends {" ".join((m.group(1) if m else ", ".join(sorted(set(m2)))).split())[:200]}', f, 'static')
        elif (f.startswith('scripts/') and re.search(r'format|lint|test|check|build', b) and b.endswith('.sh')) or (b == 'Makefile' and depth <= 1):
            s = show(task, f)
            lines = [(i, l) for i, l in enumerate(s.split('\n'), 1) if re.search(r'\b(pytest|ruff|black|go test|cargo (test|fmt|check|clippy)|vitest|jest|tsc|eslint|mypy|sed -i|-n \d+|xdist|-j ?\d+)\b', l) and not l.strip().startswith('#')]
            if lines:
                rec(R, 'run', f, lines[0][0], '', f'{f} runs: ' + '; '.join(f'line {i}: `{l.strip()[:110]}`' for i, l in lines[:5]), f, 'static')


# ------------------------------------------------------------------------------------------------ pins
def pin_records(task, files, R):
    idx = hn.sym_index(task)
    by = collections.defaultdict(list)
    word = re.compile(r'[A-Za-z_][\w]{4,}')
    for f in files:
        if not pins.is_test(f) or not f.endswith(pins.SRC_EXT):
            continue
        ls = show(task, f).split('\n')
        units = [(i, next(g for g in m.groups() if g)) for i, l in enumerate(ls) for m in [UNIT.match(l)] if m]
        for k, (i, name) in enumerate(units):
            end = units[k + 1][0] if k + 1 < len(units) else min(len(ls), i + 80)
            body = ls[i:min(end, i + 80)]
            asserts = [(i + j + 1, x.strip()) for j, x in enumerate(body) if ASSERT.search(x) and len(x.strip()) > 12]
            if not asserts:
                continue
            for w in set(word.findall('\n'.join(body))):
                defs = idx.get(w)
                if not defs or len(defs) > hn.MAX_DEF:
                    continue
                own = [a for a in asserts if w in a[1]]
                ln, text = (own or asserts)[0]
                lit = bool(re.search(r'[\'"`][^\'"`]{2,}[\'"`]|\b\d+\b', text))
                for d in defs:
                    if not pins.is_test(d):
                        by[(d, w)].append((-(2 * bool(own) + lit), f, ln, name, text))
    for (d, w), rows in by.items():
        seen = set()
        for _, f, ln, name, text in sorted(rows)[:4]:
            if (f, ln) in seen:
                continue
            seen.add((f, ln))
            rec(R, 'pin', d, None, w, f'{f}:{ln} (test `{name[:60]}`) asserts: `{text[:230]}`', f'{f}:{ln}', 'static')
    p = f'{STATIC}/constraints.{task}.jsonl'
    if os.path.exists(p):
        for l in open(p):
            try:
                r = json.loads(l)
            except Exception:
                continue
            if r.get('slot') in ('enum_test', 'golden', 'doctest', 'generated', 'typecheck_test'):
                c = r.get('content') or {}
                if not isinstance(c, dict):
                    continue
                aslist = lambda v: list(v) if isinstance(v, (list, tuple, dict)) else ([v] if v else [])
                lines = aslist(c.get('lines') or c.get('ci_lines'))[:4]
                fl = [str(x) for x in aslist(c.get('files') or c.get('generated_files'))][:6]
                if lines or fl:
                    rec(R, 'pin', (fl or [''])[0], None, r['slot'], f'{r["slot"]}: files {", ".join(fl) or "-"}' + ('; lines: ' + ' | '.join(str(x)[:150] for x in lines) if lines else ''),
                        'constraint table (git grep at the base commit)', 'static')


# ------------------------------------------------------------------------------------------------ layout and conventions
CLS_JS = re.compile(r'^\s*(?:export\s+)?(?:default\s+)?(?:abstract\s+)?class\s+([A-Za-z_$][\w$]*)(?:\s*<[^>{]*>)?(?:\s+extends\s+([A-Za-z_$][\w$.]*))?')
METH_JS = re.compile(r'^\s{2,}(?:(?:public|private|protected|static|async|readonly|override|abstract|get|set)\s+)*(#?[A-Za-z_$][\w$]*)\s*(?:<[^>()]*>)?\(')
IMPL_RS = re.compile(r'^\s*impl(?:<[^>]*>)?\s+(?:([\w:]+)(?:<[^>]*>)?\s+for\s+)?([\w:]+)')
FN_RS = re.compile(r'^\s*(?:pub(?:\([^)]*\))?\s+)?(?:async\s+)?(?:const\s+)?fn\s+(\w+)')
METH_GO = re.compile(r'^func\s+\(\s*\w*\s*\*?\s*(\w+)[^)]*\)\s+(\w+)\s*\(')
JS_KW = {'if', 'for', 'while', 'switch', 'catch', 'return', 'function', 'super', 'constructor'}


def classes_of(f, text):
    """[(class name, base or trait, line, [(member, line)])]"""
    out = []
    if f.endswith('.py'):
        try:
            tree = ast.parse(text)
        except Exception:
            return out
        for n in ast.walk(tree):
            if isinstance(n, ast.ClassDef):
                bases = [getattr(b, 'id', None) or getattr(b, 'attr', None) for b in n.bases]
                mem = [(m.name, m.lineno) for m in n.body if isinstance(m, (ast.FunctionDef, ast.AsyncFunctionDef))]
                out.append((n.name, next((b for b in bases if b), None), n.lineno, mem))
    elif f.endswith(hn.JS_EXT):
        ls = text.split('\n'); cur = None
        for i, l in enumerate(ls, 1):
            m = CLS_JS.match(l)
            if m:
                cur = (m.group(1), m.group(2), i, []); out.append(cur); continue
            if cur and l.startswith('}'):
                cur = None
            elif cur:
                m = METH_JS.match(l)
                if m and m.group(1) not in JS_KW and re.match(r'^\s{2,4}\S', l):
                    cur[3].append((m.group(1), i))
    elif f.endswith('.rs'):
        ls = text.split('\n'); cur = None
        for i, l in enumerate(ls, 1):
            m = IMPL_RS.match(l)
            if m and '{' in l:
                cur = (m.group(2), m.group(1), i, []); out.append(cur); continue
            if cur and l.startswith('}'):
                cur = None
            elif cur:
                m = FN_RS.match(l)
                if m:
                    cur[3].append((m.group(1), i))
    elif f.endswith('.go'):
        by = collections.OrderedDict()
        for i, l in enumerate(text.split('\n'), 1):
            m = METH_GO.match(l)
            if m:
                by.setdefault(m.group(1), []).append((m.group(2), i))
        out = [(t, None, mem[0][1], mem) for t, mem in by.items()]
    return out


def dup_blocks(text, k=4):
    """[(start a, start b, length, first line)]: runs of k or more lines that occur twice in the file"""
    ls = text.split('\n')
    key = [re.sub(r'\s+', '', l) for l in ls]
    ok = [len(x) >= 10 and not re.match(r'^(import|from|use|#include|//|#|\*|/\*)', x) for x in key]
    first, pairs = {}, {}
    for i in range(len(ls) - k + 1):
        if not all(ok[i:i + k]):
            continue
        h = '\n'.join(key[i:i + k])
        if h in first and i - first[h] >= k:
            pairs[(first[h], i)] = k
        else:
            first.setdefault(h, i)
    out, used = [], set()
    for (a, b) in sorted(pairs):
        if (a - 1, b - 1) in pairs or (a, b) in used:
            continue
        n = k
        while (a + n - k + 1, b + n - k + 1) in pairs:
            n += 1
        out.append((a + 1, b + 1, n, ls[a].strip()))
    return out


REG_PY = re.compile(r'^([A-Z][A-Z0-9_]{3,}|__all__)\s*(?::[^=]+)?=\s*[\[\(\{]')
REG_JS = re.compile(r'^\s*(?:export\s+)?const\s+([A-Za-z_$][\w$]{3,})\s*(?::[^=]+)?=\s*[\[\{]')
REG_GO = re.compile(r'^\s*(?:var\s+)?(\w{4,})\s*=\s*(?:\[\]\w+|map\[[^\]]+\][\w.*\[\]]+)\s*\{')


def registries(f, text):
    ls = text.split('\n'); out = []
    rx = REG_PY if f.endswith('.py') else REG_JS if f.endswith(hn.JS_EXT) else REG_GO if f.endswith('.go') else None
    if not rx:
        return out
    for i, l in enumerate(ls):
        m = rx.match(l)
        if not m:
            continue
        body = '\n'.join(ls[i:i + 60])
        end = re.search(r'(?m)^[\]\)\}]', body[len(l):])
        body = body[:len(l) + (end.start() if end else 800)]
        items = re.findall(r'[\'"`]([\w./:@ -]{2,40})[\'"`]', body)
        if len(items) >= 4:
            out.append((m.group(1), i + 1, len(items), items[:7]))
    return out


def layout_convention_records(task, files, R):
    fam = collections.defaultdict(list)                       # base or trait -> [(class, file, line, member names)]
    by_base = collections.defaultdict(list)
    for f in files:
        if not f.endswith(pins.SRC_EXT) or pins.is_test(f):
            continue
        text = show(task, f)
        if not text:
            continue
        by_base[os.path.basename(f)].append(f)
        for name, base, line, mem in classes_of(f, text):
            if len(mem) >= 2:
                rec(R, 'layout', f, line, name, f'{name} ({f}:{line}) defines: ' + ', '.join(f'{m} (line {ln})' for m, ln in mem[:40]), f'{f}:{line}', 'static')
            dup = [m for m, c in collections.Counter(m for m, _ in mem).items() if c > 1]
            if dup:
                rec(R, 'layout', f, line, name, f'{name} ({f}:{line}) defines these names more than once: ' + ', '.join(f'{m} (lines {", ".join(str(ln) for x, ln in mem if x == m)})' for m in dup[:6]) + '. The last definition wins.', f'{f}:{line}', 'static')
            if base:
                fam[base].append((name, f, line, {m for m, _ in mem}))
        for a, b, n, first in dup_blocks(text)[:6]:
            rec(R, 'layout', f, a, '', f'{f}: lines {a}-{a + n - 1} occur again at lines {b}-{b + n - 1} ({n} identical lines, starting `{first[:90]}`). A text replace of this block matches the first occurrence.', f'{f}:{a}', 'static')
        for name, line, n, items in registries(f, text):
            rec(R, 'convention', f, line, name, f'{name} ({f}:{line}) is a collection of {n} names: {", ".join(items)}' + (' ...' if n > len(items) else ''), f'{f}:{line}', 'static')
    for base, mem in fam.items():
        if len(mem) < 3:
            continue
        common = [m for m, c in collections.Counter(x for _, _, _, ms in mem for x in ms).items() if c >= max(3, 0.8 * len(mem)) and not m.startswith('__init')]
        if common:
            text = (f'{len(mem)} classes extend or implement {base} (for example ' + ', '.join(f'{n} at {f}:{ln}' for n, f, ln, _ in mem[:4]) + f'). '
                    + 'Nearly all of them define: ' + ', '.join(sorted(common)[:14]) + '.')
            for n, f, ln, ms in mem[:40]:
                rec(R, 'convention', f, ln, base, text, f'{f}:{ln}', 'static')
    for b, fs in by_base.items():                               # near copies: same file name in two directories
        if 2 <= len(fs) <= 4:
            for i in range(len(fs)):
                for j in range(i + 1, len(fs)):
                    A, B = show(task, fs[i]).split('\n'), show(task, fs[j]).split('\n')
                    if min(len(A), len(B)) < 25:
                        continue
                    sa, sb = {x.strip() for x in A if len(x.strip()) > 8}, {x.strip() for x in B if len(x.strip()) > 8}
                    same = len(sa & sb) / max(1, min(len(sa), len(sb)))
                    if same >= 0.6:
                        only_a = [x.strip() for x in A if len(x.strip()) > 8 and x.strip() not in sb][:3]
                        only_b = [x.strip() for x in B if len(x.strip()) > 8 and x.strip() not in sa][:3]
                        for me, other, mine, theirs in ((fs[i], fs[j], only_a, only_b), (fs[j], fs[i], only_b, only_a)):
                            rec(R, 'layout', me, None, '', f'{me} is a near copy of {other} ({round(100 * same)}% of lines shared). Lines only in {me}: ' + ' | '.join(f'`{x[:80]}`' for x in mine)
                                + f'. Lines only in {other}: ' + ' | '.join(f'`{x[:80]}`' for x in theirs) + '.', f'{me} vs {other}', 'static')
    p = f'{STATIC}/families.{task}.jsonl'
    if os.path.exists(p):
        for l in open(p):
            try:
                r = json.loads(l)
            except Exception:
                continue
            c = r.get('content') or {}
            if isinstance(c, dict) and c.get('dir') and c.get('hubs'):
                hubs = list(c['hubs'])[:3]
                c['members'] = list(c.get('members') or [])
                rec(R, 'convention', str(c['dir']), None, 'family', f'Directory {c["dir"]} holds {len(c.get("members") or [])} sibling members ({", ".join(str(m) for m in (c.get("members") or [])[:6])}). '
                    + 'Registered in: ' + '; '.join(str(h)[:120] for h in hubs) + '.', 'family table (git at the base commit)', 'static')


def build(task):
    files = list(pins._files(task))
    R = []
    run_records(task, files, R)
    pin_records(task, files, R)
    layout_convention_records(task, files, R)
    seen, out = set(), []
    for r in R:
        if r['ref'] not in seen:
            seen.add(r['ref']); out.append(r)
    os.makedirs(OUT, exist_ok=True)
    json.dump(dict(task=task, base=pins._tasks()[task]['base'], records=out), open(f'{OUT}/{task}.json', 'w'))
    c = collections.Counter(r['type'] for r in out)
    print(f'{task[:40]:40s} files {len(files):5d} records {len(out):6d} ' + ' '.join(f'{k} {c[k]}' for k in ('run', 'pin', 'layout', 'convention')), flush=True)
    return c


if __name__ == '__main__':
    tasks = [t for a in ARGV for t in json.load(open(a))]
    tot = collections.Counter()
    for t in tasks:
        tot.update(build(t))
    print('total', dict(tot))
