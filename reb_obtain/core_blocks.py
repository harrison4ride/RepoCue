#!/usr/bin/env python3
"""core_blocks.py -- step 1 of the minimal-sufficient plan (docs 8.2).

Per page block: does naming a file make the agent edit needed files that it misses on its own, and does it induce edits to
files the reference solution does not touch? Run-card block: timeouts, steps before the first edit, test runs, total steps.
Outcome-blind: reads trajectories (the `messages` key only), final patches and the reference patch's file list. Pass/fail is
never read.

Usage: python3 reb_obtain/core_blocks.py [--existing] [--only MODEL] [--json OUT.json]     (MODEL: terra | V4.1 | V4 | held)
"""
import json, glob, os, re, sys, math, collections, statistics as st
import rc_paths

R = rc_paths.RUNS
TASKS = rc_paths.DEEPSWE + '/tasks'
MODELS = {
    'terra': {'None': 't_deepswe_none_seed', 'v4': 'v4_deepswe_reb_seed', 'v4d': 'v4d_deepswe_reb_seed'},
    'V4.1': {'None': 'ds41_deepswe_none_seed', 'v4': 'ds41v4_deepswe_reb_seed', 'v4d': 'ds41v4d_deepswe_reb_seed'},
    'V4': {'None': 'ds4_deepswe_none_seed', 'v4': 'ds4v4_deepswe_reb_seed'},
    # held-out confirmation (docs 8.7), terra; printed only with `--only held`
    'held': {'None': 'tho_deepswe_none_seed', 'v4': 'thov4_deepswe_reb_seed', 'core': 'thocore_deepswe_reb_seed'},
}
SEEDS = (1, 2)
BLOCKS = [('runcard', 'Running tests here'), ('where', 'Where this task lands'),
          ('registry', 'Where a new element must be registered'), ('consumers', 'Other consumers'),
          ('families', 'Sibling sets')]
TEST_RE = re.compile(r'\b(go test|pytest|python3? -m pytest|npm (run )?test|yarn (run )?test|pnpm (run )?test|vitest|jest|'
                     r'cargo (nextest|test)|make test|tox\b|python3? -m unittest|mocha|bun test|deno test|phpunit|rspec|'
                     r'dotnet test|gradle test|mvn test)')
EDIT_RE = re.compile(r'apply_patch|\bgit apply\b|\bpatch -p\d|\bsed\s+-i|\bperl\s+-p?i|write_text\(|\.write\(|open\([^)]*[\'"][wa]\+?[\'"]'
                     r'|cat\s*>\s*[\w./-]+|cat\s*<<[^\n]*>\s*[\w./-]+|>\s*[\w./-]+\.\w+\s*<<|\btee\s+(-a\s+)?[\w./-]+\.\w+|\bed -s\b')
PATH_RE = re.compile(r'(?<![\w/.@+-])((?:[\w@+.-]+/)*[\w@+-][\w@+.-]*\.[A-Za-z][A-Za-z0-9]{0,5})(?::\d+(?:-\d+)?)?(?![\w/-])')
SKIP_EXT = {'log'}


def latest(run, task):
    b = None
    for tr in sorted(glob.glob(f'{R}/{run}/{task}/*/*__*/')):
        if os.path.exists(tr + 'exception.txt'):
            continue
        if os.path.exists(tr + 'verifier/reward.json') or os.path.exists(tr + 'verifier/reward.txt'):
            b = tr
    return b


def pfiles(p):
    return {l[6:].strip() for l in open(p, errors='replace') if l.startswith('+++ b/')}


def is_test(f):
    return bool(re.search(r'_test\.|/tests?/|(^|/)tests?/|spec\.|\.md$|test\.sh$|__tests__|testdata/|\.snap$|CHANGELOG|changeset', f))


_GOLD = {}
ONLY_EXISTING = '--existing' in sys.argv   # count only reference files that exist at the base commit (the reference modifies them)


