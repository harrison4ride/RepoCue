#!/usr/bin/env python3
"""reuse_potential.py -- how much of the code one task's agent reads or changes was already read by the agent of another task
on the same repository (2026-12-10). No model call; reads existing runs only.

Data: the gpt-5.6-terra runs without a page of the baselines line (tb_deepswe_none_seed1..3), one valid trial per (run, task)
(heldout_tally.latest: verifier reward present, no exception.txt).
- deepswe: the 38 DeepSWE tasks that sit in the 16 repositories with two or more tasks (most groups share one base commit).
- pro: the 51 hard tasks of SWE-bench Pro V2 (11 repositories, every task at its own base commit).

Rules, fixed before the first count:
- A line of the base commit counts as displayed when kb2_ondemand4.Seen says so (docs 8.53): at least 15 characters, and its
  text occurs in the command outputs of the run.
- Candidate files of a run: source and test files (pins.SRC_EXT, kb3_lib.wanted) whose path, last two path components, or
  base name (when unique in the repository and at least 8 characters) occur in the commands or outputs of the run.
- A file is "read" when at least 10 of its lines were displayed (all of them when it has fewer than 10 such lines).
- Units come from kb3_lib.units_of (function, method, class, type, impl, test, suite, value). Only leaf units count (units
  that hold no other unit), so a class and its methods are not counted twice. A unit is "read" when at least half of its lines
  of 15 characters or more were displayed and at least 3 such lines were displayed.
- A unit is "changed" when the final patch of the run (artifacts/**/*.patch) removes a line inside it or adds a line inside
  it (innermost leaf unit of the old-side position). New files have no units.
- Name of a unit: path, kind, and its name prefixed by the name of the unit that encloses it (Class.method). Key of a unit:
  its name plus the sha1 of its text with runs of whitespace collapsed. Two tasks on one commit share every key; on different
  commits a key matches only when the text of the unit is unchanged.
- Pair measure, ordered (A first, B second), run k of A against run k of B: of the units B read, the share A read; of the
  units B changed, the share A read or changed. The same two shares at file level.
- Reference: the same measure between run 1 and run 2 of one task, which shows how far two runs of the same task agree.
- In order: the tasks of a repository are ordered by the time of their base commit (ties by name). For every task but the
  first, each unit it read or changed is one of three: "same text" (an earlier task read or changed a unit with this key),
  "changed since" (an earlier task read or changed a unit with this name but another text), "new" (neither).
- Groups of three or more tasks on one commit: the share of one task's units covered by the union of the other tasks.
Usage (from pipeline/): python3 reb_obtain/reuse_potential.py scan deepswe|pro ; ... report deepswe|pro
"""
import os, sys, re, json, glob, hashlib, collections, itertools, statistics as st
from multiprocessing import Pool
ARGV = sys.argv[1:]; sys.argv = [sys.argv[0]]
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import heldout_tally as ht
import traj_dump as td
import pins
import kb3_lib as kl
import kb2_ondemand4 as k4
from common import ROOT, all_tasks, git

OUT = f'{ROOT}/out/reuse_potential'
RUNS = ['tb_deepswe_none_seed1', 'tb_deepswe_none_seed2', 'tb_deepswe_none_seed3']
BENCH = ARGV[1] if len(ARGV) > 1 else 'deepswe'
_ALL = {t['task']: t for t in all_tasks('deepswe')}
if BENCH == 'pro':
    _ALL.update({t['task']: t for t in all_tasks('pro_v2')})
    pins._tasks = lambda: _ALL                  # pins._files and pins._show then also answer for the Pro tasks
REPO = {t: x['repo_dir'] for t, x in _ALL.items()}
COMMIT = {t: x['base'] for t, x in _ALL.items()}


def tasks():
    if BENCH == 'pro':
        return sorted(t for t in os.listdir(f'{ht.R}/{RUNS[0]}') if t.startswith('instance_') and t in _ALL)
    return sorted(t for t in _ALL if _ALL[t].get('bench') == 'deepswe')


def groups():
    by = collections.defaultdict(list)
    for t in tasks():
        by[REPO[t]].append(t)
    return {r: sorted(v) for r, v in by.items() if len(v) > 1}


@__import__('functools').lru_cache(maxsize=None)
def ctime(task):
    rc, out = git(_ALL[task]['repo'], 'log', '-1', '--format=%ct', COMMIT[task])
    return int(out.strip() or 0) if rc == 0 else 0


def leaves(units):
    out = []
    for u in units:
        if not any(v is not u and u[2] <= v[2] and v[3] <= u[3] and (v[2], v[3]) != (u[2], u[3]) for v in units):
            out.append(u)
    return out


