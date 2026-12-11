#!/usr/bin/env python3
"""kb3_lib.py -- the library a circling model looks through (2026-12-08, docs 8.58).

Design (12-08): the content should be in a library built ahead of time; a model (a strong one now, a fine-tuned or trained
one later) circles what should be summarized; the writer only summarizes. A script must not decide what is circled.

So this script only builds and answers; it chooses nothing. For every source and test file of a task at its base commit it
records the units the file defines (functions, methods, classes, types, test cases) with their first and last line, and an
index from names to the units that define them. The queries of kb3_query.py answer from this table and from git grep at
the base commit; their answers are deterministic. Links are by name (a name occurring in a unit), without type analysis.
Usage (from pipeline/): python3 reb_obtain/kb3_lib.py build TASK [TASK ...] | build-samples | stats
"""
import os, re, sys, json, time, functools, collections
ARGV = sys.argv[1:]; sys.argv = [sys.argv[0]]
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pins
from common import ROOT

OUT = f'{ROOT}/out/reb_kb3'
MAXB = 400_000
SRC_EXT = pins.SRC_EXT
SKIP = re.compile(r'(^|/)(node_modules|vendor|dist|build|target|third_party|__pycache__|\.venv|venv|\.git)(/|$)|\.min\.js$|\.d\.ts$')
TEST = re.compile(r'(^|/)(tests?|__tests__|specs?|testing|testdata|test_utils|e2e)(/|$)|_test\.(go|py|rs)$|(^|/)test_[^/]*\.py$|(^|/)conftest\.py$'
                  r'|\.(test|spec)\.[cm]?[jt]sx?$|_spec\.[cm]?[jt]sx?$')
BRACE_EXT = ('.go', '.rs', '.ts', '.tsx', '.js', '.jsx', '.mjs', '.cjs')
JS_EXT = ('.ts', '.tsx', '.js', '.jsx', '.mjs', '.cjs')

PY = re.compile(r'^(\s*)(?:async\s+)?(def|class)\s+([A-Za-z_]\w*)')
GO = re.compile(r'^func\s+(?:\(([^)]*)\)\s*)?([A-Za-z_]\w*)|^type\s+([A-Za-z_]\w*)|^\s+([A-Za-z_]\w*)\s+(?:struct|interface)\s*\{')
RS_FN = re.compile(r'^\s*(?:pub(?:\([^)]*\))?\s+)?(?:default\s+)?(?:const\s+)?(?:async\s+)?(?:unsafe\s+)?(?:extern\s+"[^"]*"\s+)?fn\s+([A-Za-z_]\w*)')
RS_TY = re.compile(r'^\s*(?:pub(?:\([^)]*\))?\s+)?(struct|enum|trait|type|union|mod)\s+([A-Za-z_]\w*)|^\s*macro_rules!\s*([A-Za-z_]\w*)')
RS_IMPL = re.compile(r'^\s*(?:unsafe\s+)?impl\b(?:\s*<[^{]*?>)?\s+(?:(?:[\w:]+(?:<[^{]*?>)?)\s+for\s+)?&?(?:mut\s+)?([A-Za-z_][\w:]*)')
JS = re.compile(r'^\s*(?:export\s+)?(?:default\s+)?(?:declare\s+)?(?:abstract\s+)?(?:async\s+)?(?:'
                r'function\s*\*?\s*([A-Za-z_$][\w$]*)'
                r'|class\s+([A-Za-z_$][\w$]*)'
                r'|(?:interface|type|enum|namespace)\s+([A-Za-z_$][\w$]*)'
                r'|(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*(?::[^=]+)?='
                r')')
JS_MEMBER = re.compile(r'^\s*(?:(?:public|private|protected|static|readonly|async|override|abstract|get|set|declare)\s+)*\*?\s*'
                       r'(?:#)?([A-Za-z_$][\w$]*)\s*(?:<[^>\n]*>)?\s*\((?:[^()\n]|\([^()\n]*\))*\)\s*(?::\s*[^{=;\n]+)?\s*\{\s*$')
