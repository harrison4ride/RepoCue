#!/usr/bin/env python3
"""store_hits.py -- two offline counts on existing trajectories (2026-11-21, docs 8.12). No agent run, no model call.

Usage: python3 reb_obtain/store_hits.py [terra|ds4|ds41] [--json OUT.json] [--show CLASS]
  terra  held-out confirmation, 63 tasks x 2 seeds, arms None / v4 / core
  ds4    DeepSeek-V4-Flash, matrix 15 x 2 seeds, arms None / v4
  ds41   DeepSeek-V4.1, matrix 15 x 2 seeds, arms None / v4
Reads the `messages` key only. Prints aggregates only; tool output is matched by regex and never printed.
`--show CLASS` prints redacted heads of timed-out commands of one class (command text only), to check the classifier.

Evidence store used (all built before any of these runs, no model tokens):
  runcard_dyn/<task>/meta.txt      container probe: tools present / missing, measured commands with seconds and timed_out
  reb_static/runcard.<task>.jsonl  static run card: test / build commands and the config files they come from, CI commands
  reb_static/constraints.<task>    ci_test_cmd and doc_pointer records (files cited)
  reb_static/families.<task>       sibling sets: directory, members, hub files that reference the members
  reb_static/covering.<task>       source file -> test files that reference it

RULES, written before computing.

Command families (heredoc bodies are removed from the command before matching):
  go test | go build (build, vet, run, install, generate) | cargo (test, nextest, build, check, clippy, run, doc) |
  pytest (pytest, python -m pytest/unittest, tox, nox) | node test (<pm> [run] test, vitest, jest, mocha, ava, node --test) |
  node lint (eslint, biome, prettier, <pm> run lint/format) | node typecheck (tsc, <pm> run typecheck/check/build)
Probe command -> family: go-build -> go build; go-test -> go test; cargo-build-tests, cargo-test -> cargo; node-test ->
node test; node-lint -> node lint; node-typecheck, node-type-check, node-check -> node typecheck; pytest -> pytest.
(pytest-collect only collects, it is not used as a duration.) Ecosystem: go / rust / python / node.
A probe command is SLOW when it took 30 seconds or more or timed out in the probe.

COUNT 1. Each timed-out tool call (returncode -1 with the harness timeout message) gets one class, first match wins:
  slow-family  the command holds a family whose probe command is SLOW
  slow-eco     no such family, but another probe command of the same ecosystem is SLOW
  fast         the family (or, if the family has no probe command, the ecosystem) was measured and nothing was SLOW
  unmeasured   the command holds a test / build / run invocation the probe has no measurement for (or the task has no probe)
  sleep        none of the above and the command sleeps 25 seconds or more in total (polling a background job)
  none         none of the above
For the page arms, a slow-family or slow-eco timeout is PAGE-STATED when a bullet of the run-card block the agent saw names
the ecosystem's tool and states a duration of 30 seconds or more or says the command exceeds the limit.
Two approximate flags on slow-family / slow-eco timeouts: scope = whole (go: the invocation holds ./... ; others: no
package / path / name filter) or narrow; bg = the command puts something in the background (&, nohup, setsid).

COUNT 2. A step = one model response with its tool calls. A step is a STORE HIT when any rule fires. Each rule names the
store record that already holds what the step obtained. A hit says the fact was in the store, it does not say the agent
would have skipped the step. A step counts whole even when only part of its command matches, so shares are upper bounds.
  S1 tool-missing   a tool output reports "<tool>: (command) not found" / "No module named <tool>" and the probe lists the
                    tool as missing
  S2 tool-probe     the command asks whether a tool exists or its version (which, command -v, <tool> --version) and the
                    probe recorded that tool
  S3 slow-command   a call timed out with class slow-family or slow-eco
  S4 how-to-run     a look step (step_classes.cls) that reads a config file the static run card or the ci_test_cmd /
                    doc_pointer records cite for this task (package.json, Makefile, go.mod, CI workflow, CONTRIBUTING, ...)
  S5 family-listing a look step that lists (ls, find, tree, git ls-files) a directory that is a sibling-set directory in
                    the store
  S6 test-search    a look step that searches for test files (grep / rg / find / ls with a test-name pattern) on a task
                    whose covering-tests record is not empty

EDIT TRIGGER (by-product, outcome-blind). A trial is ELIGIBLE when its final patch edits a source file that the covering
record maps to test files. For eligible trials: did any command name one of the mapped test files (touched), and did a
test command name one (ran)?
"""
import sys, re, json, os, collections, statistics as st
import rc_paths

