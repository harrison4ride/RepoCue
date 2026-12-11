#!/usr/bin/env python3
"""kb2_ondemand3.py -- offline test of two changes to the note writers (2026-12-02, docs 8.49).

WHY. The notes that reach the agent are accurate and the agent follows them, but on lacking facts that were never
inspected the writers state few of them (docs 8.42: 4 of 22, 2 of 12 decisive). Two observations from the process, not
from any one failure: (1) 108 of 132 writer calls on that sample used all 8 of their views; (2) none of the three
questions asks about what the task statement leaves open, and in the live runs no note was ever written about such a
choice (docs 8.47: 77 notes at 17 decision points of kgateway and aiomonitor, none on the deciding choice).

ARMS (writers only; the model, its settings, the packet, the two views and the 3-note limit are those of kb2_ondemand2)
  A0   three writers (calls, tests, copies), at most 8 views each. On S1 the rows of 11-26 are reused, not re-run.
  A1   the same three writers, at most 16 views each (the one sentence of the instructions that names the limit says 16).
  R4   one more writer with the question `open` (below), at most 16 views.
  A2   A1 and R4 together (scored as their union; no extra call).
SAMPLES
  S1   out/hold_judge/ondemand2/sample_fresh.json: 22 lacking facts of 18 tasks outside the half set, 12 decisive, 44
       points with 4 control runs. They were looked at once on 11-26 (where each one was lost); neither change here was
       designed from them. This is the only sample that still has decisive facts.
  S2   out/hold_judge/ondemand3/sample_clean.json (command `sample3`): every lacking fact outside the half set that is in
       neither earlier sample, of the types sampled before (B behaviour, T test, C convention, S structure) and with a
       decision point at or before the step that needed it; the first and the last such point each. None is decisive
       (docs 8.42 said so; verified again). Never inspected. Plus 5 control runs drawn with random.Random(1202) from
       passed runs without a listed lacking fact that were not controls before.
  The correction this implies: an earlier plan (12-02) set a line on decisive facts among the unused facts.
  It cannot; they hold none. Decisive facts are measured on S1 only, and S1 is not untouched.
MEASURES
  viewed    no model. Per lacking fact and arm: did any writer open the cited lines (within 15 lines) with `src`, only
            the cited file, or neither.
  written   one blinded Opus 5.5 judge per part. Per run it sees the lacking facts the readers listed (docs 8.31) and
            the candidates of all arms at the sampled points, shuffled under anonymous ids, with no arm, role or
            delivery shown. Each candidate gets the lacking fact it states, or none, and stated / near / no. The A0
            candidates of S1 were judged on 11-26 too; agreement between the two judgings is reported.
  time and cost per writer call and per point (the slowest writer of a point is what an agent would wait for).
LINES, written before the first call
  views     A1 is kept only if its writers state at least 2 more lacking facts than A0 on S1 and at least 2 more on S2.
            If the cited lines are opened for no more facts than under A0 on S1 (9 of 22), say so and expect no gain.
  open      R4 is kept only if, on S1 and S2 together, it states at least 2 lacking facts that A1 does not state.
  stage B   the choice by Opus 5.5 (classify2 of kb2_ondemand2, unchanged) is run only if the best arm's writers state
            at least 5 of the 12 decisive facts of S1. Then, as on 11-26: delivered candidates state at least 5 of 12,
            at most 1.5 delivered per call, at most half of the control points receive one. Below any line: stop and
            report. No run with an agent follows from this file.
Usage: python3 reb_obtain/kb2_ondemand3.py sample3 | write ARM S1|S2 | viewed S1|S2 | judge-input S1|S2 [PARTS] | score S1|S2 | choose ARM S1|S2 | score-b ARM S1|S2
"""
import os, re, sys, json, time, glob, random, collections, statistics
from concurrent.futures import ThreadPoolExecutor
ARGV = sys.argv[1:]; sys.argv = [sys.argv[0]]
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import traj_dump as td
import kb2_ondemand2 as k2
import kb2_ondemand_terra as kt
from common import ROOT