JS_MEMBER2 = re.compile(r'^\s+(?:(?:public|private|protected|static|readonly|async|override|abstract|get|set|declare)\s+)*\*?\s*'
                        r'(?:#)?([A-Za-z_$][\w$]*)\s*(?:<[^>\n]*>)?\s*\(\s*$')       # a signature whose parameters go over several lines
JS_PROP = re.compile(r'^\s*(?:(?:module\.)?exports|[\w$.]+\.prototype)\.([A-Za-z_$][\w$]*)\s*='
                     r'|^\s*([A-Za-z_$][\w$]*)\s*:\s*(?:async\s+)?(?:function\b|\([^)\n]*\)\s*=>)'
                     r'|^\s+(?:(?:public|private|protected|static|readonly|override)\s+)*([A-Za-z_$][\w$]*)\s*(?::[^=\n]+)?=\s*(?:async\s+)?(?:\([^)\n]*\)|[A-Za-z_$][\w$]*)\s*(?::[^=\n]+)?=>')


def _signature_opens_body(ls, n):
    """line n ends with '(' : True if the parameters close within 15 lines and the closing line then opens a body '{'"""
    depth = 0
    for k in range(n - 1, min(len(ls), n + 14)):
        s = ls[k]
        for j, c in enumerate(s):
            if c == '(':
                depth += 1
            elif c == ')':
                depth -= 1
                if depth == 0:
                    return bool(re.match(r'^\s*(?::\s*[^{=;]+)?\s*\{\s*$', s[j + 1:]))
    return False
JS_TEST = re.compile(r'^\s*(it|test|describe|suite|bench)(?:\.\w+)*\(\s*([\'"`])(.{1,120}?)\2')
KEYWORDS = set('''if for while switch catch function return constructor super else with do try finally throw new typeof instanceof delete
void yield await import export from default case break continue in of let var const this class extends implements interface type
enum namespace declare module require async static public private protected readonly get set abstract override true false null
undefined def lambda pass raise except elif not and or is None True False self cls global nonlocal del assert print len str int
float bool dict list tuple set bytes object package func go defer range map chan select struct fallthrough goto nil err error
string byte rune fn pub mut impl trait where use mod crate match loop move ref unsafe extern dyn Self Some Ok Err Option Result
Vec Box String usize isize u8 u16 u32 u64 i8 i16 i32 i64 f32 f64 any unknown never number boolean symbol bigint console'''.split())


def is_test(path):
    return bool(TEST.search(path))


def wanted(path):
    return path.endswith(SRC_EXT) and not SKIP.search(path)


OPENERS = ('=', '(', '[', '{', ',', '|', '&', '?', ':', '+', '-', '.', '>', '<', '\\')
GOES_ON = ('.', '?', ':', '|', '&', '+', '-', '=>', 'where', '{', ')', ']')