ARGS = sys.argv[1:]
MODEL = next((a for a in ARGS if a in ('terra', 'ds4', 'ds41')), 'terra')
SHOW = ARGS[ARGS.index('--show') + 1] if '--show' in ARGS else None
JSON_OUT = ARGS[ARGS.index('--json') + 1] if '--json' in ARGS else None
sys.argv = [sys.argv[0]]
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import core_blocks as cb
import step_classes as sc

OUT = rc_paths.DATA + '/out'
RUNS = {'terra': {'None': 'tho_deepswe_none_seed', 'v4': 'thov4_deepswe_reb_seed', 'core': 'thocore_deepswe_reb_seed'},
        'ds4': {'None': 'ds4_deepswe_none_seed', 'v4': 'ds4v4_deepswe_reb_seed'},
        'ds41': {'None': 'ds41_deepswe_none_seed', 'v4': 'ds41v4_deepswe_reb_seed'}}[MODEL]

PM = r'\b(?:npm|pnpm|yarn|bun)\b(?:\s+-{1,2}[\w-]+(?:[= ][^\s;&|]+)?)*\s+(?:run\s+)?'
FAM = collections.OrderedDict([
    ('go test', re.compile(r'\bgo test\b')),
    ('go build', re.compile(r'\bgo (?:build|vet|run|install|generate)\b')),
    ('cargo', re.compile(r'\bcargo (?:test|nextest|build|check|clippy|run|doc)\b')),
    ('pytest', re.compile(r'\bpytest\b|\bpython3? -m (?:pytest|unittest)\b|\btox\b|\bnox\b')),
    ('node test', re.compile(PM + r'test(?::[\w:-]+)?\b|\b(?:vitest|jest|mocha|ava)\b|\bnode --test\b|\bdeno test\b')),
    ('node lint', re.compile(PM + r'(?:lint|format)(?::[\w:-]+)?\b|\b(?:eslint|biome|prettier)\b')),
    ('node typecheck', re.compile(PM + r'(?:typecheck|type-check|check|build)(?::[\w:-]+)?\b|\btsc\b|\bdeno check\b')),
])
ECO = {'go test': 'go', 'go build': 'go', 'cargo': 'rust', 'pytest': 'python', 'node test': 'node', 'node lint': 'node',
       'node typecheck': 'node'}
PROBE_FAM = {'go-build': 'go build', 'go-test': 'go test', 'cargo-build-tests': 'cargo', 'cargo-test': 'cargo',
             'node-test': 'node test', 'node-lint': 'node lint', 'node-typecheck': 'node typecheck',
             'node-type-check': 'node typecheck', 'node-check': 'node typecheck', 'pytest': 'pytest'}
ECO_WORD = {'go': re.compile(r'\bgo (?:build|test|vet)\b|\bGo\b'), 'rust': re.compile(r'(?i)cargo'),
            'python': re.compile(r'(?i)pytest|tox|unittest'),
            'node': re.compile(r'(?i)\b(?:node|npm|pnpm|yarn|vitest|jest|mocha|ava|bun|tsc|eslint|lint|type-?check)\b')}
VERSIONED = {'python', 'python3', 'node', 'npm', 'pnpm', 'yarn', 'bun', 'go', 'rustc', 'cargo'}
HEREDOC = re.compile(r'<<-?\s*[\'"]?(\w+)[\'"]?[^\n]*\n.*?\n\s*\1\b', re.S)
BG_RE = re.compile(r'(?<![&>\d])&(?![&>])|\bnohup\b|\bsetsid\b')
SEG = re.compile(r'&&|\|\||;|\n|\|')
NARROW = {'cargo': {'-p', '--package', '--test', '--bin', '--lib', '--example', '--doc'},
          'pytest': {'-k', '-m', '--lf', '--last-failed', '--deselect'},
          'node test': {'-t', '--testPathPattern', '--testNamePattern', '--filter', '--grep', '-g', '--match', '-m', '--project',
                        '--dir', '-w', '--workspace'},
          'node lint': set(), 'node typecheck': set()}
