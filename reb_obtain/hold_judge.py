#!/usr/bin/env python3
"""hold_judge.py -- material for judging the runs of the hold version by reading (2026-11-24, docs 8.31).

Questions (11-24): for every delivery, was the moment right, was the content what the agent needed, was it
sufficient; and how many cases are a bad decision of the decision model against a knowledge base that lacks the content.

  build     for the 90 runs of ph_deepswe_reb_seed{1,2} (held-out 20 + development 25): rebuild every decision point as the
            gateway saw it (hold_notes.candidates on the history with the held command restored and appended text put
            back), ask the decision model again for the probability of every candidate (the gateway logged only the fired
            ones), and write one dossier per run plus one file per task.
            -> out/hold_judge/points.jsonl, out/hold_judge/dossier/<task>__s<seed>.md, <task>__task.md
  views for the readers (every printed line passes traj_dump.clean):
    steps TASK SEED A-B [--full]     the steps in detail; a held step shows the command the agent issued
    patch TASK SEED [SUBSTR]         the final patch of the run (files whose path contains SUBSTR)
    fails TASK SEED [REGEX]          hidden-test result: counts, failed test names, output lines around them or around REGEX
    kb TASK REGEX [--path SUBSTR]    facts of the note store whose text or path matches
    src TASK PATH [A-B]              a file of the repository at the base commit, with line numbers
    grep TASK REGEX [PATH ...]       git grep at the base commit
    hidden TASK [REGEX]              the hidden test patch (lines around REGEX)
    solution TASK [SUBSTR]           the reference solution patch
    shown TASK SEED STEP REGEX [--cmd]   lines matching REGEX that the agent had on screen before STEP (tool outputs; --cmd adds its commands)
    why TASK SEED REF                what happened to one store fact at every decision point of the run (not linked, left out, cut, scored)
Never opens config.json, result.json or trial.log of a trial.
"""
import sys, os, re, json, hashlib, difflib, threading, collections
import rc_paths
from concurrent.futures import ThreadPoolExecutor
ARGV = sys.argv[1:]; sys.argv = [sys.argv[0]]
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import core_blocks as cb
import heldout_tally as ht
import traj_dump as td
import fastjudge_replay as fj
import file_notes as fn
import pins
import hold_notes as hn

R = cb.R
OUT = rc_paths.DATA + '/out/hold_judge'
TASKS_ROOT = rc_paths.DEEPSWE + '/tasks'
BLOCKS = {'heldout20': json.load(open(R + '/pins_heldout20_tasks.json')), 'dev25': json.load(open(R + '/pins_dev25_tasks.json'))}
RUN = 'ph_deepswe_reb_seed'
HELD, INJ = {}, {}
for _p, _s, _k in ((R + '/plugin_gateway/held.jsonl', HELD, 'arguments'), (R + '/plugin_gateway/inject.jsonl', INJ, 'text')):
    if os.path.exists(_p):
        for _l in open(_p):
            try:
                _d = json.loads(_l)
                if _k == 'arguments' or _d.get('mode') == 'nhold':
                    _s[_d['call_id']] = _d[_k]
            except Exception:
                pass
REF = re.compile(r'\(ref ([0-9a-f]{6})\)')
_LOCK = threading.Lock()


def view(task, seed):
    """the run as the gateway saw it: a held call carries the command the agent issued, an appended text is back in the output"""
    tr = ht.latest(f'{RUN}{seed}', task)
    first_user, steps = td.load(tr)
    V = []
    for s in steps:
        if not s['calls']:
            continue
        calls = []
        for c in s['calls']:
            c = dict(c)
            if c.get('cid') in HELD:
                c['seen'] = c['cmd']; c['cmd'] = td._cmd(HELD[c['cid']]); c['held'] = True
            if c.get('cid') in INJ:
                c['inj'] = INJ[c['cid']]; c['out'] = (c.get('out') or '') + c['inj']
            calls.append(c)
        V.append(dict(s, calls=calls))
    return tr, first_user, V


def _cache():
    d = {}
    p = OUT + '/probs.jsonl'
    if os.path.exists(p):
        for l in open(p):
            try:
                r = json.loads(l); d[r['k']] = r
            except Exception:
                pass
    return d