OUT = f'{ROOT}/out/hold_judge/ondemand3'
SAMPLES = dict(S1=k2.OUT + '/sample_fresh.json', S2=OUT + '/sample_clean.json')
OPEN = ('YOUR QUESTION (three other writers have other questions for the same step): which decisions in the command does the task statement leave open, and how does this '
        'repository already decide them? List for yourself what the command newly fixes that the statement does not spell out or that can be read in two ways: the name or path of '
        'something public (a route, a command, an option, an exported symbol, a file), whether a field or an argument is required or optional and what its default is, which input '
        'forms are accepted, the shape and wording of output, which error is raised for which failure. For each of these find the nearest existing sibling of the same kind in the '
        'repository (the `convention`, `layout` and `inside` lines of the index, and grep for sibling routes, options, fields, commands and messages) and read how it decides the '
        'same question. Write a note only where the siblings agree on a habit and the command departs from it, or where the statement admits a second reading that the siblings '
        'follow and the command does not serve. Say what the siblings do, with file and line.')
ARMS = dict(A0=dict(cap=8, roles=('calls', 'tests', 'copies')), A1=dict(cap=16, roles=('calls', 'tests', 'copies')), R4=dict(cap=16, roles=('open',)))
UNION = dict(A0=('A0',), A1=('A1',), R4=('R4',), A2=('A1', 'R4'))
LIMIT = 'At most 8 calls.'


def system(role, cap):
    base = k2.system_for('calls').replace(k2.ROLES['calls'], OPEN) if role == 'open' else k2.system_for(role)
    assert base.count(LIMIT) == 1 and (role != 'open' or OPEN in base)
    return base.replace(LIMIT, f'At most {cap} calls.')


def items_of(name):
    return json.load(open(SAMPLES[name]))


def calls_of(items):
    return sorted({(i['task'], i['seed'], p) for i in items for p in i['points']})


def packet(t, s, p):
    """the packet of a point, built once and then read from disk so that every arm gets the same text"""
    for f in (f'{k2.OUT}/pkt2_{t}__s{s}__step{p}.md', f'{OUT}/pkt2_{t}__s{s}__step{p}.md'):
        if os.path.exists(f):
            return open(f).read()
    import hold_judge as hj
    tr, fu, V = hj.view(t, s)
    pkt, recs, st = k2.packet2(t, fu, V, p - 1, f'{t}__s{s}__step{p}')
    open(f'{OUT}/pkt2_{t}__s{s}__step{p}.md', 'w').write(pkt)
    return pkt


def rows(arm, name):
    """{(task, seed, step): row} of an arm on a sample; A0 on S1 comes from the run of 11-26"""
    D = {}
    if arm == 'A0' and name == 'S1':
        for l in open(k2.OUT + '/calls_s2.jsonl'):
            d = json.loads(l); D[(d['task'], d['seed'], d['step'])] = dict(task=d['task'], seed=d['seed'], step=d['step'], arm='A0', notes=d['notes'], writers=d['writers'])
        return D
    f = f'{OUT}/notes_{arm}_{name}.jsonl'
    if os.path.exists(f):
        for l in open(f):
            d = json.loads(l)
            if not all(m['error'] for m in d['writers'].values()):
                D[(d['task'], d['seed'], d['step'])] = d
    return D


def union_rows(arm, name):
    D = {}
    for a in UNION[arm]:
        for k, d in rows(a, name).items():
            x = D.setdefault(k, dict(task=d['task'], seed=d['seed'], step=d['step'], arm=arm, notes=[], writers={}))
            x['notes'] += [dict(n, src=a) for n in d['notes']]
            x['writers'].update({r: dict(m, cap=ARMS[a]['cap']) for r, m in d['writers'].items()})
    return D