VALFLAG = {'cargo': {'--features', '--profile', '--target', '-j', '--jobs', '--manifest-path', '--color', '--message-format'},
           'pytest': {'-n', '-p', '-o', '-c', '--tb', '--maxfail', '-W', '--rootdir', '--timeout', '--durations', '--cov',
                      '--cov-report', '--color'},
           'node test': {'--reporter', '--timeout', '--maxWorkers', '-j', '--config', '-c'},
           'node lint': {'--config', '-c', '--max-warnings'}, 'node typecheck': {'-p', '--project'}}
MISSING_RE = [re.compile(r'(?m)(?:^|[\s:])([\w.+-]+): (?:command )?not found'), re.compile(r"No module named '?([\w.]+)'?"),
              re.compile(r'exec: "([\w.+-]+)": executable file not found'), re.compile(r'no such command: `([\w-]+)`')]
PROBE_RE = [re.compile(r'\b(?:which|command -v|type -[pPa]|whereis)\s+((?:[\w.+-]+\s*)+)'),
            re.compile(r'\b([\w.+-]+)\s+(?:--version|-V|version)\b'), re.compile(r'\b(node|npm|pnpm|yarn|bun) -v\b')]
LIST_RE = re.compile(r'\b(?:ls|find|tree)\b|\bgit ls-files\b')
TESTPAT_RE = re.compile(r'\b(?:grep|rg|find|ls|git grep|git ls-files)\b[^\n]*(?:_test\b|test_|\.test\.|\.spec\.|\btests?/|__tests__|\*test|\*spec|[Tt]est\*)')
SLEEP_RE = re.compile(r'\bsleep (\d+)')
RED = re.compile(r'[A-Za-z0-9]{28,}')


def strip(cmd):
    return HEREDOC.sub('<<HEREDOC', cmd or '')


def _cmd(a):
    try:
        return json.loads(a or '{}').get('command', '') or ''
    except Exception:
        return a or ''


def parse(tr):
    ms = cb.load(tr)
    steps, prev, cur, by_id = [], None, None, {}
    for m in ms:
        if not isinstance(m, dict):
            continue
        ex = m.get('extra') or {}
        ts = ex.get('timestamp')
        if m.get('object') == 'response' or m.get('role') == 'assistant':
            if m.get('object') == 'response':
                calls = [(o.get('call_id'), _cmd(o.get('arguments'))) for o in m.get('output') or []
                         if isinstance(o, dict) and o.get('type') == 'function_call']
            else:
                calls = [(tc.get('id'), _cmd((tc.get('function') or {}).get('arguments'))) for tc in m.get('tool_calls') or []]
            cur = dict(calls=[dict(cmd=c, to=False, out='') for _, c in calls], cost=float(ex.get('cost') or 0),
                       model_s=(ts - prev) if (ts and prev) else 0.0, tool_s=0.0, ts=ts)
            for (cid, _), c in zip(calls, cur['calls']):
                by_id[cid] = c
            if calls:
                cur['cmd'] = '\n'.join(c for _, c in calls)
                steps.append(cur)
            if ts:
                prev = ts
        elif m.get('type') == 'function_call_output' or m.get('role') == 'tool':
            c = by_id.get(m.get('call_id') or m.get('tool_call_id'))
            if c is None and cur and cur['calls']:
                c = cur['calls'][-1]
            if c is not None:
                ei = ex.get('exception_info') or ''
                c['to'] = ex.get('returncode') == -1 and isinstance(ei, str) and ei.startswith('An error occurred while executing the command')
                o = m.get('output') if m.get('type') == 'function_call_output' else m.get('content')
                c['out'] = o if isinstance(o, str) else json.dumps(o)
            if cur and ts and cur['ts']:
                cur['tool_s'] = max(cur['tool_s'], ts - cur['ts'])
            if ts:
                prev = max(prev or ts, ts)
        elif ts:
            prev = ts
    return cb.page_of(ms), steps


_STORE = {}