def ask(cache, inp, recs):
    k = hashlib.sha1((inp + '|' + ','.join(r['id'] + r['ref'] for r in recs)).encode()).hexdigest()
    if k in cache:
        return cache[k]['probs'], 0
    res = fj.decide(inp, hn.questions(recs))
    probs = {a['name']: {p['label']: round(p['probability'], 4) for p in a.get('probabilities', [])} for a in res.get('answers', [])}
    tok = (res.get('usage') or {}).get('input_tokens', 0)
    with _LOCK:
        cache[k] = dict(k=k, probs=probs, tokens=tok)
        with open(OUT + '/probs.jsonl', 'a') as fh:
            fh.write(json.dumps(cache[k]) + '\n')
    return probs, tok


def points(task, seed, cache):
    tr, first_user, V = view(task, seed)
    dps, tokens = [], 0
    for i, s in enumerate(V):
        cmd = '\n'.join(c['cmd'] for c in s['calls'])
        recs, st = hn.candidates(task, first_user, cmd, V[:i])
        if not st['new']:
            continue
        probs = {}
        for k in range(0, len(recs), hn.PER_CALL):
            part = recs[k:k + hn.PER_CALL]
            try:
                pr, tk = ask(cache, hn.judge_input(fj.task_text(first_user), V, i, part), part)
            except Exception as e:
                pr, tk = {}, 0
                print('  decision call failed', task, seed, i + 1, type(e).__name__, flush=True)
            probs.update(pr); tokens += tk
        hit, hold = hn.fired(probs, recs, st) if recs else ([], st['first'] and not st['held'])
        seen = '\n'.join(c.get('seen') or '' for c in s['calls'])
        inj = '\n'.join(c.get('inj') or '' for c in s['calls'])
        actual = REF.findall(seen) if hn.HOLD_MARK in seen else REF.findall(inj)
        nxt = '\n'.join(c['cmd'] for c in V[i + 1]['calls']) if i + 1 < len(V) else ''
        after = None
        if hn.HOLD_MARK in seen:
            if nxt.strip() == cmd.strip():
                after = 'the next command is identical to the held one'
            else:
                df = [x for x in difflib.unified_diff(cmd.split('\n'), nxt.split('\n'), lineterm='', n=0) if not x.startswith(('---', '+++', '@@'))]
                after = f'the next command differs from the held one in {len(df)} lines ({len(cmd)} -> {len(nxt)} characters)'
        dps.append(dict(step=i + 1, first=st['first'], hold_step=bool(st['first'] and not st['held']), new=st['new'], pool=st['pool'],
                        x_given=st['x_given'], x_page=st['x_page'], x_shown=st['x_shown'], delivered_before=st['delivered'],
                        cands=[dict(id=r['id'], ref=r['ref'], cls=r['cls'], kind=r['kind'], path=r['path'], cited=r['cited'], line=r['line'], text=r['text'],
                                    needed=(probs.get(r['id']) or {}).get('Needed'), related=(probs.get(r['id']) or {}).get('Related')) for r in recs],
                        fired_replay=[r['ref'] for r in hit], delivered=actual,
                        mode=('hold' if hn.HOLD_MARK in seen else 'append' if actual else 'none'), after_hold=after))
    return dict(task=task, seed=seed, trial=tr, reward=ht.reward(tr), n_steps=len(V), points=dps, judge_tokens=tokens), first_user, V


def _trim(s, head, tail):
    s = s or ''
    return s if len(s) <= head + tail + 60 else s[:head] + f'\n... [{len(s) - head - tail} characters omitted] ...\n' + s[-tail:]


def verifier(tr):
    try:
        rw = json.load(open(tr + 'verifier/reward.json'))
    except Exception:
        rw = {}
    failed = []
    for f in ('verifier/ctrf.json',):
        try:
            for t in json.load(open(tr + f)).get('results', {}).get('tests', []):
                if t.get('status') != 'passed':
                    failed.append(f'{t.get("name")} [{t.get("status")}]')
        except Exception:
            pass
    return rw, failed


def patch_stat(tr):
    try:
        s = open(tr + 'artifacts/model.patch', errors='replace').read()
    except Exception:
        return []
    rows, cur = [], None
    for l in s.split('\n'):
        if l.startswith('diff --git'):
            cur = [l.split(' b/')[-1], 0, 0]; rows.append(cur)
        elif cur and l.startswith('+') and not l.startswith('+++'):
            cur[1] += 1
        elif cur and l.startswith('-') and not l.startswith('---'):
            cur[2] += 1
    return rows