# ------------------------------------------------------------------------------------------------ sample S2
def sample3():
    import hold_judge as hj
    os.makedirs(OUT, exist_ok=True)
    R = hj.R
    half = set(json.load(open(R + '/half_heldout10_tasks.json')) + json.load(open(R + '/half_dev13_tasks.json')))
    old = json.load(open(k2.OLD_SAMPLE)); fresh = json.load(open(SAMPLES['S1']))
    used = {(i['task'], i['seed'], i['what']) for i in old + fresh if i.get('kind', 'need') == 'need'}
    used_ctrl = {(i['task'], i['seed']) for i in old + fresh if i.get('kind') == 'control'}
    flat = [n for n in json.load(open(f'{ROOT}/out/hold_judge/needs_flat.json')) if n['task'] not in half and (n['task'], n['seed'], n['what']) not in used]
    print('unused lacking facts outside the half set:', len(flat), '| decisive:', sum(1 for n in flat if n['decisive']), '| types:', dict(collections.Counter(n['type'] for n in flat)))
    assert not any(n['decisive'] for n in flat)
    V = k2._verdicts()
    by = {(t, s, n['what']): n.get('needed_by_step') for (t, s), r in V.items() for n in (r.get('needs') or [])}
    pts, items, skipped = {}, [], []
    for n in sorted((n for n in flat if n['type'] in 'BTCS'), key=lambda n: (n['task'], n['seed'], n['what'])):
        key = (n['task'], n['seed'])
        if key not in pts:
            pts[key] = k2._points(*key)
        b = by.get((n['task'], n['seed'], n['what']))
        ok = [p for p in pts[key] if b is None or p <= b]
        if not ok:
            skipped.append((n['task'], n['seed'], n['type'], b)); continue
        items.append(dict(id=f'H{len(items) + 1:02d}', kind='need', decisive=False, type=n['type'], task=n['task'], seed=n['seed'], what=n['what'], where=n['where'], by=b,
                          points=sorted({ok[0], ok[-1]})))
    P = {}
    for l in open(f'{ROOT}/out/hold_judge/points.jsonl'):
        r = json.loads(l); P[(r['task'], r['seed'])] = r['reward']
    clean = sorted(key for key in V if key[0] not in half and P.get(key) == 1 and not (V[key].get('needs') or []) and key not in used_ctrl)
    rng = random.Random(1202)
    for j, (t, s) in enumerate(rng.sample(clean, min(5, len(clean))), 1):
        p = k2._points(t, s)
        if p:
            items.append(dict(id=f'K{j:02d}', kind='control', decisive=False, type='-', task=t, seed=s, what='', where='', by=None, points=[p[0]]))
    json.dump(items, open(SAMPLES['S2'], 'w'), indent=0)
    need = [i for i in items if i['kind'] == 'need']
    print('S2: lacking facts', len(need), dict(collections.Counter(i['type'] for i in need)), '| without a decision point before the step that needed them:', len(skipped), skipped,
          '| control runs', sum(i['kind'] == 'control' for i in items), 'of', len(clean), 'eligible | distinct calls', len(calls_of(items)), '| tasks', len({i['task'] for i in items}),
          '| runs', len({(i['task'], i['seed']) for i in items}))
    for i in items:
        print(f'  {i["id"]} {i["kind"]:7s} {i["type"]} {i["task"][:34]:34s} s{i["seed"]} by {i["by"]} points {i["points"]} | {i["what"][:90]}')