def store(task):
    if task in _STORE:
        return _STORE[task]
    s = dict(present=set(), missing=set(), slow_fam=set(), meas_fam=set(), slow_eco=set(), meas_eco=set(), cfg=set(),
             fam_dirs=set(), cov={}, has_meta=False)
    mp = f'{OUT}/runcard_dyn/{task}/meta.txt'
    if os.path.exists(mp):
        s['has_meta'] = True
        for l in open(mp, errors='replace'):
            m = re.match(r'tool_(present|missing)=(\S+)', l)
            if m:
                s[m.group(1)].add(m.group(2))
                continue
            m = re.match(r'cmd\d+ name=(\S+) rc=(\S+) seconds=(\d+) timed_out=(\d)', l)
            if m and m.group(1) in PROBE_FAM:
                f = PROBE_FAM[m.group(1)]
                s['meas_fam'].add(f); s['meas_eco'].add(ECO[f])
                if int(m.group(3)) >= 30 or m.group(4) == '1':
                    s['slow_fam'].add(f); s['slow_eco'].add(ECO[f])

    def recs(kind):
        p = f'{OUT}/reb_static/{kind}.{task}.jsonl'
        return [json.loads(l) for l in open(p)] if os.path.exists(p) else []
    for r in recs('runcard'):
        c = r.get('content') or {}
        for x in c.get('candidates') or []:
            if x.get('source'):
                s['cfg'].add(x['source'].split()[0])
        for x in c.get('ci_runs') or []:
            if x.get('file'):
                s['cfg'].add(x['file'])
    for r in recs('constraints'):
        if r.get('slot') in ('ci_test_cmd', 'doc_pointer'):
            f = (r.get('content') or {}).get('files') or []
            s['cfg'] |= set(f if isinstance(f, list) else f.keys())
    for r in recs('families'):
        d = ((r.get('content') or {}).get('dir') or '').strip('/')
        if d and d != '.':
            s['fam_dirs'].add(d)
    for r in recs('covering'):
        for k, v in ((r.get('content') or {}).get('map') or {}).items():
            s['cov'].setdefault(k, set()).update(v)
    _STORE[task] = s
    return s


def fams(cmd):
    c = strip(cmd)
    return [f for f, rx in FAM.items() if rx.search(c)]


def tclass(cmd, s):
    """Class of one timed-out command (COUNT 1)."""
    c = strip(cmd)
    fs = fams(cmd)
    other_run = bool(sc.RUN_RE.search(c) or cb.TEST_RE.search(c))
    if any(f in s['slow_fam'] for f in fs):
        return 'slow-family'
    if any(ECO[f] in s['slow_eco'] for f in fs):
        return 'slow-eco'
    if any(f in s['meas_fam'] or ECO[f] in s['meas_eco'] for f in fs):
        return 'fast'
    if fs or other_run:
        return 'unmeasured'
    if sum(int(x) for x in SLEEP_RE.findall(c)) >= 25:
        return 'sleep'
    return 'none'


def scope(cmd, s):
    c = strip(cmd)
    res = []
    for f in fams(cmd):
        if not (f in s['slow_fam'] or ECO[f] in s['slow_eco']):
            continue
        for seg in SEG.split(c):
            m = FAM[f].search(seg)
            if not m:
                continue
            if f.startswith('go'):
                res.append('whole' if './...' in seg else 'narrow')
                continue
            if re.search(r'--filter|--prefix|--workspace|--dir|\s-[Cw]\s', m.group(0)):
                res.append('narrow')
                continue
            toks = re.split(r'\s\d?>|\s2>&1', seg[m.end():])[0].split()
            out, i = 'whole', 0
            while i < len(toks):
                t = toks[i]
                if t == '--':
                    pass
                elif t.startswith('-'):
                    name = t.split('=')[0]
                    if name in NARROW[f]:
                        out = 'narrow'
                        break
                    if name in VALFLAG[f] and '=' not in t:
                        i += 1
                else:
                    out = 'narrow'
                    break
                i += 1
            res.append(out)
    return 'whole' if 'whole' in res else 'narrow'


def page_states(page, cmd, s):
    m = re.search(r'Running tests here[^\n]*\n(.*?)(?:\n\s*\n|$)', page or '', re.S)
    if not m:
        return False
    ecos = {ECO[f] for f in fams(cmd) if f in s['slow_fam'] or ECO[f] in s['slow_eco']}
    for b in m.group(1).split('\n'):
        slow = bool(re.search(r'\bexceed', b)) and not re.search(r'\b(?:no|not|none|never|neither)\b[^.;]*\bexceed', b)
        for d in re.finditer(r'(\d+(?:\.\d+)?)\s*(seconds?|minutes?)', b):
            if float(d.group(1)) * (60 if d.group(2).startswith('m') else 1) >= 30:
                slow = True
        if slow and any(ECO_WORD[e].search(b) for e in ecos):
            return True
    return False