def dossier(rec, first_user, V, block):
    t, seed, tr = rec['task'], rec['seed'], rec['trial']
    by = {p['step']: p for p in rec['points']}
    rw, failed = verifier(tr)
    L = [f'# {t}  run {seed}  ({block})  reward {rec["reward"]}', '',
         f'Hidden tests: fail-to-pass {rw.get("f2p_passed")}/{rw.get("f2p_total")}, pass-to-pass {rw.get("p2p_passed")}/{rw.get("p2p_total")}.']
    if failed:
        L.append(f'Tests not passed ({len(failed)}): ' + '; '.join(failed[:25]) + (' ...' if len(failed) > 25 else ''))
    L += ['', 'Final patch: ' + (', '.join(f'{p} +{a}/-{b}' for p, a, b in patch_stat(tr)) or '(none)'), '',
          f'Decision points in this run: {len(rec["points"])} (steps {", ".join(str(p["step"]) for p in rec["points"]) or "-"}). '
          f'Deliveries: ' + ('; '.join(f'step {p["step"]} {p["mode"]} {p["delivered"]}' for p in rec['points'] if p['delivered']) or 'none'), '',
          f'## Trajectory ({len(V)} steps). Task statement and step-1 page are in {t}__task.md', '']
    for i, s in enumerate(V, 1):
        L.append(f'### step {i}/{len(V)}  clock {td.clock(s["clock"])}')
        if s.get('says'):
            L.append('says: ' + td.clean(s['says'])[:600].replace('\n', ' '))
        p = by.get(i)
        for c in s['calls']:
            L.append('$ ' + _trim(td.clean(td.short_cmd(c['cmd'], False)), 1500, 500))
            if c.get('held'):
                L.append('--> THIS COMMAND WAS HELD BACK BY THE PLUG-IN AND DID NOT RUN. The agent saw the hold text with the facts listed in the decision point below.')
            else:
                o = td.clean(hn.plain(c.get('out') or ''))
                if c.get('inj'):
                    o = o.replace(td.clean(c['inj']), '').rstrip()
                L.append(f'--> rc={c["rc"]}' + ('  *** TIMEOUT (30-second limit) ***' if c['to'] else ''))
                L.append(_trim(o, 800, 400))
        if p:
            L.append(f'>>> DECISION POINT at step {i}: the command edits for the first time {p["new"]}. '
                     + ('This is the first edit of the run (the hold step).' if p['hold_step'] else 'A later first edit of another file (facts can only be appended after the output).'))
            L.append(f'>>> store facts linked to this command: {p["pool"]}; left out because already on the step-1 page {p["x_page"]}, because the agent had displayed the cited '
                     f'line {p["x_shown"]}, because given earlier in this run {p["x_given"]}; candidates scored by the decision model: {len(p["cands"])}')
            for c in sorted(p['cands'], key=lambda c: -(c['needed'] or 0)):
                mark = 'DELIVERED' if c['ref'] in p['delivered'] else ''
                L.append(f'>>>   [{c["ref"]}] P(Needed)={c["needed"] if c["needed"] is not None else "?"} P(Related)={c["related"] if c["related"] is not None else "?"} '
                         f'{c["cls"]:7s} {c["kind"] or "":11s} {mark:9s} about {c["path"]}: {c["text"]}')
            L.append(f'>>> delivered in this run at this step: {p["mode"]} {p["delivered"] or ""}'
                     + (f' (a replay of the decision model now fires {p["fired_replay"]})' if p['fired_replay'] != p['delivered'] else ''))
            if p['after_hold']:
                L.append('>>> after the hold: ' + p['after_hold'])
        L.append('')
    open(f'{OUT}/dossier/{t}__s{seed}.md', 'w').write('\n'.join(L))
    return len('\n'.join(L))