# ------------------------------------------------------------------------------------------------ writers
def write(arm, name):
    os.makedirs(OUT, exist_ok=True)
    assert arm in ARMS and not (arm == 'A0' and name == 'S1'), 'A0 on S1 is the run of 11-26'
    cap, roles = ARMS[arm]['cap'], ARMS[arm]['roles']
    kt.MAX_VIEWS = cap                                           # read by kt.write at call time; one arm per process
    calls = calls_of(items_of(name))
    done = set(rows(arm, name))
    todo = [c for c in calls if c not in done]
    path = f'{OUT}/notes_{arm}_{name}.jsonl'
    print(f'{arm} {name}: calls {len(calls)}, to do {len(todo)}, roles {roles}, views {cap}', flush=True)
    for t, s, p in todo:                                         # build the packets first, in this thread (git views are not thread-safe to build in parallel)
        packet(t, s, p)

    def one(c):
        t, s, p = c
        pkt = packet(t, s, p)
        with ThreadPoolExecutor(len(roles)) as ex:
            res = list(ex.map(lambda role: (role,) + kt.write(t, pkt, system(role, cap)), roles))
        return dict(task=t, seed=s, step=p, arm=arm, cap=cap, notes=[dict(n, role=role) for role, ns, _ in res for n in ns], writers={role: m for role, _, m in res})
    with ThreadPoolExecutor(3) as ex, open(path, 'a') as fh:
        for d in ex.map(one, todo):
            fh.write(json.dumps(d) + '\n'); fh.flush()
            w = d['writers']
            print(f'  {d["task"][:30]:30s} s{d["seed"]} step {d["step"]:2d} notes {len(d["notes"])} views {[m["views"] for m in w.values()]} {max(m["secs"] for m in w.values())}s '
                  f'${sum(m["cost"] for m in w.values()):.3f} err {[m["error"] for m in w.values() if m["error"]]}', flush=True)
    summary(arm, name)


def summary(arm, name):
    D = rows(arm, name)
    w = [m for d in D.values() for m in d['writers'].values()]
    if not w:
        print(arm, name, 'no rows'); return
    capv = ARMS[arm]['cap'] if arm in ARMS else 16
    print(f'{arm} {name}: points {len(D)} | writer calls {len(w)} | notes {sum(len(d["notes"]) for d in D.values())} | views per call mean {statistics.mean(m["views"] for m in w):.1f}, '
          f'at the limit {sum(1 for m in w if m["views"] >= capv)} | seconds per call median {statistics.median(m["secs"] for m in w):.0f} max {max(m["secs"] for m in w):.0f} | '
          f'wait per point median {statistics.median(max(m["secs"] for m in d["writers"].values()) for d in D.values()):.0f} max {max(max(m["secs"] for m in d["writers"].values()) for d in D.values()):.0f} | '
          f'terra ${sum(m["cost"] for m in w):.2f} (${statistics.mean(m["cost"] for m in w):.3f} per call) | errors {sum(1 for m in w if m["error"])}')


# ------------------------------------------------------------------------------------------------ viewed (no model)
SPAN = re.compile(r'([\w./@-]+\.(?:go|ts|tsx|js|jsx|mjs|py|rs|md|json|toml|yaml|yml|rst|txt|cfg))(?::(\d+)(?:-(\d+))?)?')


def spans(where):
    out = []
    for m in SPAN.finditer(where or ''):
        if m.group(2):
            out.append((m.group(1), int(m.group(2)), int(m.group(3) or m.group(2))))
        else:
            out.append((m.group(1), None, None))
    return out


def _same(a, b):
    a, b = a.lstrip('./'), b.lstrip('./')
    return a == b or a.endswith('/' + b) or b.endswith('/' + a)


def view_level(viewed, sp):
    """2: a src view covers cited lines (within 15); 1: a view names the cited file; 0: neither"""
    best = 0
    for v in viewed:
        parts = v.split(' ')
        if parts[0] == 'src' and len(parts) >= 3:
            m = re.match(r'^(\d+)-(\d+)$', parts[-1]); path = ' '.join(parts[1:-1])
            for f, a, b in sp:
                if _same(path, f):
                    best = max(best, 1)
                    if m and a is not None and int(m.group(1)) - 15 <= b and a <= int(m.group(2)) + 15:
                        best = 2
        elif parts[0] == 'grep':
            for f, a, b in sp:
                if f in v or os.path.basename(f) in v:
                    best = max(best, 1)
    return best