def tokens(cmd):
    c = strip(cmd)
    pre = ''
    m = re.match(r'\s*cd\s+(\S+)\s*(?:&&|;)', c)
    if m:
        d = cb.norm(m.group(1)).rstrip('/')
        if d not in ('', '.', '/app', 'app') and not d.startswith('/'):
            pre = d + '/'
        elif d.startswith('/app/'):
            pre = d[5:] + '/'
    out = set()
    for t in re.split(r'\s+', c):
        t = cb.norm(t.strip('\'"`;|&()<>')).rstrip('/')
        if t and not t.startswith('-') and not t.startswith('/'):
            out.add(pre + t)
            if not pre:
                out.add(t)
    return out


def rules(step, s):
    hit = set()
    c = strip(step['cmd'])
    look = sc.cls(step['cmd']) == 'look'
    probed = s['present'] | s['missing'] | (VERSIONED if s['has_meta'] else set())
    for call in step['calls']:
        for rx in MISSING_RE:
            for t in rx.findall(call['out'] or ''):
                t = t.split('.')[0]
                if t in s['missing'] or t.replace('_', '-') in s['missing']:
                    hit.add('S1')
        if call['to'] and tclass(call['cmd'], s) in ('slow-family', 'slow-eco'):
            hit.add('S3')
    for rx in PROBE_RE:
        for g in rx.findall(c):
            if any(t in probed for t in g.split()):
                hit.add('S2')
    if look:
        toks = tokens(step['cmd'])
        if toks & s['cfg'] or ('.github/workflows' in toks and any(f.startswith('.github/workflows') for f in s['cfg'])):
            hit.add('S4')
        if LIST_RE.search(c) and toks & s['fam_dirs']:
            hit.add('S5')
        if s['cov'] and TESTPAT_RE.search(c):
            hit.add('S6')
    return hit


def task_list():
    if MODEL == 'terra':
        return json.load(open(cb.R + '/heldout63_tasks.json'))
    return sorted(t for t in os.listdir(f'{cb.R}/{RUNS["None"]}1') if os.path.isdir(f'{cb.TASKS}/{t}'))


