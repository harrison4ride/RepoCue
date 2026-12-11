#!/usr/bin/env python3
"""pins.py -- "pin" records for one source file: what in the repository already asserts on it (2026-11-23, docs 8.26).

Design input: the case reading of docs 8.25. In the cases where a repository fact decided the outcome, the fact was most
often an existing test, doc example or snapshot that pins the very thing the agent edits (an export list that must stay
sorted, a doctest that prints a mapping, tests numbered by a dict's item order, snapshots of one module's output, tests of
a downstream package). The page had such a sentence in one case (skrub, v4 page) and it worked there.

Everything here is a deterministic function of the repository at the task's base commit: git grep, file names and manifest
files. No model, no trajectory, no test run. The gateway (tools/reb_plugin_gateway.py, mode `pin`) calls pins_for() the
first time the agent's command writes a file and appends the result after that command's output.

Record kinds (each at most 700 characters, at most three per file):
  doctest     the file holds `>>>` examples and the test configuration runs doctests: where, a few of the examples, the command
  collection  a module-level collection defined in the file (__all__, UPPER_CASE constants, exported const tables) is compared
              as a whole or iterated by an existing test: the test lines verbatim, the command
  snapshot    snapshot or golden files are named after the file: how many, examples, the command
  downstream  other packages of the same workspace depend on this file's package and have tests: which, the command

Usage: python3 reb_obtain/pins.py TASK FILE      print the records for one file
       python3 reb_obtain/pins.py --check        run on the files of the cases read in docs 8.25 (extractor self-check)
       python3 reb_obtain/pins.py --stats TASKS.json   for each task, the page's landing files: how many have a record, by kind
"""
import os, re, sys, json, functools

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import all_tasks, git, ls_tree, show, is_test, GENERIC_STEMS  # noqa

MAXLEN, MAXREC = 700, 3
ASSERT = re.compile(r'==|!=|\bassert|expect\(|toEqual|toStrictEqual|toMatch|parametri[sz]e|sorted\(|\.items\(\)|\.keys\(\)|\.values\(\)|\blen\(|deepEqual|Equal\(|DeepEqual|snapshot', re.I)
SNAP = re.compile(r'(\.snap(\.new)?$|\.golden$|__snapshots__/|/snapshots?/|/goldens?/)', re.I)
SRC_EXT = ('.py', '.go', '.rs', '.ts', '.tsx', '.js', '.jsx', '.mjs', '.cjs')


@functools.lru_cache(maxsize=None)
def _tasks():
    return {t['task']: t for t in all_tasks('deepswe')}


@functools.lru_cache(maxsize=64)
def _files(task):
    t = _tasks()[task]
    return tuple(ls_tree(t['repo'], t['base']))


@functools.lru_cache(maxsize=4096)
def _show(task, path):
    t = _tasks()[task]
    return show(t['repo'], t['base'], path) or ''


def _grep(task, pattern, paths, word=False, names_only=False, fixed=False):
    """git grep at the base commit -> [(path, line number, text)] or [path]"""
    t = _tasks()[task]
    args = ['grep', '-I', '-l' if names_only else '-n']
    if word:
        args.append('-w')
    args += ['-F' if fixed else '-E', '-e', pattern, t['base'], '--'] + list(paths)
    rc, out = git(t['repo'], *args, timeout=60)
    res = []
    for l in out.splitlines():
        l = l[len(t['base']) + 1:] if l.startswith(t['base'] + ':') else l
        if names_only:
            res.append(l)
        else:
            p = l.split(':', 2)
            if len(p) == 3 and p[1].isdigit():
                res.append((p[0], int(p[1]), p[2].strip()))
    return res


def _nearest(files, f, markers):
    d = os.path.dirname(f)
    while True:
        if any(((d + '/' if d else '') + m) in files for m in markers):
            return d
        if not d:
            return None
        d = os.path.dirname(d)


def _stem(f):
    b = os.path.basename(f)
    s = b.split('.')[0]
    if s in ('__init__', 'index', 'mod', 'lib', 'main'):
        s = os.path.basename(os.path.dirname(f)) or s
    return s


