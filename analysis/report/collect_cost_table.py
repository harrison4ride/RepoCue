#!/usr/bin/env python3
"""collect_cost_table.py -- pass counts and cost of every method on DeepSWE, from existing graded trials (2026-12-10).

No model call and no new run. For each (run folder, task) the script takes the latest valid trial (a verifier reward file is
present and there is no exception.txt) and reads the verifier reward file, the cost and call counts in the mini-swe-agent
trajectory (info.model_stats, return codes) and the token totals in agent/trajectory.json. It never opens result.json or
trial.log, and never prints a trial config or message text.

Task sets: all 113 DeepSWE tasks; the 39 development tasks (used while the brief was designed); the 63 held-out tasks (not
used); the remaining 11 tasks of an early pilot. The RepoCue brief and its matched no-knowledge runs were collected in three
batches (one per task set); the baselines and their no-knowledge runs were collected on all 113 tasks at once.
The construction cost of CodeWiki ($1,370.33 for the 98 DeepSWE revisions, $2,570.62 for 43 Pro revisions) is not in the trial
folders; it comes from the generation logs.
Usage: python3 analysis/report/collect_cost_table.py        (tables go to analysis/report/out, or to $REPOCUE_REPORT_OUT)
"""
import os, sys, json, glob, math, collections, statistics as st

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), 'reb_obtain'))
import rc_paths

R = rc_paths.RUNS
ROOT = rc_paths.DATA
OUT = os.environ.get('REPOCUE_REPORT_OUT') or os.path.join(os.path.dirname(os.path.abspath(__file__)), 'out')
PRICE = dict(inp=2.0, cached=0.2, out=12.0)          # gpt-5.6-terra, dollars per million tokens

TASKS = [x['task'] for x in json.load(open(f'{ROOT}/out/deepswe_tasks_base.json'))]
DEV = sorted(t for t in TASKS if os.path.isdir(f'{R}/t_deepswe_none_seed1/{t}'))
HELD = sorted(t for t in TASKS if os.path.isdir(f'{R}/tho_deepswe_none_seed1/{t}'))
REST = sorted(set(TASKS) - set(DEV) - set(HELD))

# method -> seed -> list of run folders that together cover the 113 tasks
METHODS = {
    'None (baseline batch)': {s: [f'tb_deepswe_none_seed{s}'] for s in (1, 2, 3)},
    'None (RepoCue batches)': {s: [f't_deepswe_none_seed{s}', f'tho_deepswe_none_seed{s}', f'pn_deepswe_none_seed{s}'] for s in (1, 2)},
    'RepoCue brief': {s: [f'v4_deepswe_reb_seed{s}', f'thov4_deepswe_reb_seed{s}', f'pv_deepswe_reb_seed{s}'] for s in (1, 2)},
    'CodeWiki': {s: [f'tb_cw_deepswe_reb_seed{s}'] for s in (1, 2)},
    'RepoGraph': {s: [f'tbrg_deepswe_reb_seed{s}', f'tbrgml_deepswe_reb_seed{s}'] for s in (1, 2)},
    'Code-Anchor two-stage, annotated': {s: [f'tbca2s2a_deepswe_reb_seed{s}'] for s in (1, 2)},
    'Code-Anchor two-stage, plain': {s: [f'tbca2s2p_deepswe_reb_seed{s}'] for s in (1, 2)},
}
STAGE1 = {'Code-Anchor two-stage, annotated': 'tbca2s1a_deepswe_none_seed{s}', 'Code-Anchor two-stage, plain': 'tbca2s1p_deepswe_none_seed{s}'}


def trials(run, task):
    return sorted(glob.glob(f'{R}/{run}/{task}/*/*__*/'))


def latest(run, task):
    b = None
    for tr in trials(run, task):
        if os.path.exists(tr + 'exception.txt'):
            continue
        if os.path.exists(tr + 'verifier/reward.json') or os.path.exists(tr + 'verifier/reward.txt'):
            b = tr
    return b