def main():
    tasks = task_list()
    dump = {}
    for arm, prefix in RUNS.items():
        tc = collections.Counter()            # timeout classes
        flags = collections.Counter()
        per_trial_slow = []
        agg = collections.defaultdict(collections.Counter)
        per_run_union = []
        elig = touched = ran = 0
        n_trials = 0
        to_tool_s = to_cost = to_model_s = 0.0
        for seed in cb.SEEDS:
            for t in tasks:
                tr = cb.latest(prefix + str(seed), t)
                if not tr:
                    continue
                page, steps = parse(tr)
                if not steps:
                    continue
                n_trials += 1
                s = store(t)
                fe = next((i for i, x in enumerate(steps) if sc.cls(x['cmd']) == 'edit'), len(steps))
                k_slow = 0
                run_tot = collections.Counter()
                for i, x in enumerate(steps):
                    step_to = False
                    for call in x['calls']:
                        if not call['to']:
                            continue
                        step_to = True
                        k = tclass(call['cmd'], s)
                        tc[k] += 1
                        if SHOW == k and arm == ('v4' if 'v4' in RUNS else 'None'):
                            print(f'--- {t} seed{seed}:', RED.sub('<R>', strip(call['cmd']))[:260].replace('\n', ' ⏎ '))
                        if k in ('slow-family', 'slow-eco'):
                            k_slow += 1
                            flags['scope:' + scope(call['cmd'], s)] += 1
                            flags['bg' if BG_RE.search(strip(call['cmd'])) else 'fg'] += 1
                            if arm != 'None':
                                flags['page-stated' if page_states(page, call['cmd'], s) else 'page-silent'] += 1
                    if step_to:
                        to_tool_s += x['tool_s']; to_cost += x['cost']; to_model_s += x['model_s']
                    h = rules(x, s)
                    keys = list(h) + ['ALL'] + (['UNION'] if h else []) + (['UNION:pre'] if h and i < fe else [])
                    for key in keys:
                        a = agg[key]
                        a['n'] += 1; a['cost'] += x['cost']; a['model_s'] += x['model_s']; a['tool_s'] += x['tool_s']
                    run_tot['n'] += 1; run_tot['hit'] += bool(h)
                per_trial_slow.append(k_slow)
                per_run_union.append(run_tot['hit'] / run_tot['n'])
                # edit trigger
                ps = [p for p in __import__('glob').glob(tr + 'artifacts/**/*.patch', recursive=True)]
                edited = cb.pfiles(ps[0]) if ps else set()
                mapped = set().union(*[s['cov'][f] for f in edited if f in s['cov']]) if edited else set()
                if mapped:
                    elig += 1
                    names = set(mapped) | {os.path.basename(f) for f in mapped if len(os.path.basename(f)) >= 6}
                    dirs = {os.path.dirname(f) for f in mapped if os.path.dirname(f)}
                    cmds = [strip(x['cmd']) for x in steps]
                    touched += any(any(nm in c for nm in names) for c in cmds)
                    ran += any((cb.TEST_RE.search(c) and (any(nm in c for nm in names | dirs) or './...' in c
                                                           or not re.search(r'[\w./-]+\.\w+|\s-(?:k|run|t)\s', cb.TEST_RE.split(c, 1)[-1])))
                               for c in cmds)
        A = agg['ALL']
        tot_to = sum(tc.values())
        print(f'\n################ {MODEL} / {arm}: {n_trials} trials, {A["n"] / n_trials:.1f} steps per run')
        print(f'COUNT 1. timed-out calls: {tot_to} ({tot_to / n_trials:.2f} per run)')
        for k in ('slow-family', 'slow-eco', 'fast', 'unmeasured', 'sleep', 'none'):
            print(f'  {k:12s} {tc[k]:4d}  {tc[k] / max(tot_to, 1):.2f}  per run {tc[k] / n_trials:.2f}')
        ns = tc['slow-family'] + tc['slow-eco']
        print(f'  of the {ns} slow-family + slow-eco: ' + ', '.join(f'{k} {v}' for k, v in sorted(flags.items())))
        print(f'  trials with >=1 such timeout: {sum(1 for x in per_trial_slow if x >= 1)}; with >=2: {sum(1 for x in per_trial_slow if x >= 2)}; '
              f'with >=3: {sum(1 for x in per_trial_slow if x >= 3)}')
        print(f'  steps that hold a timeout: tool time {to_tool_s / n_trials / 60:.2f} min per run '
              f'({to_tool_s / max(A["tool_s"], 1e-9):.2f} of tool time), cost share {to_cost / max(A["cost"], 1e-9):.2f}, '
              f'model time share {to_model_s / max(A["model_s"], 1e-9):.2f}')
        print('COUNT 2. store hits by rule (a step can fire several rules)')
        print(f'  {"rule":16s} {"steps":>6s} {"per run":>8s} {"of steps":>9s} {"of cost":>8s} {"of model t":>11s} {"of tool t":>10s}')
        for key, lab in (('S1', 'S1 tool-missing'), ('S2', 'S2 tool-probe'), ('S3', 'S3 slow-command'), ('S4', 'S4 how-to-run'),
                         ('S5', 'S5 family-list'), ('S6', 'S6 test-search'), ('UNION', 'any rule'), ('UNION:pre', 'any, pre-edit')):
            a = agg[key]
            print(f'  {lab:16s} {a["n"]:6d} {a["n"] / n_trials:8.2f} {a["n"] / A["n"]:9.3f} {a["cost"] / max(A["cost"], 1e-9):8.3f} '
                  f'{a["model_s"] / max(A["model_s"], 1e-9):11.3f} {a["tool_s"] / max(A["tool_s"], 1e-9):10.3f}')
        u = sorted(per_run_union)
        print(f'  share of steps with any hit, per run: median {st.median(u):.2f}, p10 {u[len(u) // 10]:.2f}, p90 {u[len(u) * 9 // 10]:.2f}')
        print(f'EDIT TRIGGER. eligible trials {elig}/{n_trials}; a command names a mapped test file {touched}/{elig}; '
              f'a test command covers one {ran}/{elig}')
        dump[arm] = dict(trials=n_trials, steps_per_run=A['n'] / n_trials, timeouts=dict(tc), flags=dict(flags),
                         trials_slow_ge1=sum(1 for x in per_trial_slow if x >= 1),
                         rules={k: dict(v) for k, v in agg.items()}, edit_trigger=dict(eligible=elig, touched=touched, ran=ran))
    if JSON_OUT:
        json.dump(dump, open(JSON_OUT, 'w'), indent=1)


if __name__ == '__main__':
    main()