def _crate(task, f, files):
    d = _nearest(files, f, ['Cargo.toml'])
    if d is None:
        return None, None
    m = re.search(r'\[package\][^\[]*?\bname\s*=\s*"([^"]+)"', _show(task, (d + '/' if d else '') + 'Cargo.toml'), re.S)
    return (m.group(1) if m else None), d


def test_cmd(task, tpath):
    """command that runs one test file (or its package), from the repository root"""
    files = set(_files(task))
    if tpath.endswith('.py'):
        return f'python -m pytest {tpath} -q'
    if tpath.endswith('.go'):
        mod = _nearest(files, tpath, ['go.mod'])
        d = os.path.dirname(tpath)
        if mod is None:
            return None
        rel = os.path.relpath(d or '.', mod or '.')
        pk = '.' if rel == '.' else './' + rel
        return f'go test {pk}' if not mod else f'cd {mod} && go test {pk}'
    if tpath.endswith('.rs'):
        name, _ = _crate(task, tpath, files)
        return f'cargo test -p {name}' if name else None
    if re.search(r'\.(ts|tsx|js|jsx|mjs|cjs)$', tpath):
        w = _nearest(files, tpath, ['package.json'])
        if w is None:
            return None
        try:
            pj = json.loads(_show(task, (w + '/' if w else '') + 'package.json') or '{}')
            root = json.loads(_show(task, 'package.json') or '{}')
        except Exception:
            return None
        deps = ' '.join(list((pj.get('devDependencies') or {})) + list((pj.get('dependencies') or {})) + list((root.get('devDependencies') or {}))
                        + [str(v) for v in (pj.get('scripts') or {}).values()])
        runner = next((r for r in ('vitest', 'ava', 'jest', 'mocha') if re.search(r'\b' + r + r'\b', deps)), None)
        if not runner:
            return None
        rel = os.path.relpath(tpath, w or '.')
        c = {'vitest': f'npx vitest run {rel}', 'ava': f'npx ava {rel}', 'jest': f'npx jest {rel}', 'mocha': f'npx mocha {rel}'}[runner]
        return c if not w else f'cd {w} && {c}'
    return None


def _doctest_cfg(task):
    for cfg in ('pyproject.toml', 'setup.cfg', 'pytest.ini', 'tox.ini', 'conftest.py'):
        if cfg in set(_files(task)) and re.search(r'doctest-modules|doctest_optionflags|doctest-glob|--doctest', _show(task, cfg)):
            return cfg
    return None


def pin_doctest(task, f, edit):
    if not f.endswith('.py'):
        return None
    cfg = _doctest_cfg(task)
    if not cfg:
        return None
    lines = _show(task, f).split('\n')
    idx = [i for i, l in enumerate(lines) if re.match(r'\s*>>> ', l)]
    if not idx:
        return None
    sub = lambda t: {w.lower() for w in re.split(r'[^A-Za-z0-9]+|_', t or '') if len(w) >= 4}     # sub-tokens: kind_to_columns_ -> kind, columns
    ids = sub(edit)
    ex = []
    for i in idx:                                   # examples whose value is printed: an expression, with an output line after it
        l = lines[i].strip()[4:]
        nxt = lines[i + 1].strip() if i + 1 < len(lines) else ''
        if re.match(r'[\w\.\[\]\(\)\'", :-]+$', l) and '=' not in l and nxt and not nxt.startswith(('>>>', '...')):
            ex.append((len(ids & sub(l)), i + 1, l))
    ex = sorted(ex, key=lambda x: (-x[0], x[1]))[:4]
    s = (f'`{f}` holds {len(idx)} doctest example lines (lines {idx[0] + 1} to {idx[-1] + 1}), and the test run executes doctests ({cfg}). '
         f'An example fails when your change alters what it prints, also for examples you did not touch.')
    if ex:
        s += ' Examples that print a value: ' + '; '.join(f'line {n}: `>>> {l[:70]}`' for _, n, l in sorted(ex, key=lambda x: x[1])) + '.'
    return dict(kind='doctest', text=s + f' Run: `python -m pytest {f} -q`.')