def reward(tr):
    p = tr + 'verifier/reward.json'
    if os.path.exists(p):
        r = json.load(open(p))
        r = r.get('reward', 0) if isinstance(r, dict) else r
        return int(float(r) >= 1.0)
    try:
        return int(float(open(tr + 'verifier/reward.txt').read().strip() or 0) >= 1.0)
    except ValueError:
        return 0


def usage(tr):
    """cost, model calls and timeouts from the mini-swe-agent trajectory (info.model_stats and the per-command return
    codes; the file is gzipped in some runs); token totals from agent/trajectory.json when that file is still there.
    Only these fields are read; info.config and the message texts are never printed."""
    import gzip
    p = tr + 'agent/mini-swe-agent.trajectory.json'
    try:
        if os.path.exists(p):
            d = json.load(open(p))
        elif os.path.exists(p + '.gz'):
            d = json.load(gzip.open(p + '.gz', 'rt'))
        else:
            return None
    except Exception:
        return None
    ms = (d.get('info') or {}).get('model_stats') or {}
    to = 0
    for m in d.get('messages') or []:
        ex = (m.get('extra') or {}) if isinstance(m, dict) else {}
        ei = ex.get('exception_info') or ''
        if ex.get('returncode') == -1 and isinstance(ei, str) and ei.startswith('An error occurred while executing the command'):
            to += 1
    u = dict(cost=float(ms.get('instance_cost') or 0), steps=int(ms.get('api_calls') or 0), timeouts=to, prompt=None, cached=None, completion=None)
    try:
        fm = json.load(open(tr + 'agent/trajectory.json')).get('final_metrics') or {}
        u.update(prompt=int(fm.get('total_prompt_tokens') or 0), cached=int(fm.get('total_cached_tokens') or 0), completion=int(fm.get('total_completion_tokens') or 0))
    except Exception:
        pass
    return u


def _one(a):
    run, t = a
    tr = latest(run, t)
    if not tr:
        return run, t, None
    u = usage(tr) or {}
    return run, t, dict(passed=reward(tr), run=run, **u)


def cell(method, seed):
    """{task: dict(pass, cost, steps, ...)} for one method and seed"""
    from multiprocessing import Pool
    jobs, seen = [], set()
    for run in METHODS[method][seed]:
        for t in TASKS:
            if t not in seen and os.path.isdir(f'{R}/{run}/{t}'):
                seen.add(t); jobs.append((run, t))
    out = {}
    with Pool(16) as pool:
        for run, t, d in pool.imap_unordered(_one, jobs, chunksize=4):
            if d:
                out[t] = d
    return out


def stage1_cost(method, seed):
    """cost of the first-stage localization runs: every trial folder counts, valid or not, because the money was spent"""
    run = STAGE1[method].format(s=seed)
    tot, n = 0.0, 0
    for t in TASKS:
        for tr in trials(run, t):
            u = usage(tr)
            if u:
                tot += u['cost']; n += 1
    return tot, n


def brief_cost():
    """model cost of writing the 113 task briefs (one gpt-5.6-terra call each), from the usage stored with each page"""
    tot, n, toks = 0.0, 0, collections.Counter()
    for t in TASKS:
        p = f'{ROOT}/out/reb_pages_v4/{t}.json'
        if not os.path.exists(p):
            continue
        u = json.load(open(p)).get('usage') or {}
        inp = u.get('input_tokens') or u.get('prompt_tokens') or 0
        cached = ((u.get('input_tokens_details') or u.get('prompt_tokens_details') or {}).get('cached_tokens')) or 0
        outp = u.get('output_tokens') or u.get('completion_tokens') or 0
        tot += ((inp - cached) * PRICE['inp'] + cached * PRICE['cached'] + outp * PRICE['out']) / 1e6
        toks.update(inp=inp, cached=cached, out=outp); n += 1
    return tot, n, dict(toks)


def sign_p(w, l):
    n = w + l
    if n == 0:
        return 1.0
    k = min(w, l)
    return min(1.0, 2 * sum(math.comb(n, i) for i in range(k + 1)) / 2 ** n)