def viewed(name):
    items = [i for i in items_of(name) if i['kind'] == 'need']
    arms = [a for a in ('A0', 'A1', 'R4', 'A2') if all(rows(x, name) for x in UNION[a])]
    tot = {a: collections.Counter() for a in arms}; totd = {a: collections.Counter() for a in arms}
    names = ['neither', 'file only', 'LINES']
    print(f'{"fact":5s} {"":1s} {"task":28s} ' + ' '.join(f'{a:10s}' for a in arms) + ' cited')
    for it in items:
        sp = spans(it['where']); line = []
        for a in arms:
            D = union_rows(a, name)
            # a view asked for after the limit got no content, so only the first `cap` views of a writer count as opened
            vw = [v for p in it['points'] for m in (D.get((it['task'], it['seed'], p)) or dict(writers={}))['writers'].values() for v in (m.get('viewed') or [])[:m['cap']]]
            lv = view_level(vw, sp) if sp else 0
            tot[a][lv] += 1; totd[a][lv] += it['decisive']; line.append(names[lv])
        print(f'{it["id"]:5s} {"D" if it["decisive"] else "-"} {it["task"][:28]:28s} ' + ' '.join(f'{x:10s}' for x in line) + ' ' + it['where'][:70])
    for a in arms:
        print(f'{a}: cited lines opened for {tot[a][2]} of {len(items)} facts (decisive {totd[a][2]} of {sum(i["decisive"] for i in items)}), file only {tot[a][1]}, neither {tot[a][0]}')


# ------------------------------------------------------------------------------------------------ blinded judge
def judge_input(name, parts=2):
    items = items_of(name); V = k2._verdicts()
    arms = [a for a in ARMS if rows(a, name)]
    rng = random.Random(4100 + len(name) + sum(map(ord, name)))
    runs = sorted({(i['task'], i['seed']) for i in items if i['kind'] == 'need'})
    key = dict(items={}, needs={}, arms=arms, parts=parts)
    texts = [[] for _ in range(parts)]
    R = {a: rows(a, name) for a in arms}
    load = [0] * parts
    for k, (t, s) in enumerate(runs, 1):
        rid = f'r{k:02d}'
        L = [f'## RUN {rid}  task {t}', 'LACKING FACTS of this run:']
        needs = V[(t, s)].get('needs') or []
        for j, n in enumerate(needs, 1):
            key['needs'][f'{t}|{s}|{n["what"]}'] = f'{rid}-N{j}'
            L.append(f'[{rid}-N{j}] {n["what"]} (where: {n.get("where")})')
        cand = []
        for p in sorted({p for i in items if (i['task'], i['seed']) == (t, s) for p in i['points']}):
            for a in arms:
                d = R[a].get((t, s, p))
                if d:
                    cand += [(p, a, j, n) for j, n in enumerate(d['notes'], 1)]
        rng.shuffle(cand)
        L.append('CANDIDATES:')
        for j, (p, a, idx, n) in enumerate(cand, 1):
            xid = f'{rid}-X{j}'
            key['items'][xid] = dict(task=t, seed=s, step=p, arm=a, idx=idx, role=n['role'])
            L.append(f'- [{xid}] (step {p}) {n["fact"]} ({n["where"]}) In the command: {n["conflict"]}')
        if not cand:
            L.append('- (no candidate was written)')
        L.append('')
        part = load.index(min(load)); load[part] += len(cand) + len(needs)
        key.setdefault('run_part', {})[rid] = part + 1
        texts[part] += L
    for k in range(parts):
        open(f'{OUT}/judge_{name}_input_{k + 1}.md', 'w').write('\n'.join(texts[k]))
    json.dump(key, open(f'{OUT}/judge_{name}_key.json', 'w'))
    print(f'{name}: runs {len(runs)} | candidates {len(key["items"])} by arm {dict(collections.Counter(v["arm"] for v in key["items"].values()))} | parts {parts}: ' +
          ', '.join(f'{len(chr(10).join(texts[k]))} chars' for k in range(parts)) + f' | lacking facts listed {len(key["needs"])}')