def key(path, u, ls, units=()):
    par = None
    for v in units:
        if v is not u and v[2] <= u[2] and u[3] <= v[3] and (v[2], v[3]) != (u[2], u[3]) and (par is None or v[3] - v[2] < par[3] - par[2]):
            par = v
    name = f'{par[0]}.{u[0]}' if par else u[0]
    body = re.sub(r'\s+', ' ', '\n'.join(ls[u[2] - 1:u[3]])).strip()
    return f'{path}::{u[1]}::{name}::{hashlib.sha1(body.encode("utf-8", "replace")).hexdigest()[:12]}'


def name_of(k):
    return k.rsplit('::', 1)[0]


def patch_positions(tr):
    """{path: set(old-side line numbers that the patch removes, or next to which it adds)}"""
    pos = collections.defaultdict(set)
    for p in glob.glob(tr + 'artifacts/**/*.patch', recursive=True)[:1]:
        cur, old = None, 0
        for l in open(p, errors='replace').read().splitlines():
            if l.startswith('--- '):
                cur = l[6:].strip() if l.startswith('--- a/') else None
            elif l.startswith('+++ '):
                continue
            elif l.startswith('@@'):
                m = re.match(r'@@ -(\d+)(?:,(\d+))? \+', l)
                old = int(m.group(1)) if m else 0
            elif cur is None:
                continue
            elif l.startswith('-'):
                pos[cur].add(old); old += 1
            elif l.startswith('+'):
                pos[cur].add(max(1, old - 1)); pos[cur].add(old)
            elif l.startswith(' '):
                old += 1
    return pos


def load_steps(tr):
    """steps of a trial; the baselines line keeps some trajectories gzipped, which are unpacked to a temporary folder (read only)"""
    if os.path.exists(tr + 'agent/mini-swe-agent.trajectory.json'):
        return td.load(tr)[1]
    gz = tr + 'agent/mini-swe-agent.trajectory.json.gz'
    if not os.path.exists(gz):
        return None
    import gzip, tempfile, shutil
    with tempfile.TemporaryDirectory(dir=os.environ.get('TMPDIR')) as d:
        os.makedirs(d + '/agent')
        with gzip.open(gz, 'rb') as f, open(d + '/agent/mini-swe-agent.trajectory.json', 'wb') as g:
            shutil.copyfileobj(f, g)
        return td.load(d)[1]


def latest(run, task):
    """the latest valid trial; DeepSWE trials hold verifier/reward.json, SWE-bench Pro trials verifier/reward.txt"""
    b = None
    for tr in ht.trials(run, task):
        if os.path.exists(tr + 'exception.txt'):
            continue
        if os.path.exists(tr + 'verifier/reward.json') or os.path.exists(tr + 'verifier/reward.txt'):
            b = tr
    return b


def reward(tr):
    if os.path.exists(tr + 'verifier/reward.json'):
        return ht.reward(tr)
    try:
        return int(float(open(tr + 'verifier/reward.txt').read().strip() or 0) >= 1.0)
    except ValueError:
        return 0


def scan_one(a):
    run, task = a
    tr = latest(run, task)
    if not tr:
        return run, task, None
    V = load_steps(tr)
    if V is None:
        return run, task, None
    V = [s for s in V if s['calls']]
    S = k4.Seen(task, V, len(V))
    hay = S.cmds + '\n' + S.outs
    files = [f for f in pins._files(task) if f.endswith(pins.SRC_EXT) and kl.wanted(f)]
    bybase = collections.Counter(os.path.basename(f) for f in files)
    named = {os.path.basename(x) for x in re.findall(r'[\w./@+\-\[\]]+', hay)}
    cand = []
    for f in files:
        b = os.path.basename(f)
        if b not in named:
            continue
        two = '/'.join(f.split('/')[-2:])
        if f in hay or ('/' in two and two in hay) or (bybase[b] == 1 and len(b) >= 8 and b in hay):
            cand.append(f)
    pos = patch_positions(tr)
    d = dict(trial=tr, reward=reward(tr), steps=len(V), files_read=[], units_read=[], files_changed=[], units_changed=[], new_files=[], cand=len(cand))
    fs = set(files)
    for f in sorted(set(cand) | (set(pos) & fs)):
        text = pins._show(task, f)
        if not text or len(text) > kl.MAXB:
            continue
        ls = text.split('\n')
        nums, tot = S.nums(f)
        shown = set(nums)
        if (len(shown) >= 10) or (tot and len(shown) == tot):
            d['files_read'].append(f)
        U = kl.units_of(f, text)
        L = leaves(U)
        for u in L:
            inf = [n for n in range(u[2], min(u[3], len(ls)) + 1) if len(k4.norm(ls[n - 1])) >= 15]
            hit = sum(1 for n in inf if n in shown)
            if inf and hit >= 3 and hit * 2 >= len(inf):
                d['units_read'].append(key(f, u, ls, U))
        if f in pos:
            d['files_changed'].append(f)
            ch = set()
            for n in pos[f]:
                u = kl.enclosing(L, n)
                if u:
                    ch.add(key(f, u, ls, U))
            d['units_changed'] += sorted(ch)
    d['units_read'] = sorted(set(d['units_read']))
    d['new_files'] = sorted(p for p in pos if p not in fs)
    return run, task, d