def task_file(t, first_user):
    m = re.search(r'Please solve this issue:\s*(.*?)(?:\n\s*## Repository knowledge available|\Z)', first_user or '', re.S)
    stmt = td.clean((m.group(1) if m else first_user or '').strip())
    page = td.clean(fn.page_of(first_user))
    kb = hn.load(t)
    L = [f'# {t}', '', '## Task statement given to the agent', stmt[:14000], '',
         '## Step-1 page given with the task (the v4 page; the agent has it from the start)', page[:14000], '',
         '## Where things are', f'- hidden tests: {TASKS_ROOT}/{t}/tests/test.patch', f'- reference solution: {TASKS_ROOT}/{t}/solution/solution.patch',
         f'- note store: {len(kb)} files, {sum(len(v) for v in kb.values())} facts (search it with: python3 reb_obtain/hold_judge.py kb {t} REGEX)']
    open(f'{OUT}/dossier/{t}__task.md', 'w').write('\n'.join(L))


def build():
    os.makedirs(OUT + '/dossier', exist_ok=True)
    cache = _cache()
    jobs = [(b, t, s) for b, ts in BLOCKS.items() for t in ts for s in (1, 2)]

    def one(j):
        b, t, s = j
        rec, fu, V = points(t, s, cache)
        n = dossier(rec, fu, V, b)
        if s == 1:
            task_file(t, fu)
        rec['block'] = b; rec['dossier_chars'] = n
        return rec
    with ThreadPoolExecutor(8) as ex:
        recs = list(ex.map(one, jobs))
    with open(OUT + '/points.jsonl', 'w') as fh:
        for r in recs:
            fh.write(json.dumps(r) + '\n')
    T = collections.Counter()
    for r in recs:
        T['runs'] += 1; T['decision points'] += len(r['points']); T['judge tokens (new calls)'] += r['judge_tokens']; T['dossier chars'] += r['dossier_chars']
        for p in r['points']:
            T['points with candidates'] += bool(p['cands']); T['candidates'] += len(p['cands'])
            T['points with a delivery'] += bool(p['delivered']); T['delivered facts'] += len(p['delivered'])
            T['points where the replay fires the same set'] += sorted(p['fired_replay']) == sorted(p['delivered'])
            T['points where the replay fires and the run delivered nothing'] += bool(p['fired_replay']) and not p['delivered']
            T['points where the run delivered and the replay fires nothing'] += bool(p['delivered']) and not p['fired_replay']
    for k, v in T.items():
        print(f'{k}: {v}')
    print(f'decision model cost of the new calls ${T["judge tokens (new calls)"] * 0.10 / 1e6:.2f}')


def trace(task, first_user, cmd, prev):
    """what hold_notes.candidates did with every store fact linked to this command -> (new files, {ref: (class, status)}) or None"""
    kb = hn.load(task)
    edits = pins.edited_files(task, cmd)
    if not kb or not edits or hn.SUBMIT in (cmd or ''):
        return None
    handled = set()
    for s in prev:
        handled.update(pins.edited_files(task, '\n'.join(c['cmd'] for c in s['calls'])))
    new = [f for f in edits if f not in handled]
    raw = '\n'.join(c.get('out') or '' for s in prev for c in s['calls'])
    if not new:
        return None
    if raw.count('- (ref ') >= hn.RUN_MAX:
        return new, {}
    page = fn.page_of(first_user)
    shown_n = hn.norm('\n'.join(hn.plain(c.get('out') or '') for s in prev for c in s['calls']))
    pool, status = [], {}

    def add(path, f, cls):
        ref = fn.ref_of(path, f)
        if ref in status:
            return
        if f'(ref {ref})' in raw:
            status[ref] = (cls, 'left out: given earlier in this run'); return
        if fn.on_page(page, path, f):
            status[ref] = (cls, 'left out: already on the step-1 page'); return
        cited, line = str(f.get('file') or ''), f.get('line')
        if hn.displayed(task, shown_n, cited or path, line):
            status[ref] = (cls, 'left out: the agent had displayed the cited line'); return
        fact = td.clean(str(f.get('fact') or ''))[:300]
        if not fact:
            status[ref] = (cls, 'left out: empty text'); return
        anchor = f'{cited}:{line}' if cited and line else cited
        pool.append(dict(ref=ref, cls=cls, text=fact if (not anchor or anchor in fact) else f'{fact} ({anchor})'))
        status[ref] = (cls, 'candidate, scored by the decision model')
    for p in new:
        for f in kb.get(p) or []:
            add(p, f, 'changed')
    for p in hn.deps(task, cmd, set(edits) | handled, new[0]):
        for f in kb.get(p) or []:
            add(p, f, 'used')
    ci = hn.cites(task)
    for e in new:
        for p, f in ci.get(e, []):
            if p not in handled and p not in edits:
                add(p, f, 'cites')
    if len(pool) > hn.MAX_CAND:
        ed, tk = hn._ids(cmd), hn._ids(first_user[:6000])
        for k, r in enumerate(pool):
            w = hn._ids(r['text'])
            r['_k'] = (-(2 * len(w & ed) + len(w & tk)), hn.CLS.index(r['cls']), k)
        for k, r in enumerate(sorted(pool, key=lambda r: r['_k'])):
            if k >= hn.MAX_CAND:
                status[r['ref']] = (r['cls'], f'cut: rank {k + 1} of {len(pool)} linked facts, only the first {hn.MAX_CAND} go to the decision model')
    return new, status