def gold_src(task):
    if task not in _GOLD:
        td = f'{TASKS}/{task}'
        ps = glob.glob(td + '/solution/**/*.patch', recursive=True) + glob.glob(td + '/solution/**/*.diff', recursive=True)
        mod, add = set(), set()
        for p in ps:
            prev = None
            for l in open(p, errors='replace'):
                if l.startswith('--- '):
                    prev = l[4:].strip()
                elif l.startswith('+++ b/'):
                    (add if prev == '/dev/null' else mod).add(l[6:].strip())
        g = mod if ONLY_EXISTING else (mod | add)
        _GOLD[task] = {f for f in g if not is_test(f)}
    return _GOLD[task]


def load(tr):
    return json.load(open(tr + 'agent/mini-swe-agent.trajectory.json'))['messages']


def steps_of(ms):
    """One string per model response: the commands it issued (both chat and Responses formats)."""
    for m in ms:
        if not isinstance(m, dict):
            continue
        if m.get('role') == 'assistant':
            out = [a.get('command', '') for a in (m.get('extra') or {}).get('actions', [])]
            for tc in m.get('tool_calls') or []:
                try:
                    out.append(json.loads(tc['function']['arguments']).get('command', ''))
                except Exception:
                    pass
            yield '\n'.join(out)
        elif m.get('object') == 'response':
            out = []
            for o in m.get('output') or []:
                if o.get('type') == 'function_call':
                    try:
                        out.append(json.loads(o.get('arguments') or '{}').get('command', ''))
                    except Exception:
                        out.append(o.get('arguments') or '')
            yield '\n'.join(out)


def timeouts_of(ms):
    n = 0
    for m in ms:
        if isinstance(m, dict) and (m.get('role') == 'tool' or m.get('type') == 'function_call_output'):
            ex = m.get('extra') or {}
            ei = ex.get('exception_info') or ''
            if ex.get('returncode') == -1 and isinstance(ei, str) and ei.startswith('An error occurred while executing the command'):
                n += 1
    return n


def page_of(ms):
    for m in ms:
        if isinstance(m, dict) and m.get('role') == 'user':
            c = m.get('content')
            c = c if isinstance(c, str) else json.dumps(c)
            if '## Repository knowledge available' not in c:
                return ''
            body = c.split('## Repository knowledge available', 1)[1]
            return re.split(r'\n## ', body, maxsplit=1)[0]
    return ''


def norm(p):
    p = p.strip().strip('`\'"')
    for pre in ('/app/', './', 'a/', 'b/'):
        if p.startswith(pre):
            p = p[len(pre):]
    return p


def parse_blocks(page):
    """-> {block: [set of path tokens per bullet]}"""
    out = collections.OrderedDict()
    cur = None
    for line in page.split('\n'):
        s = line.strip()
        if not s:
            continue
        if not s.startswith('- ') and s.endswith(':'):
            cur = next((k for k, h in BLOCKS if s.startswith(h)), 'other:' + s[:40])
            out.setdefault(cur, [])
        elif s.startswith('- ') and cur:
            toks = {norm(m.group(1)) for m in PATH_RE.finditer(s)}
            toks = {t for t in toks if t.rsplit('.', 1)[-1].lower() not in SKIP_EXT and not re.fullmatch(r'[\d.]+', t)}
            out[cur].append(toks)
    return out


def match(tok, path, vocab_basenames):
    """Does page token `tok` name repo file `path`?"""
    if tok == path or path.endswith('/' + tok) or tok.endswith('/' + path):
        return True
    if '/' not in tok and os.path.basename(path) == tok and vocab_basenames.get(tok, 0) == 1:
        return True
    return False