def _labels(name):
    key = json.load(open(f'{OUT}/judge_{name}_key.json'))
    V = {}
    for f in sorted(glob.glob(f'{OUT}/judge_{name}_verdict_*.json')):
        for v in json.load(open(f)):
            V[v['id']] = v
    return key, V


RANK = {'stated': 2, 'near': 1}
NAME = {2: 'stated', 1: 'near', 0: 'absent'}


def score(name):
    items = items_of(name); need = [i for i in items if i['kind'] == 'need']
    key, V = _labels(name)
    missing = [x for x in key['items'] if x not in V]
    print(f'{name}: candidates {len(key["items"])}, judged {len(key["items"]) - len(missing)}, not judged {len(missing)} {missing[:8]}')
    nid = lambda i: key['needs'].get(f'{i["task"]}|{i["seed"]}|{i["what"]}')
    best = collections.defaultdict(collections.Counter)          # arm -> need id -> best label
    cnt = collections.defaultdict(collections.Counter)
    for xid, k in key['items'].items():
        v = V.get(xid) or {}
        lab = RANK.get(str(v.get('verdict', 'no')).lower(), 0) if v.get('need') else 0
        for arm, parts in UNION.items():
            if k['arm'] in parts:
                cnt[arm]['written'] += 1; cnt[arm]['states a lacking fact of its run'] += lab == 2; cnt[arm]['near'] += lab == 1
                if v.get('need'):
                    best[arm][v['need']] = max(best[arm][v['need']], lab)
        cnt['role ' + k['role'] + ' (' + k['arm'] + ')']['written'] += 1; cnt['role ' + k['role'] + ' (' + k['arm'] + ')']['states a lacking fact of its run'] += lab == 2
    arms = [a for a in ('A0', 'A1', 'R4', 'A2') if all(x in key['arms'] for x in UNION[a])]
    print(f'{"arm":4s} sampled facts stated / near / absent (of {len(need)})   decisive stated / near (of {sum(i["decisive"] for i in need)})   candidates   that state a lacking fact of their run')
    for a in arms:
        c = collections.Counter(NAME[best[a][nid(i)]] for i in need); d = collections.Counter(NAME[best[a][nid(i)]] for i in need if i['decisive'])
        print(f'{a:4s} {c["stated"]:3d} / {c["near"]:2d} / {c["absent"]:2d}                                {d["stated"]:2d} / {d["near"]:2d}                          {cnt[a]["written"]:4d}         '
              f'{cnt[a]["states a lacking fact of its run"]:3d} ({100 * cnt[a]["states a lacking fact of its run"] / max(1, cnt[a]["written"]):.0f}%), near {cnt[a]["near"]}')
    seen_f = OUT + '/s2_seen_in_s1.json'
    if name == 'S2' and os.path.exists(seen_f):                 # items that cite the same place as a fact of an earlier sample are not untouched
        seen = set(json.load(open(seen_f))); sub = [i for i in need if i['id'] not in seen]
        for a_ in arms:
            c = collections.Counter(NAME[best[a_][nid(i)]] for i in sub)
            print(f'   never inspected ({len(sub)} of {len(need)}): {a_} stated {c["stated"]} near {c["near"]} absent {c["absent"]}')
    for r in sorted(k for k in cnt if k.startswith('role ')):
        print(f'   {r:22s} written {cnt[r]["written"]:3d}, state a lacking fact {cnt[r]["states a lacking fact of its run"]}')
    if 'A1' in arms and 'R4' in arms:
        only = [i for i in need if best['R4'][nid(i)] == 2 and best['A1'][nid(i)] < 2]
        print(f'stated by R4 and not by A1: {len(only)} ' + str([i['id'] for i in only]))
    if 'A0' in arms and 'A1' in arms:
        print('stated by A1 and not by A0:', [i['id'] for i in need if best['A1'][nid(i)] == 2 and best['A0'][nid(i)] < 2], '| stated by A0 and not by A1:',
              [i['id'] for i in need if best['A0'][nid(i)] == 2 and best['A1'][nid(i)] < 2])
    print()
    for i in need:
        print(f'  {i["id"]} {"D" if i["decisive"] else "-"} {i["type"]} {i["task"][:26]:26s} ' + ' '.join(f'{a} {NAME[best[a][nid(i)]]:7s}' for a in arms) + f' | {i["what"][:70]}')
    for a in arms:
        for x in UNION[a] if a != 'A2' else ():
            summary(x, name) if not (x == 'A0' and name == 'S1') else None
    if name == 'S1' and 'A0' in key['arms']:                       # the same candidates were judged on 11-26
        ok = json.load(open(k2.OUT + '/judge_s2_key.json')); ov = {v['id']: v for v in json.load(open(k2.OUT + '/judge_s2_verdict.json'))}
        old = {}
        for xid, k in ok['items'].items():
            if k['cid'].startswith('T'):
                v = ov.get(xid) or {}
                old[(k['task'], k['seed'], k['step'], int(k['cid'][1:]))] = RANK.get(str(v.get('verdict', 'no')).lower(), 0) if v.get('need') else 0
        agree = collections.Counter()
        for xid, k in key['items'].items():
            if k['arm'] == 'A0' and xid in V:
                v = V[xid]; new = RANK.get(str(v.get('verdict', 'no')).lower(), 0) if v.get('need') else 0
                o = old.get((k['task'], k['seed'], k['step'], k['idx']))
                if o is not None:
                    agree[(NAME[o], NAME[new])] += 1
        n = sum(agree.values())
        print(f'\nagreement with the judging of 11-26 on the {n} A0 candidates (old label, new label): ' + ', '.join(f'{a}->{b} {c}' for (a, b), c in sorted(agree.items())) +
              f' | same label {sum(c for (a, b), c in agree.items() if a == b)} of {n}')