def _end(ls, a, rust=False, call=False):
    """1-based last line of the unit that starts at line a. The body is the first '{' at parenthesis depth 0 (depth 1 for a test
    call such as it('...', () => {); its matching '}' ends the unit. Braces at other depths (type literals in parameters,
    object arguments) do not open the body. Without a body the unit ends where its statement ends: a ';' with every bracket
    closed, or the end of a line with every bracket closed that does not end with an operator and is not continued on the
    next line. Strings and comments are skipped roughly; template literals may span lines."""
    target = 1 if call else 0
    par = brk = other = 0
    body, quote, block = None, None, False
    for n in range(a - 1, min(len(ls), a - 1 + 4000)):
        s = ls[n]; i = 0
        while i < len(s):
            c = s[i]
            if block:
                if s.startswith('*/', i):
                    block = False; i += 2; continue
                i += 1; continue
            if quote:
                if c == '\\':
                    i += 2; continue
                if c == quote:
                    quote = None
                i += 1; continue
            if s.startswith('//', i) or (c == '#' and not rust and False):
                break
            if s.startswith('/*', i):
                block = True; i += 2; continue
            if c in '"`':
                quote = c
            elif c == "'":
                if not (rust and not re.match(r"'(\\.|[^'\\])'", s[i:i + 4])):   # in Rust a lone ' is a lifetime
                    quote = c
            elif c == '(':
                par += 1
            elif c == ')':
                par -= 1
            elif c == '[':
                brk += 1
            elif c == ']':
                brk -= 1
            elif c == '{':
                if body is not None:
                    body += 1
                elif par == target and brk == 0 and other == 0:
                    body = 1
                else:
                    other += 1
            elif c == '}':
                if body is not None:
                    body -= 1
                    if body == 0:
                        return n + 1
                else:
                    other -= 1
            elif c == ';' and body is None and par <= 0 and brk <= 0 and other <= 0:
                return n + 1
            i += 1
        if quote in ('"', "'"):
            quote = None                                   # only template literals run past the end of a line
        if body is None and quote is None and not block and par <= 0 and brk <= 0 and other <= 0:
            st = re.sub(r'\s//.*$', '', s).rstrip()
            nxt = next((x.strip() for x in ls[n + 1:n + 4] if x.strip()), '')
            if st and not st.endswith(OPENERS) and not nxt.startswith(GOES_ON):
                return n + 1
        if body is None and n - (a - 1) > 200:
            return a
    return a


def _py_end(ls, a, ind):
    n, end = a, a
    while n < len(ls) and not re.sub(r'\s+#[^\'"]*$', '', ls[n - 1]).rstrip().endswith(':') and n - a < 25:   # a signature over several lines
        n += 1
    end = n
    for k in range(n, len(ls)):
        s = ls[k]
        if not s.strip() or s.lstrip().startswith('#'):
            continue
        if len(s) - len(s.lstrip()) <= ind:
            break
        end = k + 1
    return end


def units_of(path, text):
    """[(name, kind, start, end)] of one file; kinds: function, method, class, type, impl, test, suite, value"""
    ls = text.split('\n')
    out = []
    test_file = is_test(path)
    if path.endswith('.py'):
        for n, s in enumerate(ls, 1):
            m = PY.match(s)
            if m:
                ind, kw, name = len(m.group(1).expandtabs()), m.group(2), m.group(3)
                kind = 'class' if kw == 'class' else ('test' if test_file and name.startswith('test') else ('method' if ind else 'function'))
                out.append((name, kind, n, _py_end(ls, n, ind)))
        return out
    rust, go = path.endswith('.rs'), path.endswith('.go')
    prev_test = False
    for n, s in enumerate(ls, 1):
        st = s.strip()
        name = kind = None
        if go:
            m = GO.match(s)
            if m:
                if m.group(2):
                    name = m.group(2)
                    kind = 'test' if test_file and re.match(r'(Test|Benchmark|Example|Fuzz)', name) else ('method' if m.group(1) else 'function')
                else:
                    name, kind = m.group(3) or m.group(4), 'type'
        elif rust:
            if st.startswith('#[') and 'test' in st:
                prev_test = True
                continue
            m = RS_FN.match(s)
            if m:
                name, kind = m.group(1), ('test' if prev_test else ('method' if s[:1].isspace() else 'function'))
            else:
                m = RS_TY.match(s)
                if m:
                    name, kind = (m.group(2), 'type') if m.group(2) else (m.group(3), 'value')
                else:
                    m = RS_IMPL.match(s)
                    if m:
                        name, kind = m.group(1).split('::')[-1], 'impl'
            if st and not st.startswith(('#[', '//')):
                prev_test = False
        else:
            m = JS_TEST.match(s)
            if m:
                name, kind = m.group(3), ('suite' if m.group(1) in ('describe', 'suite') else 'test')
            else:
                m = JS.match(s)
                if m:
                    g = m.groups()
                    name = next(x for x in g if x)
                    kind = 'function' if g[0] else 'class' if g[1] else 'type' if g[2] else 'value'
                    if kind == 'value' and s[:1].isspace() and not re.search(r'=\s*(?:async\s+)?(?:function\b|\([^)\n]*\)\s*(?::[^=\n]+)?=>|[A-Za-z_$][\w$]*\s*=>)', s):
                        continue                           # a local variable inside a body is not a unit; a local function is
                    if kind == 'value' and re.search(r'=\s*(?:async\s+)?(?:function\b|\([^)\n]*\)\s*(?::[^=\n]+)?=>|[A-Za-z_$][\w$]*\s*=>)', s):
                        kind = 'function'
                else:
                    m = JS_PROP.match(s)
                    if m:
                        name, kind = (m.group(1) or m.group(2) or m.group(3)), 'function'
                    else:
                        m = JS_MEMBER.match(s)
                        if m and m.group(1) not in KEYWORDS and s[:1].isspace():
                            name, kind = m.group(1), 'method'
                        else:
                            m = JS_MEMBER2.match(s)
                            if m and m.group(1) not in KEYWORDS and _signature_opens_body(ls, n):
                                name, kind = m.group(1), 'method'
        if not name:
            continue
        end = _end(ls, n, rust, call=kind in ('test', 'suite') and not go and not rust)
        out.append((name, kind, n, max(n, end)))
    return out