def scan():
    os.makedirs(OUT, exist_ok=True)
    G = groups()
    jobs = [(r, t) for r in RUNS for ts in G.values() for t in ts]
    res = {}
    with Pool(12) as pool:
        for run, task, d in pool.imap_unordered(scan_one, jobs):
            res[f'{run}|{task}'] = d
            if d:
                print(f'{run[-5:]} {task[:60]:60s} steps {d["steps"]:3d} cand {d["cand"]:3d} files read {len(d["files_read"]):3d} units read {len(d["units_read"]):4d} '
                      f'changed files {len(d["files_changed"])} units {len(d["units_changed"])} new files {len(d["new_files"])}', flush=True)
            else:
                print(f'{run[-5:]} {task[:60]:60s} no valid trial', flush=True)
    json.dump(res, open(f'{OUT}/scan_{BENCH}.json', 'w'), indent=1)


def share(b, a):
    return (len(set(b) & set(a)) / len(set(b))) if b else None


def mean(xs):
    xs = [x for x in xs if x is not None]
    return (sum(xs) / len(xs), len(xs)) if xs else (None, 0)


def fmt(m):
    return f'{m[0]:.2f} (n={m[1]})' if m[0] is not None else '-'


def three(b_units, earlier):
    """shares of b_units that are: same text / changed since / new, against the units of the earlier tasks"""
    b = set(b_units)
    if not b:
        return None
    keys = set(earlier); names = {name_of(k) for k in earlier}
    same = sum(1 for k in b if k in keys)
    stale = sum(1 for k in b if k not in keys and name_of(k) in names)
    return same / len(b), stale / len(b), (len(b) - same - stale) / len(b)


