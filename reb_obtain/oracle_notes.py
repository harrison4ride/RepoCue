#!/usr/bin/env python3
"""oracle_notes.py -- the notes of the ceiling run: every lacking fact the readers listed for a task, given at the first change
to a source file (2026-12-08, docs 8.60).

Source: the readers' verdicts of docs 8.31 (out/hold_judge/verdicts), two runs per task of the half set (23 tasks, 77 facts,
9 decisive; skrub has none). The readers knew the hidden test results, so this is a ceiling, not a method.
gpt-5.6-terra (the agent's backbone writes what the agent is shown) turns the facts of each task into neutral
notes: same facts merged, every concrete detail kept, references to the earlier attempts removed, nothing added, no advice on
how to implement. Every note is checked against its facts before the run (docs 8.60).
Usage (from pipeline/): python3 reb_obtain/oracle_notes.py write | show
"""
import os, sys, json, time
import rc_paths
from concurrent.futures import ThreadPoolExecutor
ARGV = sys.argv[1:]; sys.argv = [sys.argv[0]]
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import kb2_ondemand4 as k4
k2, kt, td = k4.k2, k4.kt, k4.td
from common import ROOT

OUT = f'{ROOT}/out/hold_judge/oracle'
R = rc_paths.RUNS
SYSTEM = """You turn findings about a repository into notes for a coding agent that is about to change this repository.

The findings were written by people who read earlier attempts at the same task. Each says something about the repository at its starting state (existing code, tests, configuration, or how commands behave in this environment) that those attempts needed and lacked, with the place it refers to.

Write the notes:
- One note per distinct finding; merge findings that say the same thing.
- Keep every concrete detail of a finding: names, file paths, line numbers, values, the behaviour, and the consequence it states.
- State each note as a fact about the repository or the environment as it is now. Remove references to an earlier attempt or to what an agent did; keep the consequence in general form (for example, "a second definition placed earlier in the class is overridden by this one").
- Add nothing that is not in the findings. Do not say how to implement the task.

Reply with one JSON object and nothing else:
{"notes": [{"fact": "<the fact>", "where": "<file:line, or a short description when there is no source line>"}]}"""


def tasks():
    return json.load(open(R + '/half_heldout10_tasks.json')) + json.load(open(R + '/half_dev13_tasks.json'))


def facts(t):
    V = k2._verdicts()
    return [dict(seed=s, what=n['what'], where=str(n.get('where') or ''), decisive=bool(n.get('decisive')), by=n.get('needed_by_step'))
            for s in (1, 2) for n in (V.get((t, s)) or {}).get('needs') or []]


def ask(t, F):
    txt = '\n'.join(f'- {td.clean(f["what"])} (place: {td.clean(f["where"])})' for f in F)
    meta = dict(inp=0, cached=0, out=0, cost=0.0, error=None)
    for _ in range(3):
        try:
            r = kt.post(dict(model='gpt-5.6-terra', instructions=SYSTEM, input=[dict(role='user', content=f'Repository task: {t}\nFindings:\n{txt}')],
                             reasoning=dict(effort='high', summary='auto'), store=False))
            u = r.get('usage') or {}
            c = (u.get('input_tokens_details') or {}).get('cached_tokens') or 0
            meta['inp'] += (u.get('input_tokens') or 0) - c; meta['cached'] += c; meta['out'] += u.get('output_tokens') or 0
            text = '\n'.join(x.get('text', '') for o in (r.get('output') or []) if o.get('type') == 'message' for x in (o.get('content') or []) if isinstance(x, dict))
            j = json.JSONDecoder().raw_decode(text[text.index('{'):])[0]
            notes = [dict(fact=str(x['fact']).strip(), where=str(x.get('where') or '').strip()) for x in j.get('notes') or [] if isinstance(x, dict) and x.get('fact')]
            meta['error'] = None
            break
        except Exception as e:
            meta['error'] = type(e).__name__; notes = None
    meta['cost'] = round((meta['inp'] * kt.PRICE['inp'] + meta['cached'] * kt.PRICE['cached'] + meta['out'] * kt.PRICE['out']) / 1e6, 4)
    return notes, meta


def write():
    os.makedirs(OUT, exist_ok=True)
    T = [t for t in tasks() if facts(t)]

    def one(t):
        n, m = ask(t, facts(t))
        return t, n, m
    res = {}
    with ThreadPoolExecutor(4) as ex:
        for t, n, m in ex.map(one, T):
            res[t] = dict(facts=facts(t), notes=n, meta=m)
            print(f'{t[:40]:40s} facts {len(res[t]["facts"])} -> notes {len(n) if n is not None else "-"} ${m["cost"]:.3f} {m["error"] or ""}', flush=True)
    for t in tasks():
        res.setdefault(t, dict(facts=[], notes=[], meta=None))
    json.dump(res, open(f'{OUT}/oracle_notes.json', 'w'), indent=1)
    print(f'terra ${sum((v["meta"] or {}).get("cost", 0) for v in res.values()):.2f}; notes {sum(len(v["notes"] or []) for v in res.values())}')


def show():
    res = json.load(open(f'{OUT}/oracle_notes.json'))
    for t, v in res.items():
        print(f'## {t}')
        for f in v['facts']:
            print(f'  FACT s{f["seed"]} {"D" if f["decisive"] else "-"}: {f["what"]} | {f["where"][:120]}')
        for n in v['notes'] or []:
            print(f'  NOTE: {n["fact"]} | {n["where"][:120]}')


if __name__ == '__main__':
    {'write': write, 'show': show}.get(ARGV[0] if ARGV else '', lambda: print(__doc__))()