def main():
    os.makedirs(OUT, exist_ok=True)
    print(f'tasks {len(TASKS)}: development {len(DEV)}, held-out {len(HELD)}, pilot {len(REST)}')
    C = {m: {s: cell(m, s) for s in METHODS[m]} for m in METHODS}
    res = {}
    print(f'\n{"method":34s} {"seed":>4s} {"valid":>5s} {"all 113":>8s} {"held 63":>8s} {"dev 39":>7s} {"pilot 11":>8s} {"$ agent/task":>12s} {"steps":>6s} {"t/o":>5s} | held-out 63 | {"prompt M":>9s} {"cached %":>8s} {"compl K":>8s}')
    for m in METHODS:
        res[m] = {}
        for s, c in C[m].items():
            v = list(c.values())
            if not v:
                continue
            p = lambda ts: f'{sum(c[t]["passed"] for t in ts if t in c)}/{sum(1 for t in ts if t in c)}'
            have = [x for x in v if 'cost' in x]
            tok = [x for x in have if x.get('prompt')]
            row = dict(valid=len(v), passed=sum(x['passed'] for x in v), held=p(HELD), dev=p(DEV), pilot=p(REST),
                       cost=st.mean(x['cost'] for x in have), cost_total=sum(x['cost'] for x in have), steps=st.mean(x['steps'] for x in have),
                       timeouts=st.mean(x['timeouts'] for x in have), with_tokens=len(tok),
                       prompt=(st.mean(x['prompt'] for x in tok) if tok else None), cached=(sum(x['cached'] for x in tok) / max(1, sum(x['prompt'] for x in tok)) if tok else None),
                       completion=(st.mean(x['completion'] for x in tok) if tok else None),
                       held_cost=st.mean(c[t]['cost'] for t in HELD if t in c), held_steps=st.mean(c[t]['steps'] for t in HELD if t in c), held_timeouts=st.mean(c[t]['timeouts'] for t in HELD if t in c))
            res[m][s] = row
            tk = f'{row["prompt"] / 1e6:9.2f} {100 * row["cached"]:8.1f} {row["completion"] / 1e3:8.1f} (n={len(tok)})' if tok else '        -        -        -'
            print(f'{m:34s} {s:4d} {row["valid"]:5d} {row["passed"]:4d}/{row["valid"]:<3d} {row["held"]:>8s} {row["dev"]:>7s} {row["pilot"]:>8s} {row["cost"]:12.3f} {row["steps"]:6.1f} {row["timeouts"]:5.2f} | held: ${row["held_cost"]:.3f} {row["held_steps"]:.1f} steps {row["held_timeouts"]:.2f} to | {tk}')
    print('\ntwo runs (seeds 1 and 2) summed, and paired sign tests by task (sum of the two runs per task)')
    two = {}
    for m in METHODS:
        if 1 in C[m] and 2 in C[m]:
            two[m] = {t: C[m][1][t]['passed'] + C[m][2][t]['passed'] for t in TASKS if t in C[m][1] and t in C[m][2]}
    refs = {'RepoCue brief': 'None (RepoCue batches)', 'CodeWiki': 'None (baseline batch)', 'RepoGraph': 'None (baseline batch)',
            'Code-Anchor two-stage, annotated': 'None (baseline batch)', 'Code-Anchor two-stage, plain': 'None (baseline batch)'}
    for m, d in two.items():
        line = f'  {m:34s} all {sum(d.values())}/{2 * len(d)}  held {sum(d[t] for t in HELD if t in d)}/{2 * sum(1 for t in HELD if t in d)}  dev {sum(d[t] for t in DEV if t in d)}/{2 * sum(1 for t in DEV if t in d)}'
        if m in refs:
            r = two[refs[m]]
            for name, ts in (('all', TASKS), ('held', HELD)):
                w = sum(1 for t in ts if t in d and t in r and d[t] > r[t]); l = sum(1 for t in ts if t in d and t in r and d[t] < r[t])
                line += f'  | vs {refs[m].split("(")[1][:-1]} on {name}: higher {w}, lower {l}, p={sign_p(w, l):.3f}'
        print(line)
        res[m]['two_runs'] = dict(all=[sum(d.values()), 2 * len(d)], held=[sum(d[t] for t in HELD if t in d), 2 * sum(1 for t in HELD if t in d)])
    # None pooled over the five full runs
    pool = [C['None (baseline batch)'][s] for s in (1, 2, 3)] + [C['None (RepoCue batches)'][s] for s in (1, 2)]
    print(f'\nNone, five runs pooled: {sum(x["passed"] for c in pool for x in c.values())}/{sum(len(c) for c in pool)}; per run {[sum(x["passed"] for x in c.values()) for c in pool]}')
    bc, bn, bt = brief_cost()
    print(f'\nbrief writing: {bn} pages, ${bc:.2f} total, ${bc / max(1, bn):.4f} per page; tokens {bt}')
    res['brief_writing'] = dict(pages=bn, total=bc, per_page=bc / max(1, bn), tokens=bt)
    for m in STAGE1:
        for s in (1, 2):
            tot, n = stage1_cost(m, s)
            print(f'{m} stage 1, seed {s}: ${tot:.2f} over {n} trial folders (${tot / 113:.3f} per task)')
            res[m][f'stage1_seed{s}'] = dict(total=tot, trials=n)
    json.dump(res, open(f'{OUT}/cost_table.json', 'w'), indent=1)
    print(f'\nwritten {OUT}/cost_table.json')