def _show(text, cap=30000):
    text = td.clean(text)
    print(text if len(text) <= cap else text[:cap] + f'\n... [{len(text) - cap} characters omitted; narrow the request]')


def main():
    a = ARGV
    if not a:
        print(__doc__); return
    cmd = a[0]
    if cmd == 'build':
        return build()
    t = a[1]
    if cmd == 'steps':
        tr, fu, V = view(t, int(a[2]))
        lo, hi = (int(x) for x in a[3].split('-')) if len(a) > 3 and re.match(r'^\d+-\d+$', a[3]) else (1, len(V))
        full = '--full' in a
        for i, s in enumerate(V, 1):
            if not lo <= i <= hi:
                continue
            print(f'\n=================== step {i} of {len(V)} | clock {td.clock(s["clock"])}')
            if s.get('thinks'):
                print('[reasoning summary] ' + td.clean(s['thinks'])[:2500])
            if s.get('says'):
                print('[agent says] ' + td.clean(s['says'])[:2500])
            for c in s['calls']:
                print('$ ' + td.clean(td.short_cmd(c['cmd'], full)))
                if c.get('held'):
                    print('--> HELD BACK BY THE PLUG-IN, DID NOT RUN. The agent saw:\n' + td.clean(c['seen']))
                    continue
                o = td.clean(hn.plain(c.get('out') or ''))
                print(f'--> rc={c["rc"]}' + ('  *** TIMEOUT (30-second limit) ***' if c['to'] else ''))
                print(_trim(o, 6000 if full else 2500, 2500 if full else 1200))
    elif cmd == 'patch':
        tr = ht.latest(f'{RUN}{a[2]}', t)
        s = open(tr + 'artifacts/model.patch', errors='replace').read()
        parts = re.split(r'(?m)^(?=diff --git )', s)
        sub = a[3] if len(a) > 3 else ''
        _show(''.join(p for p in parts if sub in p.split('\n', 1)[0]), 40000)
    elif cmd == 'fails':
        tr = ht.latest(f'{RUN}{a[2]}', t)
        rw, failed = verifier(tr)
        print('reward', rw.get('reward'), '| fail-to-pass', rw.get('f2p_passed'), '/', rw.get('f2p_total'), '| pass-to-pass', rw.get('p2p_passed'), '/', rw.get('p2p_total'))
        print(f'tests not passed ({len(failed)}):'); [print('  ' + x) for x in failed[:80]]
        out = open(tr + 'verifier/test-stdout.txt', errors='replace').read().split('\n')
        rx = re.compile(a[3]) if len(a) > 3 else re.compile(r'(?i)\b(fail(ed|ure)?|error|assert\w*|panic|expected|mismatch|traceback)\b')
        keep = set()
        for i, l in enumerate(out):
            if rx.search(l):
                keep.update(range(max(0, i - 3), min(len(out), i + 9)))
        text, last = [], -2
        for i in sorted(keep):
            if i != last + 1:
                text.append('  ...')
            text.append(out[i][:600]); last = i
        _show('\n'.join(text), 16000)
    elif cmd == 'kb':
        rx = re.compile(a[2], re.I)
        sub = a[a.index('--path') + 1] if '--path' in a else ''
        n = 0
        for p, facts in sorted(hn.load(t).items()):
            if sub and sub not in p:
                continue
            for f in facts:
                txt = str(f.get('fact') or '')
                if rx.search(txt) or rx.search(p) or rx.search(str(f.get('file') or '')):
                    n += 1
                    if n <= 60:
                        print(f'[{fn.ref_of(p, f)}] ({f.get("kind")}) about {p}; cites {f.get("file")}:{f.get("line")}: {td.clean(txt)[:400]}')
        print(f'{n} facts match' + (' (first 60 shown)' if n > 60 else ''))
    elif cmd == 'src':
        ls = pins._show(t, a[2]).split('\n')
        lo, hi = (int(x) for x in a[3].split('-')) if len(a) > 3 else (1, min(len(ls), 200))
        _show('\n'.join(f'{i:5d}  {l}' for i, l in enumerate(ls[lo - 1:hi], lo)), 30000)
        print(f'({len(ls)} lines in the file)')
    elif cmd == 'grep':
        rows = pins._grep(t, a[2], a[3:] or ['.'])
        _show('\n'.join(f'{p}:{n}: {x[:300]}' for p, n, x in rows[:120]), 30000)
        print(f'{len(rows)} lines match' + (' (first 120 shown)' if len(rows) > 120 else ''))
    elif cmd == 'shown':
        # shown TASK SEED STEP REGEX [--cmd]: lines the agent had on screen before STEP (outputs; with --cmd also its commands)
        tr, fu, V = view(t, int(a[2]))
        upto, rx, n = int(a[3]), re.compile(a[4]), 0
        if rx.search(fn.page_of(fu) or ''):
            print('step-1 page: matches (see the task file)')
        for i, s in enumerate(V[:upto - 1], 1):
            for c in s['calls']:
                texts = [('out', hn.plain(c.get('out') or ''))] + ([('cmd', c['cmd'])] if '--cmd' in a else [])
                for src, text in texts:
                    for l in td.clean(text).split('\n'):
                        if rx.search(l):
                            n += 1
                            if n <= 60:
                                print(f'step {i} {src}: {l.strip()[:300]}')
        print(f'{n} lines match before step {upto}' + (' (first 60 shown)' if n > 60 else ''))
    elif cmd == 'why':
        # why TASK SEED REF: what happened to one store fact at every decision point of the run
        tr, fu, V = view(t, int(a[2]))
        ref, home = a[3], None
        for p, facts in hn.load(t).items():
            for f in facts:
                if fn.ref_of(p, f) == ref:
                    home = (p, f)
        if not home:
            print('no fact with this ref in the store'); return
        print(f'[{ref}] ({home[1].get("kind")}) about {home[0]}; cites {home[1].get("file")}:{home[1].get("line")}: {td.clean(str(home[1].get("fact") or ""))[:400]}')
        P = {}
        if os.path.exists(OUT + '/points.jsonl'):
            for l in open(OUT + '/points.jsonl'):
                r = json.loads(l)
                if r['task'] == t and r['seed'] == int(a[2]):
                    P = {p['step']: p for p in r['points']}
        for i, s in enumerate(V):
            r = trace(t, fu, '\n'.join(c['cmd'] for c in s['calls']), V[:i])
            if r is None:
                continue
            new, status = r
            if ref in status:
                extra = ''
                for c in (P.get(i + 1) or {}).get('cands', []):
                    if c['ref'] == ref:
                        extra = f'; P(Needed)={c["needed"]}' + ('; DELIVERED' if ref in P[i + 1]['delivered'] else '; not delivered')
                print(f'decision point step {i + 1} (first edit of {new}): linked as [{status[ref][0]}]; {status[ref][1]}{extra}')
            else:
                print(f'decision point step {i + 1} (first edit of {new}): not linked to this command (the fact is about {home[0]})')
    elif cmd in ('hidden', 'solution'):
        s = open(f'{TASKS_ROOT}/{t}/' + ('tests/test.patch' if cmd == 'hidden' else 'solution/solution.patch'), errors='replace').read()
        if len(a) > 2 and cmd == 'hidden':
            rx = re.compile(a[2]); ls = s.split('\n'); keep = set()
            for i, l in enumerate(ls):
                if rx.search(l):
                    keep.update(range(max(0, i - 12), min(len(ls), i + 30)))
            s = '\n'.join(ls[i] for i in sorted(keep))
        elif len(a) > 2:
            s = ''.join(p for p in re.split(r'(?m)^(?=diff --git )', s) if a[2] in p.split('\n', 1)[0])
        _show(s, 40000)
    else:
        print(__doc__)


if __name__ == '__main__':
    main()