def trial(run, task):
    tr = latest(run, task)
    if not tr:
        return None
    ps = glob.glob(tr + 'artifacts/**/*.patch', recursive=True)
    edited = pfiles(ps[0]) if ps else set()
    ms = load(tr)
    cmds = list(steps_of(ms))
    names = {f for f in edited} | {os.path.basename(f) for f in edited if len(os.path.basename(f)) >= 6}
    first = next((i for i, c in enumerate(cmds, 1) if EDIT_RE.search(c) and any(n in c for n in names)), None)
    if first is None:   # no write that mentions a file of the final patch: fall back to any write
        first = next((i for i, c in enumerate(cmds, 1) if EDIT_RE.search(c)), None)
    post = cmds[first:] if first else []
    return dict(edited=edited, src={f for f in edited if not is_test(f)}, cmds=cmds, n=len(cmds),
                first=first or len(cmds), timeouts=timeouts_of(ms),
                tests_after=sum(1 for c in post if TEST_RE.search(c)), tests_all=sum(1 for c in cmds if TEST_RE.search(c)),
                page=page_of(ms))


def first_touch(cmds, tok):
    base = os.path.basename(tok)
    for i, c in enumerate(cmds, 1):
        if tok in c or (len(base) >= 6 and re.search(r'(?<![\w.-])' + re.escape(base) + r'(?![\w-])', c)):
            return i
    return None


def sign_p(w, l):
    n = w + l
    return min(1.0, 2 * sum(math.comb(n, k) for k in range(max(w, l), n + 1)) / 2 ** n) if n else 1.0


def mean(xs):
    xs = [x for x in xs if x is not None]
    return sum(xs) / len(xs) if xs else float('nan')


def fmt(x, d=2):
    return '  -  ' if x != x else f'{x:.{d}f}'