def pro():
    """the 51-task hard subset of SWE-bench Pro v2: pass counts and solver cost per method and seed"""
    P = sorted(t for t in os.listdir(f'{R}/tb_deepswe_none_seed1') if t.startswith('instance_'))
    cw = sorted(t for t in P if os.path.isdir(f'{R}/tb_cwh51_deepswe_reb_seed1/{t}'))
    M = {'None': {s: [f'tb_deepswe_none_seed{s}'] for s in (1, 2, 3)}, 'CodeWiki (43 tasks)': {s: [f'tb_cwh51_deepswe_reb_seed{s}'] for s in (1, 2)},
         'RepoGraph': {s: [f'tbrg_deepswe_reb_seed{s}', f'tbrgml_deepswe_reb_seed{s}'] for s in (1, 2)},
         'Code-Anchor two-stage, annotated': {s: [f'tbca2s2a_deepswe_reb_seed{s}'] for s in (1, 2)},
         'Code-Anchor two-stage, plain': {s: [f'tbca2s2p_deepswe_reb_seed{s}'] for s in (1, 2)}}
    out = {}
    print(f'\nSWE-bench Pro v2 hard subset: {len(P)} tasks; CodeWiki generated for {len(cw)}')
    for m, sd in M.items():
        for s, runs in sd.items():
            d = {}
            for run in runs:
                for t in P:
                    if t in d or not os.path.isdir(f'{R}/{run}/{t}'):
                        continue
                    tr = latest(run, t)
                    if tr:
                        u = usage(tr) or {}
                        d[t] = dict(p=reward(tr), cost=u.get('cost', 0), steps=u.get('steps', 0))
            row = dict(passed=sum(x['p'] for x in d.values()), valid=len(d), passed43=sum(d[t]['p'] for t in cw if t in d), valid43=sum(1 for t in cw if t in d),
                       cost=st.mean(x['cost'] for x in d.values()), cost43=st.mean(d[t]['cost'] for t in cw if t in d), steps=st.mean(x['steps'] for x in d.values()))
            out[f'{m}|{s}'] = row
            print(f'  {m:34s} seed {s}: {row["passed"]}/{row["valid"]}  on the CodeWiki tasks {row["passed43"]}/{row["valid43"]}  solver ${row["cost"]:.3f} per task (${row["cost43"]:.3f} on the CodeWiki tasks)  steps {row["steps"]:.1f}')
    json.dump(out, open(f'{OUT}/cost_table_pro.json', 'w'), indent=1)


if __name__ == '__main__':
    main()
    pro()