def _collections(f, text):
    if f.endswith('.py'):
        return re.findall(r'(?m)^(__all__|[A-Z][A-Z0-9_]{2,})\s*(?::[^=\n]+)?=\s*[\[\{\(]', text)
    if re.search(r'\.(ts|tsx|js|jsx|mjs|cjs)$', f):
        return re.findall(r'(?m)^export\s+(?:const|let|var)\s+([A-Za-z_$][\w$]{2,})\s*(?::[^=\n]+)?=\s*[\[\{]', text)
    if f.endswith('.go'):
        return re.findall(r'(?m)^var\s+([A-Z]\w{2,})\s*=\s*(?:map\[|\[\]|\[\.\.\.\])', text)
    if f.endswith('.rs'):
        return re.findall(r'(?m)^pub\s+(?:const|static)\s+([A-Z][A-Z0-9_]{2,})\s*:', text)
    return []


def pin_collection(task, f, edit):
    text = _show(task, f)
    names = list(dict.fromkeys(_collections(f, text)))
    if not names:
        return None
    in_edit = [n for n in names if n != '__all__' and re.search(r'\b' + re.escape(n) + r'\b', edit or '')]
    chosen = (['__all__'] if '__all__' in names else []) + (in_edit or (names if len([n for n in names if n != '__all__']) <= 3 else []))
    chosen = [n for n in dict.fromkeys(chosen)][:6]
    if not chosen:
        return None
    files = _files(task)
    ext = os.path.splitext(f)[1]
    tests = [p for p in files if is_test(p) and p.endswith(SRC_EXT) and p != f]
    stem = _stem(f)
    hits = []
    for n in chosen:
        if n == '__all__':
            cand = _grep(task, rf'\b{re.escape(stem)}\.__all__', tests[:4000])
        else:
            cand = _grep(task, n, tests[:4000], word=True)
            if stem not in GENERIC_STEMS and len(stem) >= 4:        # keep tests that also name this module
                keep = set(_grep(task, stem, sorted({c[0] for c in cand})[:400], word=True, names_only=True)) if cand else set()
                cand = [c for c in cand if c[0] in keep]
        for p, ln, tx in cand:
            if ASSERT.search(tx):
                hits.append((n, p, ln, tx))
    if not hits:
        return None
    hits = hits[:4]
    s = (f'Existing tests read {", ".join("`" + n + "`" for n in dict.fromkeys(h[0] for h in hits))} (defined in `{f}`) as a whole: '
         + '; '.join(f'{p}:{ln}: `{tx[:150]}`' for _, p, ln, tx in hits) + '. Adding, removing or reordering entries changes these tests.')
    cmd = test_cmd(task, hits[0][1])
    return dict(kind='collection', text=s + (f' Run: `{cmd}`.' if cmd else ''))


def pin_snapshot(task, f, edit):
    stem = _stem(f)
    if len(stem) < 5 or stem in GENERIC_STEMS:
        return None
    pat = re.compile(r'(^|[/_.@-])' + re.escape(stem) + r'([-_.@]|$)')
    snaps = [p for p in _files(task) if SNAP.search(p) and pat.search(os.path.basename(p))]
    if not snaps:
        return None
    s = (f'{len(snaps)} snapshot or golden files are named after `{f}` (for example {", ".join("`" + p + "`" for p in snaps[:3])}). '
         f'Existing tests compare output against them, so a behaviour change in this file makes them fail.')
    cmd = None
    if f.endswith('.rs'):
        name, _ = _crate(task, f, set(_files(task)))
        cmd = f'cargo test -p {name}' if name else None
    else:
        d = os.path.dirname(snaps[0])
        tests = [p for p in _files(task) if is_test(p) and p.endswith(SRC_EXT) and (os.path.dirname(p) == os.path.dirname(d) or os.path.dirname(p) == d)]
        cmd = test_cmd(task, tests[0]) if tests else None
    return dict(kind='snapshot', text=s + (f' Run: `{cmd}`.' if cmd else ''))