# ------------------------------------------------------------------------------------------------ stage B: the choice
def choose(arm, name):
    import hold_judge as hj
    D = union_rows(arm, name)
    path = f'{OUT}/choice_{arm}_{name}.jsonl'
    done = {}
    if os.path.exists(path):
        for l in open(path):
            d = json.loads(l)
            if not d['classifier']['error']:
                done[(d['task'], d['seed'], d['step'])] = d
    todo = [k for k in sorted(D) if k not in done]
    print(f'choice {arm} {name}: points {len(D)}, to do {len(todo)}', flush=True)

    def one(k):
        t, s, p = k
        tr, fu, V = hj.view(t, s)
        recs, st = k2.index2(t, fu, V, p - 1)
        scripts = [td.clean(r['text']) for r in recs if r.get('script')]
        keep, cm = k2.classify2(packet(t, s, p), D[k]['notes'], scripts)
        return dict(task=t, seed=s, step=p, arm=arm, delivered=keep, scripts=scripts, n_notes=len(D[k]['notes']), classifier=cm)
    with ThreadPoolExecutor(3) as ex, open(path, 'a') as fh:
        for d in ex.map(one, todo):
            fh.write(json.dumps(d) + '\n'); fh.flush()
            print(f'  {d["task"][:30]:30s} s{d["seed"]} step {d["step"]:2d} candidates {d["n_notes"]}+{len(d["scripts"])} delivered {d["delivered"]} {d["classifier"]["secs"]}s err {d["classifier"]["error"]}', flush=True)