def report():
    res = json.load(open(f'{OUT}/scan_{BENCH}.json'))
    G = groups()
    get = lambda run, t: res.get(f'{run}|{t}')
    valid = collections.Counter(k.split('|')[0] for k, v in res.items() if v)
    print(f'bench {BENCH}: repositories {len(G)}, tasks {sum(map(len, G.values()))}; valid trials per run: {dict(valid)}')
    rd = [len(v['units_read']) for v in res.values() if v]; ch = [len(v['units_changed']) for v in res.values() if v]
    fr = [len(v['files_read']) for v in res.values() if v]; fc = [len(v['files_changed']) for v in res.values() if v]
    print(f'per run: units read median {st.median(rd)}, units changed median {st.median(ch)}, files read median {st.median(fr)}, files changed median {st.median(fc)}')
    rows = collections.defaultdict(list)

    def row(a, b, **kw):
        src = [k for k in b['units_read'] if not kl.is_test(k.split('::')[0])]; tst = [k for k in b['units_read'] if kl.is_test(k.split('::')[0])]
        return dict(ur=share(b['units_read'], a['units_read']), uc=share(b['units_changed'], set(a['units_read']) | set(a['units_changed'])),
                    fr=share(b['files_read'], a['files_read']), fc=share(b['files_changed'], set(a['files_read']) | set(a['files_changed'])),
                    src_ur=share(src, a['units_read']), test_ur=share(tst, a['units_read']), **kw)
    for repo, ts in sorted(G.items()):
        for A, B in itertools.permutations(ts, 2):
            kind = 'same commit' if COMMIT[A] == COMMIT[B] else 'different commits'
            for run in RUNS:
                a, b = get(run, A), get(run, B)
                if a and b:
                    rows[kind].append(row(a, b, repo=repo, A=A, B=B, run=run, kind=kind))
        for t in ts:
            a, b = get(RUNS[0], t), get(RUNS[1], t)
            if a and b:
                rows['same task, two runs'] += [row(a, b, repo=repo, A=t, B=t), row(b, a, repo=repo, A=t, B=t)]
    print()
    print(f'{"pairs":24s} {"units B read, A read":>22s} {"source units only":>20s} {"test units only":>18s} {"units B changed, A read/changed":>32s} {"files B read":>16s} {"files B changed":>17s}')
    for kind in ('same task, two runs', 'same commit', 'different commits'):
        R = rows[kind]
        if R:
            print(f'{kind:24s} {fmt(mean(r["ur"] for r in R)):>22s} {fmt(mean(r["src_ur"] for r in R)):>20s} {fmt(mean(r["test_ur"] for r in R)):>18s} '
                  f'{fmt(mean(r["uc"] for r in R)):>32s} {fmt(mean(r["fr"] for r in R)):>16s} {fmt(mean(r["fc"] for r in R)):>17s}')
    print()
    print('per repository (pairs of different tasks, mean over ordered pairs and runs):')
    for repo, ts in sorted(G.items(), key=lambda kv: -len(kv[1])):
        R = [r for k in ('same commit', 'different commits') for r in rows[k] if r['repo'] == repo]
        kinds = sorted({r['kind'] for r in R})
        print(f'  {repo:34s} {len(ts)} tasks  {"/".join(kinds):30s} units read {fmt(mean(r["ur"] for r in R)):>14s}  units changed {fmt(mean(r["uc"] for r in R)):>14s}  '
              f'files read {fmt(mean(r["fr"] for r in R)):>14s}  files changed {fmt(mean(r["fc"] for r in R)):>14s}')
    print()
    print('in order of base-commit time: units of a task against the units of all earlier tasks of its repository (same text / changed since / new)')
    seq = collections.defaultdict(lambda: dict(read=[], changed=[]))
    per_repo = collections.defaultdict(lambda: dict(read=[], changed=[]))
    for repo, ts in sorted(G.items()):
        order = sorted(ts, key=lambda t: (ctime(t), t))
        for i, B in enumerate(order):
            if i == 0:
                continue
            for run in RUNS:
                b = get(run, B); E = [get(run, A) for A in order[:i]]
                if not b or not all(E):
                    continue
                er = set().union(*[set(e['units_read']) | set(e['units_changed']) for e in E])
                k = min(i, 4)
                for name, units in (('read', b['units_read']), ('changed', b['units_changed'])):
                    x = three(units, er)
                    if x:
                        seq[k][name].append(x); per_repo[repo][name].append(x)
    for k in sorted(seq):
        lab = f'{k} earlier task{"s" if k > 1 else ""}' + (' or more' if k == 4 else '')
        for name in ('read', 'changed'):
            X = seq[k][name]
            if X:
                print(f'  {lab:24s} units {name:8s} same text {sum(x[0] for x in X) / len(X):.2f}  changed since {sum(x[1] for x in X) / len(X):.2f}  new {sum(x[2] for x in X) / len(X):.2f}  (n={len(X)})')
    print('  by repository:')
    for repo, ts in sorted(G.items(), key=lambda kv: -len(kv[1])):
        for name in ('read', 'changed'):
            X = per_repo[repo][name]
            if X:
                print(f'    {repo:34s} {len(ts)} tasks  units {name:8s} same text {sum(x[0] for x in X) / len(X):.2f}  changed since {sum(x[1] for x in X) / len(X):.2f}  new {sum(x[2] for x in X) / len(X):.2f}  (n={len(X)})')
    print()
    print('groups of three or more tasks on one commit: share of one task covered by the union of the others (mean over runs)')
    for repo, ts in sorted(G.items()):
        byc = collections.defaultdict(list)
        for t in ts:
            byc[COMMIT[t]].append(t)
        for c, tt in byc.items():
            if len(tt) < 3:
                continue
            for B in tt:
                s1, s2 = [], []
                for run in RUNS:
                    b = get(run, B); others = [get(run, A) for A in tt if A != B]
                    if not b or not all(others):
                        continue
                    ur = set().union(*[set(o['units_read']) for o in others]); uc = ur | set().union(*[set(o['units_changed']) for o in others])
                    s1.append(share(b['units_read'], ur)); s2.append(share(b['units_changed'], uc))
                print(f'  {repo[:22]:22s} {B[:44]:44s} units read {fmt(mean(s1))}  units changed {fmt(mean(s2))}')
    json.dump({k: v for k, v in rows.items()}, open(f'{OUT}/pairs_{BENCH}.json', 'w'), indent=1)


if __name__ == '__main__':
    {'scan': scan, 'report': report}.get(ARGV[0] if ARGV else '', lambda: print(__doc__))()