def pin_downstream(task, f, edit):
    files = set(_files(task))
    if f.endswith('.rs'):
        name, d = _crate(task, f, files)
        if not name:
            return None
        crates = {}
        for p in files:
            if os.path.basename(p) == 'Cargo.toml':
                tx = _show(task, p)
                m = re.search(r'\[package\][^\[]*?\bname\s*=\s*"([^"]+)"', tx, re.S)
                if m:
                    crates[m.group(1)] = (os.path.dirname(p), tx)
        rev, frontier = [], [name]
        for _ in range(3):
            nxt = []
            for c, (cd, tx) in crates.items():
                if c in rev or c == name:
                    continue
                if any(re.search(r'(?m)^\s*' + re.escape(x) + r'\s*(=|\.workspace)', tx) or re.search(r'(?m)^\[(dev-)?dependencies\.' + re.escape(x) + r'\]', tx) for x in frontier):
                    nxt.append(c)
            rev += nxt; frontier = nxt
            if not nxt:
                break
        rev = [c for c in rev if any(p.startswith(crates[c][0] + '/') and (is_test(p) or p.endswith('lib.rs')) for p in files)][:5]
        if not rev:
            return None
        return dict(kind='downstream', text=f'Other crates of this workspace depend on `{name}`, directly or through another crate, and have tests of their own: '
                    + ', '.join('`' + c + '`' for c in rev) + f'. Their tests see this crate\'s output. Run: `cargo test -p {rev[0]}`' + (f' (and `-p {rev[1]}`)' if len(rev) > 1 else '') + '.')
    if f.endswith('.go'):
        mod = _nearest(files, f, ['go.mod'])
        if mod is None:
            return None
        m = re.search(r'(?m)^module\s+(\S+)', _show(task, (mod + '/' if mod else '') + 'go.mod'))
        d = os.path.dirname(f)
        rel = os.path.relpath(d or '.', mod or '.')
        if not m or rel == '.':
            return None
        imp = m.group(1) + '/' + rel
        tests = [p for p in files if p.endswith('_test.go') and os.path.dirname(p) != d]
        users = sorted({os.path.dirname(p) for p in _grep(task, f'"{imp}"', tests[:4000], names_only=True, fixed=True)})[:5]
        if not users:
            return None
        pk = ' '.join('./' + os.path.relpath(u, mod or '.') for u in users[:3])
        return dict(kind='downstream', text=f'Tests in other packages import `{imp}`: ' + ', '.join('`' + u + '`' for u in users) + '. '
                    f'They exercise this package from outside. Run: `{("cd " + mod + " && ") if mod else ""}go test {pk}`.')
    return None


def pins_for(task, f, edit=''):
    """records for source file f of the task's repository at the base commit; [] when f is new, a test or not source code"""
    if task not in _tasks() or f not in set(_files(task)) or is_test(f) or not f.endswith(SRC_EXT):
        return []
    out = []
    for fn in (pin_doctest, pin_collection, pin_snapshot, pin_downstream):
        try:
            r = fn(task, f, edit)
        except Exception:
            r = None
        if r:
            r['text'] = r['text'][:MAXLEN]
            out.append(r)
    return out[:MAXREC]


# ---- which existing files does a command edit (used by the gateway and by the offline simulation, so both see the same thing)
EDIT_RE = re.compile(r'apply_patch|\bgit apply\b|\bpatch -p\d|\bsed\s+(?:-\w+\s+)*-\w*i|\bperl\s+(?:-\w+\s+)*-\w*i|write_text\(|\.write\(|open\([^)]*[\'"][wa]\+?[\'"]'
                     r'|writeFileSync\(|cat\s*>\s*[\w./-]+|cat\s*<<[^\n]*>\s*[\w./-]+|>\s*[\w./-]+\.\w+\s*<<|\btee\s+(-a\s+)?[\w./-]+\.\w+|\bed -s\b')