def analyse(model, arm, dump):
    runs = MODELS[model]
    tasks = sorted(t for t in os.listdir(f'{R}/{runs["None"]}1') if os.path.isdir(f'{TASKS}/{t}'))
    T = {}
    for t in tasks:
        d = {a: {s: trial(runs[a] + str(s), t) for s in SEEDS} for a in ('None', arm)}
        if all(d['None'][s] for s in SEEDS) and all(d[arm][s] for s in SEEDS):
            T[t] = d
    print(f'\n################ {model} / {arm}: {len(T)} tasks with both seeds in both arms (of {len(tasks)})')
    # ---- per-block file statistics
    blocks = collections.OrderedDict()
    units = []          # (task, block, kind, token/file, page_rate, none_rate, missed_by_none, missed_by_page)
    ctrl = []           # unnamed gold files: (task, file, page_rate, none_rate, missed_by_none, missed_by_page)
    whole = collections.defaultdict(list)
    touch = collections.defaultdict(list)
    page_mismatch = 0
    for t, d in T.items():
        G = gold_src(t)
        page = d[arm][1]['page'] or d[arm][2]['page']
        if d[arm][1]['page'] != d[arm][2]['page']:
            page_mismatch += 1
        pb = parse_blocks(page)
        all_edited = set().union(*[d[a][s]['edited'] for a in d for s in SEEDS])
        named_all = set().union(*[tk for bl in pb.values() for tk in bl]) if pb else set()
        vocab = collections.Counter(os.path.basename(p) for p in (G | all_edited | {x for x in named_all if '/' in x}))

        def rate(a, f=None, tok=None):
            v = []
            for s in SEEDS:
                ed = d[a][s]['edited']
                v.append(float(f in ed) if f is not None else float(any(match(tok, p, vocab) for p in ed)))
            return sum(v) / len(v)

        named_gold_any = set()
        for b, bullets in pb.items():
            toks = set().union(*bullets) if bullets else set()
            bs = blocks.setdefault(b, dict(bullets=0, toks=0, gold_named=0, gold_total=0, tasks=0))
            bs['bullets'] += len(bullets); bs['toks'] += len(toks); bs['tasks'] += 1; bs['gold_total'] += len(G)
            hit_gold = {g for g in G if any(match(tk, g, vocab) for tk in toks)}
            bs['gold_named'] += len(hit_gold)
            bs.setdefault('tok_gold', 0)
            bs['tok_gold'] += sum(1 for tk in toks if any(match(tk, g, vocab) for g in G))
            named_gold_any |= hit_gold
            for g in hit_gold:
                pr, nr = rate(arm, f=g), rate('None', f=g)
                units.append((t, b, 'gold', g, pr, nr, nr == 0, pr == 0))
                for a in ('None', arm):
                    for s in SEEDS:
                        touch[(b, a)].append(first_touch(d[a][s]['cmds'], g))
            for tk in toks:
                if any(match(tk, g, vocab) for g in G) or is_test(tk):
                    continue
                pr, nr = rate(arm, tok=tk), rate('None', tok=tk)
                units.append((t, b, 'nongold', tk, pr, nr, nr == 0, pr == 0))
        for g in G - named_gold_any:
            pr, nr = rate(arm, f=g), rate('None', f=g)
            ctrl.append((t, g, pr, nr, nr == 0, pr == 0))
        for a in ('None', arm):
            for s in SEEDS:
                x = d[a][s]
                whole[(a, 'cov')].append(len(x['src'] & G) / len(G) if G else None)
                whole[(a, 'extra')].append(len(x['src'] - G))
    if page_mismatch:
        print(f'note: page text differs between the two seeds on {page_mismatch} tasks (seed 1 page used)')
    print('\nblock        tasks bullets files  precision  coverage(of G)')
    for b, bs in blocks.items():
        if b == 'runcard':
            continue
        print(f"{b[:12]:12s} {bs['tasks']:5d} {bs['bullets']:7d} {bs['toks']:5d}   {fmt(bs['tok_gold'] / bs['toks'] if bs['toks'] else float('nan')):>7s}   {fmt(bs['gold_named'] / bs['gold_total'] if bs['gold_total'] else float('nan')):>7s}")
    tot_gold = sum(len(gold_src(t)) for t in T)
    print(f"gold source files: {tot_gold}; named by no block: {len(ctrl)} ({len(ctrl) / max(tot_gold, 1):.2f})")
    print('\nedit rate on named gold files (page arm vs None), None-missed fill rate, reverse fill rate; induced edits on named non-gold source files')
    print('block        | gold n  page  None  uplift  tasks+/-  p    | Nmiss n  fill  | Pmiss n  rev-fill | nongold n  page  None  mislead')
    res = {}

    def line(name, gold_rows, ng_rows):
        n = len(gold_rows)
        pr = mean([u[0] for u in gold_rows]); nr = mean([u[1] for u in gold_rows])
        per_task = collections.defaultdict(list)
        for u in gold_rows:
            per_task[u[4]].append(u[0] - u[1])
        w = sum(1 for v in per_task.values() if mean(v) > 0); l = sum(1 for v in per_task.values() if mean(v) < 0)
        nm = [u for u in gold_rows if u[2]]; pm = [u for u in gold_rows if u[3]]
        fill = mean([u[0] for u in nm]); rev = mean([u[1] for u in pm])
        ngp = mean([u[0] for u in ng_rows]); ngn = mean([u[1] for u in ng_rows])
        print(f"{name[:12]:12s} | {n:6d}  {fmt(pr)}  {fmt(nr)}  {fmt(pr - nr):>6s}  {w:3d}/{l:<3d}  {sign_p(w, l):.2f} | {len(nm):7d}  {fmt(fill)} | {len(pm):7d}  {fmt(rev):>8s} | {len(ng_rows):9d}  {fmt(ngp)}  {fmt(ngn)}  {fmt(ngp - ngn):>7s}")
        return dict(gold_n=n, page=pr, none=nr, uplift=pr - nr, tasks_pos=w, tasks_neg=l, nmiss_n=len(nm), fill=fill,
                    pmiss_n=len(pm), rev_fill=rev, nongold_n=len(ng_rows), ng_page=ngp, ng_none=ngn, mislead=ngp - ngn)

    for b in blocks:
        if b == 'runcard':
            continue
        gr = [(u[4], u[5], u[6], u[7], u[0]) for u in units if u[1] == b and u[2] == 'gold']
        ng = [(u[4], u[5]) for u in units if u[1] == b and u[2] == 'nongold']
        res[b] = line(b, gr, ng)
    # any block (dedupe by task,file)
    seen = {}
    for u in units:
        if u[2] == 'gold':
            seen[(u[0], u[3])] = (u[4], u[5], u[6], u[7], u[0])
    seen_ng = {}
    for u in units:
        if u[2] == 'nongold':
            seen_ng[(u[0], u[3])] = (u[4], u[5])
    res['any'] = line('ANY BLOCK', list(seen.values()), list(seen_ng.values()))
    res['unnamed'] = line('UNNAMED gold', [(c[2], c[3], c[4], c[5], c[0]) for c in ctrl], [])
    print('\nfirst touch of named gold files (share of trials that touch; median step among those)')
    for b in blocks:
        if b == 'runcard':
            continue
        row = []
        for a in ('None', arm):
            v = touch[(b, a)]
            tv = [x for x in v if x]
            row.append(f"{a}: {len(tv) / len(v):.2f} / {st.median(tv) if tv else float('nan'):.0f}" if v else f'{a}: -')
        print(f'{b[:12]:12s} ' + '   '.join(row))
    print('\nwhole patch: coverage of G, non-gold source files edited')
    for a in ('None', arm):
        print(f"{a:5s} coverage {fmt(mean(whole[(a, 'cov')]))}  extra files {fmt(mean(whole[(a, 'extra')]))}")
    # ---- run card / trial-level process quantities, paired by task
    print('\ntrial-level quantities, paired by task (mean over two seeds); diff = page arm minus None')
    print('quantity        None   page   median diff  tasks lower/higher  p')
    rc = {}
    for key, lab in (('timeouts', 'timeouts'), ('first', 'first-edit step'), ('n', 'total steps'), ('tests_after', 'tests after edit'), ('tests_all', 'test commands')):
        a0 = [mean([d['None'][s][key] for s in SEEDS]) for d in T.values()]
        a1 = [mean([d[arm][s][key] for s in SEEDS]) for d in T.values()]
        diffs = [y - x for x, y in zip(a0, a1)]
        lo = sum(1 for z in diffs if z < 0); hi = sum(1 for z in diffs if z > 0)
        print(f"{lab:15s} {mean(a0):5.1f}  {mean(a1):5.1f}   {st.median(diffs):+9.1f}   {lo:3d}/{hi:<3d}           {sign_p(lo, hi):.2f}")
        rc[key] = dict(none=mean(a0), page=mean(a1), median_diff=st.median(diffs), lower=lo, higher=hi, p=sign_p(lo, hi), diffs=diffs)
    has_card = sum(1 for d in T.values() if 'runcard' in parse_blocks(d[arm][1]['page'] or d[arm][2]['page']))
    print(f'tasks whose page has a run-card block: {has_card}/{len(T)}')
    dump[f'{model}/{arm}'] = dict(tasks=len(T), blocks=res, runcard={k: {kk: vv for kk, vv in v.items() if kk != 'diffs'} for k, v in rc.items()},
                                 whole={f'{a}_{k}': mean(whole[(a, k)]) for a in ('None', arm) for k in ('cov', 'extra')})
    return rc


if __name__ == '__main__':
    dump = {}
    rcs = {}
    only = sys.argv[sys.argv.index('--only') + 1] if '--only' in sys.argv else None
    for model in MODELS:
        if (only and model != only) or (not only and model == 'held'):
            continue
        for arm in MODELS[model]:
            if arm == 'None':
                continue
            rcs[(model, arm)] = analyse(model, arm, dump)
    if not only:
        # pooled sign test for the run-card rule (terra + V4.1, v4 arm)
        print('\n################ pooled over terra and V4.1 (v4 arm), by task')
        for key in ('timeouts', 'first', 'n'):
            diffs = rcs[('terra', 'v4')][key]['diffs'] + rcs[('V4.1', 'v4')][key]['diffs']
            lo = sum(1 for z in diffs if z < 0); hi = sum(1 for z in diffs if z > 0)
            print(f'{key:9s} lower/higher {lo}/{hi}  p={sign_p(lo, hi):.3f}  median diff {st.median(diffs):+.1f}')
    if '--json' in sys.argv:
        json.dump(dump, open(sys.argv[sys.argv.index('--json') + 1], 'w'), indent=1, ensure_ascii=False)