def build(task):
    t0 = time.time()
    files = {}
    for p in pins._files(task):
        if not wanted(p):
            continue
        text = pins._show(task, p)
        if len(text) > MAXB:
            continue
        ls = text.split('\n')
        files[p] = [[nm, kd, a, b, ls[a - 1].strip()[:160]] for nm, kd, a, b in units_of(p, text)]
    os.makedirs(OUT, exist_ok=True)
    d = dict(task=task, built=time.strftime('%Y-%m-%d %H:%M:%S UTC', time.gmtime()), files=files)
    json.dump(d, open(f'{OUT}/{task}.json.tmp', 'w'))
    os.replace(f'{OUT}/{task}.json.tmp', f'{OUT}/{task}.json')
    n = sum(map(len, files.values()))
    print(f'{task}: {len(files)} files, {n} units, {time.time() - t0:.0f}s', flush=True)


@functools.lru_cache(maxsize=4)
def load(task):
    d = json.load(open(f'{OUT}/{task}.json'))
    names = collections.defaultdict(list)
    for f, us in d['files'].items():
        for u in us:
            names[u[0]].append((f, u))
    return d['files'], names


def enclosing(units, line):
    """the innermost unit of a file that holds the line, or None"""
    best = None
    for u in units:
        if u[2] <= line <= u[3] and (best is None or u[3] - u[2] < best[3] - best[2]):
            best = u
    return best


def resolve(task, path):
    fs = pins._files(task)
    p = path.strip().lstrip('./')
    if p in fs:
        return p
    c = [f for f in fs if f.endswith('/' + p)]
    return c[0] if len(c) == 1 else None


def samples_tasks():
    import kb2_ondemand3 as k3
    return sorted({i['task'] for s in ('S1', 'S2') for i in k3.items_of(s)})


def stats():
    for t in samples_tasks():
        if not os.path.exists(f'{OUT}/{t}.json'):
            print(f'{t}: not built'); continue
        files, names = load(t)
        kinds = collections.Counter(u[1] for us in files.values() for u in us)
        spans = sorted(u[3] - u[2] + 1 for us in files.values() for u in us)
        print(f'{t[:40]:40s} files {len(files):5d} units {sum(kinds.values()):6d} names {len(names):6d} | ' +
              ' '.join(f'{k} {v}' for k, v in kinds.most_common()) + f' | lines per unit median {spans[len(spans) // 2] if spans else 0}, max {spans[-1] if spans else 0}')


if __name__ == '__main__':
    cmd = ARGV[0] if ARGV else ''
    if cmd == 'build':
        for t in ARGV[1:]:
            build(t)
    elif cmd == 'build-samples':
        for t in samples_tasks():
            build(t)
    elif cmd == 'stats':
        stats()
    else:
        print(__doc__)