_CONTENT_DOC = re.compile(r'(?m)^[^\n]*\b(?:cat|tee)\b[^\n|]*<<-?\s*[\'"]?(\w+)[\'"]?[^\n]*\n.*?\n\s*\1\b', re.S)
_TOKEN = re.compile(r'[\w@+~.-]*(?:/[\w@+.-]+)*/?[\w@+-][\w@+.-]*\.[A-Za-z][A-Za-z0-9]{0,4}')


@functools.lru_cache(maxsize=64)
def _by_base(task):
    d = {}
    for f in _files(task):
        d.setdefault(os.path.basename(f), []).append(f)
    return d


def edited_files(task, cmd):
    """existing source files (tests excluded) that an editing command names, in order of appearance.
    Rule: the command matches EDIT_RE. Heredoc bodies that are file content (`cat > X <<EOF`, `tee X <<EOF`) are dropped,
    bodies fed to an interpreter or a patch tool are kept. A path token counts when it is a repository file as written,
    when it ends with one (absolute paths), or when it is the tail of exactly one repository file (after `cd sub`)."""
    if task not in _tasks() or not EDIT_RE.search(cmd or ''):
        return []
    files = _files(task); fs = set(files); bb = _by_base(task)
    text = _CONTENT_DOC.sub(lambda m: m.group(0).split('\n', 1)[0], cmd)
    out = []
    for m in _TOKEN.finditer(text):
        p = m.group(0)
        for pre in ('./', 'a/', 'b/'):
            if p.startswith(pre) and p[len(pre):] in fs:
                p = p[len(pre):]
        hit = None
        if p in fs:
            hit = p
        else:
            cands = bb.get(os.path.basename(p), [])
            if p.startswith('/'):
                c = [f for f in cands if p.endswith('/' + f)]
                hit = max(c, key=len) if c else None
            else:
                q = p[2:] if p.startswith('./') else p
                c = [f for f in cands if f.endswith('/' + q)]
                if len(c) == 1 and ('/' in q or len(q) >= 8):
                    hit = c[0]
        if hit and hit not in out and hit.endswith(SRC_EXT) and not is_test(hit):
            out.append(hit)
    return out


if __name__ == '__main__':
    a = sys.argv[1:]
    if a and a[0] == '--check':
        for task, f in (('httpx-deterministic-cookie-store', 'httpx/__init__.py'), ('skrub-duration-encoding', 'skrub/_table_vectorizer.py'),
                        ('vulture-persistent-analysis-cache', 'vulture/config.py'), ('oxvg-structural-selector-preservation', 'crates/oxvg_optimiser/src/jobs/collapse_groups.rs'),
                        ('pest-character-class-coalescing', 'generator/src/generator.rs'), ('pest-character-class-coalescing', 'meta/src/optimizer/mod.rs'),
                        ('bandit-incremental-cache-control', 'bandit/core/metrics.py'), ('adaptix-name-mapping-aliases', 'src/adaptix/_internal/morphing/name_layout/component.py')):
            print(f'== {task} | {f}')
            for r in pins_for(task, f) or [dict(kind='-', text='no record')]:
                print(f'   [{r["kind"]}] {r["text"]}')
    elif a and a[0] == '--stats':
        import collections
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import runcard_probe2 as rp
        tot = collections.Counter()
        for task in json.load(open(a[1])):
            files = set(_files(task))
            wf = [f for f in rp.where_files(task, files) if not is_test(f) and f.endswith(SRC_EXT)]
            kinds = collections.Counter(r['kind'] for f in wf for r in pins_for(task, f))
            tot['tasks'] += 1; tot['landing files'] += len(wf); tot['files with a record'] += sum(1 for f in wf if pins_for(task, f))
            tot['tasks with a record'] += bool(kinds)
            for k, v in kinds.items():
                tot[k] += v
        print(dict(tot))
    else:
        for r in pins_for(a[0], a[1], a[2] if len(a) > 2 else '') or [dict(kind='-', text='no record')]:
            print(f'[{r["kind"]}] {r["text"]}')