def score_b(arm, name):
    items = items_of(name); need = [i for i in items if i['kind'] == 'need']; ctrl = [i for i in items if i['kind'] == 'control']
    key, V = _labels(name)
    D = union_rows(arm, name)
    C = {}
    for l in open(f'{OUT}/choice_{arm}_{name}.jsonl'):
        d = json.loads(l)
        if not d['classifier']['error']:
            C[(d['task'], d['seed'], d['step'])] = d
    lab = {}                                                      # (task, seed, step, source arm, idx) -> (need id, label)
    for xid, k in key['items'].items():
        v = V.get(xid) or {}
        lab[(k['task'], k['seed'], k['step'], k['arm'], k['idx'])] = (v.get('need'), RANK.get(str(v.get('verdict', 'no')).lower(), 0) if v.get('need') else 0)
    bestd = collections.Counter(); prec = collections.Counter(); nd = 0
    ctrl_runs = {(i['task'], i['seed']) for i in ctrl}
    for k, c in C.items():
        notes = D[k]['notes']; per = collections.Counter()
        for x in c['delivered']:
            nd += 1
            if x[0] == 'S':
                prec[('control' if k[:2] in ctrl_runs else 'need runs', 'script')] += 1; continue
            n = notes[int(x[1:]) - 1]; per[n['src']] += 0
            idx = [j for j, m in enumerate([m for m in notes if m['src'] == n['src']], 1) if m is n][0]
            nidv, lv = lab.get((k[0], k[1], k[2], n['src'], idx), (None, 0))
            if nidv:
                bestd[nidv] = max(bestd[nidv], lv)
            prec[('control' if k[:2] in ctrl_runs else 'need runs', NAME[lv])] += 1
    nid = lambda i: key['needs'].get(f'{i["task"]}|{i["seed"]}|{i["what"]}')
    a = collections.Counter(NAME[bestd[nid(i)]] for i in need); d = collections.Counter(NAME[bestd[nid(i)]] for i in need if i['decisive'])
    print(f'{arm} {name} delivered: all {len(need)}: stated {a["stated"]} near {a["near"]} absent {a["absent"]} | decisive {sum(i["decisive"] for i in need)}: stated {d["stated"]} near {d["near"]}')
    cd = [len((C.get((i['task'], i['seed'], i['points'][0])) or {}).get('delivered', [])) for i in ctrl]
    print(f'delivered {nd} at {len(C)} points = {nd / max(1, len(C)):.2f} per call; control points: {cd}')
    tot = sum(prec.values()); hit = prec[('need runs', 'stated')]
    print(f'precision: {hit} of {tot} delivered candidates state a lacking fact of their run ({100 * hit / max(1, tot):.0f}%); near {prec[("need runs", "near")]}; '
          f'in control runs {sum(v for (g, _), v in prec.items() if g == "control")}')
    print('Opus choice $%.2f (%d tokens), seconds median %.0f' % (sum(c['classifier']['cost'] for c in C.values()), sum(c['classifier']['tokens'] for c in C.values()),
                                                                  statistics.median(c['classifier']['secs'] for c in C.values())))
    for i in need:
        print(f'  {i["id"]} {"D" if i["decisive"] else "-"} {i["type"]} {i["task"][:28]:28s} delivered {NAME[bestd[nid(i)]]:7s} | {i["what"][:80]}')


if __name__ == '__main__':
    cmd = ARGV[0] if ARGV else ''
    if cmd == 'sample3':
        sample3()
    elif cmd == 'write':
        write(ARGV[1], ARGV[2])
    elif cmd == 'summary':
        summary(ARGV[1], ARGV[2])
    elif cmd == 'viewed':
        viewed(ARGV[1])
    elif cmd == 'judge-input':
        judge_input(ARGV[1], int(ARGV[2]) if len(ARGV) > 2 else 2)
    elif cmd == 'score':
        score(ARGV[1])
    elif cmd == 'choose':
        choose(ARGV[1], ARGV[2])
    elif cmd == 'score-b':
        score_b(ARGV[1], ARGV[2])
    else:
        print(__doc__)
