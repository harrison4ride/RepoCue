#!/usr/bin/env python3
"""kb2_ondemand.py -- the script store as an index, a strong model reads on demand (2026-11-25, docs 8.38).

The offline check of the script store (docs 8.37) found that it points at the right place for 53 of 55 lacking facts but
states only 9. Here the store is used for what it does: at a decision point (hold_notes2 rules) its records linked to
the command are given to Opus 5.5 as an index of places; Opus reads a few of them at the base commit (kb2_view.py, two
read-only views) and writes at most three notes, each a fact about existing code or tests that the command goes against.

OFFLINE TEST, rules written before the first call.
  sample    the 9 decisive lacking facts of the half task set (docs 8.31), plus 6 non-decisive ones drawn with
            random.Random(1125) from the behaviour, pin, layout and convention classes (2, 2, 1, 1), plus 4 control runs
            drawn with the same generator from passed runs of the half set for which the readers listed no lacking fact.
  points    for a lacking fact: the first decision point of its run and the last decision point at or before the step by
            which it was needed (one point when they coincide). For a control run: its first decision point.
  AMENDED on 11-25 after two trial calls (textual-richlog run 2, steps 11 and 8) and before the batch, for two faults of
            the set-up that the trials showed and that do not depend on any verdict: (a) for a decisive fact every decision
            point up to the step it was needed is called, as the gateway would do in a run (the first-and-last rule skipped
            the step where the code in question was written); (b) the index also lists where the existing functions and
            classes named in the command are defined. The trial calls are not counted.
  judge     an Opus 5.5 sub-agent that sees only the lacking fact and the notes written at its points: stated / near / absent.
  CONTINUE LINE  the notes state at least 4 of the 9 decisive facts and at least 7 of the 15 sampled facts, and the reader
            writes at most 1.5 notes per call on average. Below the line: stop and report. Above it: report, and the run
            with an agent is a separate decision.
Usage: python3 reb_obtain/kb2_ondemand.py sample | run | judge-input | score
"""
import os, re, sys, json, time, glob, random, subprocess, collections
import rc_paths
ARGV = sys.argv[1:]; sys.argv = [sys.argv[0]]
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import file_notes as fn
import traj_dump as td
import hold_notes as hn
import hold_notes2 as h2
import opus_judge as oj
from common import ROOT

KB = f'{ROOT}/out/reb_kb2'
OUT = f'{ROOT}/out/hold_judge/ondemand'
VIEW = rc_paths.CODE + '/reb_obtain/kb2_view.py'
MAX_INDEX, MAX_NOTES, TIMEOUT = 40, 3, 420
_KB = {}
SYSTEM = f'''You help a coding agent at the moment it makes a change in a real repository. The packet you receive holds the task statement, the start page the agent was given, what the agent did so far (commands and cut outputs), the command it is about to run, and an INDEX.

The index was built by scripts before the task. Each line points at a place in the repository that is related to the command: a test that names a symbol the command touches, the members a class defines, a block of lines that occurs twice in a file, a family of sibling classes, a registry of names, a measured command. The index tells you where to look. It does not tell you what matters.

Your job:
1. Read the command closely. Decide which existing code it calls, extends, copies or sits beside, and which index lines could bear on it.
2. Read those places at the base commit with the two views below. At most 8 calls. Read the code the command relies on, not the whole file.
3. Write at most {MAX_NOTES} notes. A note states a fact about existing code, an existing test, or how checks run here, that the command as written goes against or leaves out. Write what the code does or what the test requires, with file and line, in one or two sentences. Then say in one sentence what in the command it conflicts with.

Write no note for something the command already handles, for something the agent has evidently seen and followed, or for a general remark about the area. A note costs the agent a step. If nothing in what you read conflicts with the command, write no note. That is the usual outcome.

Views (the only commands you may run; TASK is given in the packet):
  python3 {VIEW} src TASK PATH A-B          lines A to B of a file at the base commit (at most 120 lines per call)
  python3 {VIEW} grep TASK REGEX [PATH ...]  git grep at the base commit (at most 40 lines)
The views show the repository before the agent's edits; the agent's own changes are only in the packet.

When you are done, reply with one JSON object and nothing else:
{{"notes": [{{"fact": "<what existing code or test does or requires>", "where": "<path:line>", "conflict": "<what in the command goes against it or leaves it out>"}}]}}
For no note reply {{"notes": []}}.'''


def kb(task):
    if task not in _KB:
        p = f'{KB}/{task}.json'
        _KB[task] = json.load(open(p))['records'] if os.path.exists(p) else []
    return _KB[task]


def index(task, first_user, V, i):
    """the store records linked to the command of step i, as pointers, best first"""
    s = h2.state(task, V, i)
    text, edited = s['text'], set(s['old'])
    words = set(re.findall(r'[A-Za-z_][\w]{3,}', text))
    scored = []
    for k, r in enumerate(kb(task)):
        sc = 0
        if r['type'] == 'run':
            sc = 2
        else:
            infile = r['file'] in edited
            sym = bool(r['symbol']) and r['symbol'] in words
            sc = 4 * (infile and sym) + 2 * sym + 1 * infile
            if r['type'] == 'layout' and infile and not r['symbol']:
                sc += 3                                   # repeated blocks and near copies of an edited file
            if r['type'] == 'convention' and (sym or infile):
                sc += 1
        if sc >= 2:
            scored.append((-sc, {'run': 3, 'layout': 0, 'convention': 1, 'pin': 2}[r['type']], k, r))
    out, per = [], collections.Counter()
    for r in defined(task, text, s):
        out.append(r)
    for _, _, _, r in sorted(scored, key=lambda x: x[:3]):
        cap = {'run': 6, 'pin': 12, 'layout': 10, 'convention': 8}[r['type']]
        if per[r['type']] < cap and len(out) < MAX_INDEX + 14:
            per[r['type']] += 1; out.append(r)
    return out, s


DEF_RX = r'(?:def|func|function|fn|class|interface|type|const|let|var)\s+(?:\([^)]*\)\s*)?%s\b|^\s*(?:public|private|protected|static|async|export|readonly|\s)*%s\s*(?:<[^>]*>)?\s*[(:=]'


def defined(task, text, s):
    """where the existing functions and classes that the command's text names are defined (at most 14, called names first)"""
    import pins
    idx = hn.sym_index(task)
    mine = s['edits'] | s['handled']
    rows = []
    for w in set(re.findall(r'[A-Za-z_][\w]{4,}', text)):
        fs = [f for f in (idx.get(w) or []) if not pins.is_test(f) and f not in s['created']]
        if not fs or len(idx.get(w) or []) > hn.MAX_DEF:
            continue
        called = bool(re.search(r'[.\s(]' + re.escape(w) + r'\s*\(', text))
        rows.append((not called, -text.count(w), w, fs[0]))
    out = []
    for _, _, w, f in sorted(rows)[:14]:
        ls = pins._show(task, f).split('\n')
        rx = re.compile(DEF_RX % (re.escape(w), re.escape(w)))
        ln = next((i for i, l in enumerate(ls, 1) if rx.search(l)), None)
        if ln:
            out.append(dict(type='defined', file=f, line=ln, symbol=w, text=f'{w} is defined here: `{ls[ln - 1].strip()[:160]}`' + (' (a file this command edits)' if f in mine else '')))
    return out


def packet(task, first_user, V, i, pid=''):
    recs, s = index(task, first_user, V, i)
    page = td.clean(fn.page_of(first_user))
    L = [f'# Packet {pid}', f'TASK id for the views: {task}', '', '## Task statement', h2.task_text(first_user), '',
         '## Start page (the agent has it)', page[:3500] + (' ...[cut]' if len(page) > 3500 else ''), '', '## What the agent did before this step']
    for j, st in enumerate(V[:i], 1):
        if st.get('says'):
            L.append(f'[step {j}] agent: ' + td.clean(st['says'])[:260].replace('\n', ' '))
        for c in st['calls']:
            L.append(f'[step {j}] $ ' + h2._trim(td.clean(td.short_cmd(c['cmd'], False)), 380, 100).replace('\n', '\n    '))
            L.append(f'    -> rc={c.get("rc")}' + (' TIMED OUT' if c.get('to') else '') + '\n    ' + h2._trim(td.clean(hn.plain(c.get('out') or '')), 340, 200).replace('\n', '\n    '))
    st = V[i]
    L += ['', f'## Current step {i + 1} (not executed yet)']
    if st.get('thinks'):
        L.append('reasoning summary: ' + td.clean(st['thinks'])[:1200])
    if st.get('says'):
        L.append('agent: ' + td.clean(st['says'])[:800])
    L += ['command:', '```', td.clean('\n'.join(c['cmd'] for c in st['calls']))[:40000], '```', '',
          f'Existing files this command changes for the first time: {s["old"] or "none"}. New files it creates: {s["created"] or "none"}.', '',
          f'## INDEX: places related to this command ({len(recs)})']
    L += [f'- ({r["type"]}; {r["file"] or "repository"}{":" + str(r["line"]) if r["line"] else ""}{"; " + r["symbol"] if r["symbol"] else ""}) {r["text"][:300]}' for r in recs] or ['- (nothing linked)']
    return '\n'.join(L), len(recs)


def read_and_write(pkt):
    """one Opus 5.5 call with the two views -> (notes, meta)"""
    os.makedirs(oj.CWD, exist_ok=True)
    mcp = oj.CWD + '/empty_mcp.json'
    if not os.path.exists(mcp):
        open(mcp, 'w').write('{"mcpServers":{}}')
    t0 = time.time(); meta = dict(secs=0.0, tokens=0, out_tokens=0, cost=0.0, turns=0, error=None)
    try:
        r = subprocess.run([oj._bin(), '-p', '--model', oj.MODEL, '--tools', 'Bash', '--allowedTools', f'Bash(python3 {VIEW}:*)',
                            '--strict-mcp-config', '--mcp-config', mcp, '--disable-slash-commands', '--exclude-dynamic-system-prompt-sections',
                            '--setting-sources', 'local', '--no-chrome', '--no-session-persistence', '--max-budget-usd', '1.2',
                            '--output-format', 'json', '--system-prompt', SYSTEM],
                           input=pkt, capture_output=True, text=True, timeout=TIMEOUT, cwd=oj.CWD)
        d = json.loads(r.stdout)
        u = d.get('usage') or {}
        meta.update(tokens=(u.get('input_tokens') or 0) + (u.get('cache_creation_input_tokens') or 0) + (u.get('cache_read_input_tokens') or 0),
                    out_tokens=u.get('output_tokens') or 0, cost=d.get('total_cost_usd') or 0.0, turns=d.get('num_turns') or 0)
        if d.get('is_error'):
            meta['error'] = 'cli_error:' + str(d.get('subtype') or '')[:40]
        m = re.search(r'\{.*\}', d.get('result') or '', re.S)
        out = (json.loads(m.group(0)).get('notes') or []) if m else []
        notes = [dict(fact=str(x.get('fact') or '')[:600], where=str(x.get('where') or '')[:160], conflict=str(x.get('conflict') or '')[:400])
                 for x in out if isinstance(x, dict) and x.get('fact')][:MAX_NOTES]
        return notes, meta
    except subprocess.TimeoutExpired:
        meta['error'] = 'timeout'
    except Exception as e:
        meta['error'] = meta['error'] or type(e).__name__
    finally:
        meta['secs'] = round(time.time() - t0, 1)
    return [], meta


def render(notes):
    """the text an agent would be shown"""
    return '\n'.join(f'- {n["fact"]} ({n["where"]}) In your command: {n["conflict"]}' for n in notes)


# ------------------------------------------------------------------------------------------------ offline test
def sample():
    import hold_judge as hj
    R = hj.R
    os.makedirs(OUT, exist_ok=True)
    half = json.load(open(R + '/half_heldout10_tasks.json')) + json.load(open(R + '/half_dev13_tasks.json'))
    pairs = json.load(open(f'{ROOT}/out/hold_judge/ondemand_pairs.json'))
    rng = random.Random(1125)
    dec = [p for p in pairs if p['decisive'] and p['dp']]
    rest = [p for p in pairs if not p['decisive'] and p['dp']]
    extra = []
    for typ, n in (('B', 2), ('T', 2), ('S', 1), ('C', 1)):
        pool = sorted((p for p in rest if p['type'] == typ), key=lambda p: (p['task'], p['seed'], p['what']))
        extra += rng.sample(pool, n)
    V = {}
    for f in glob.glob(f'{ROOT}/out/hold_judge/verdicts/*.json'):
        d = json.load(open(f))
        for r in d['runs']:
            V[(d['task'], r['seed'])] = r
    P = {}
    for l in open(f'{ROOT}/out/hold_judge/points.jsonl'):
        r = json.loads(l); P[(r['task'], r['seed'])] = r['reward']
    clean = sorted(k for k in V if k[0] in half and P[k] == 1 and not (V[k].get('needs') or []))
    ctrl = rng.sample(clean, 4)
    items = []
    allp = {}
    for k, p in enumerate(dec + extra, 1):
        key = (p['task'], p['seed'])
        if p['decisive'] and key not in allp:
            tr, fu, VV = hj.view(*key)
            allp[key] = [i + 1 for i in range(len(VV)) if (lambda st: st['old'] or st['created'])(h2.state(p['task'], VV, i))]
        pts = sorted({x for x in allp[key] if x <= p['by']}) if p['decisive'] else sorted({p['first_dp'], p['dp']})
        items.append(dict(id=f'N{k:02d}', kind='need', decisive=p['decisive'], type=p['type'], task=p['task'], seed=p['seed'], what=p['what'], where=p['where'], by=p['by'], points=pts))
    for k, (t, s) in enumerate(ctrl, 1):
        tr, fu, VV = hj.view(t, s)
        first = next(i + 1 for i in range(len(VV)) if (lambda st: st['old'] or st['created'])(h2.state(t, VV, i)))
        items.append(dict(id=f'C{k:02d}', kind='control', decisive=False, type='-', task=t, seed=s, what='', where='', by=None, points=[first]))
    json.dump(items, open(OUT + '/sample.json', 'w'), indent=0)
    calls = {(i['task'], i['seed'], p) for i in items for p in i['points']}
    print('items', len(items), '| decisive', sum(i['decisive'] for i in items), '| controls', sum(i['kind'] == 'control' for i in items), '| distinct calls', len(calls))
    for i in items:
        print(f'  {i["id"]} {i["kind"]:7s} {"D" if i["decisive"] else "-"} {i["type"]} {i["task"][:34]:34s} s{i["seed"]} points {i["points"]} | {i["what"][:80]}')


def run():
    import hold_judge as hj
    from concurrent.futures import ThreadPoolExecutor
    items = json.load(open(OUT + '/sample.json'))
    calls = sorted({(i['task'], i['seed'], p) for i in items for p in i['points']})
    path = OUT + '/calls.jsonl'
    done = set()
    if os.path.exists(path):
        for l in open(path):
            d = json.loads(l); done.add((d['task'], d['seed'], d['step']))

    def one(c):
        t, s, p = c
        tr, fu, V = hj.view(t, s)
        pkt, n = packet(t, fu, V, p - 1, f'{t}__s{s}__step{p}')
        open(f'{OUT}/pkt_{t}__s{s}__step{p}.md', 'w').write(pkt)
        notes, meta = read_and_write(pkt)
        return dict(task=t, seed=s, step=p, n_index=n, pkt_chars=len(pkt), notes=notes, meta=meta)
    todo = [c for c in calls if c not in done]
    print('calls', len(calls), 'to do', len(todo), flush=True)
    with ThreadPoolExecutor(4) as ex, open(path, 'a') as fh:
        for d in ex.map(one, todo):
            fh.write(json.dumps(d) + '\n'); fh.flush()
            print(f'  {d["task"][:30]:30s} s{d["seed"]} step {d["step"]:2d} index {d["n_index"]:2d} notes {len(d["notes"])} turns {d["meta"]["turns"]} {d["meta"]["secs"]}s tokens {d["meta"]["tokens"]} err {d["meta"]["error"]}', flush=True)
    D = [json.loads(l) for l in open(path)]
    print('calls', len(D), '| notes', sum(len(d['notes']) for d in D), '| notes per call', round(sum(len(d['notes']) for d in D) / max(len(D), 1), 2),
          '| tokens', sum(d['meta']['tokens'] for d in D), '| cost $%.2f' % sum(d['meta']['cost'] for d in D), '| errors', sum(1 for d in D if d['meta']['error']))


def judge_input():
    items = json.load(open(OUT + '/sample.json'))
    D = {(d['task'], d['seed'], d['step']): d for d in map(json.loads, open(OUT + '/calls.jsonl'))}
    L = []
    for i in items:
        if i['kind'] != 'need':
            continue
        L += [f'## {i["id"]}  task {i["task"]}', f'LACKING FACT: {i["what"]}', f'WHERE: {i["where"]}', 'NOTES WRITTEN FOR THE AGENT:']
        n = 0
        for p in i['points']:
            for x in (D.get((i['task'], i['seed'], p)) or {}).get('notes', []):
                n += 1; L.append(f'- (step {p}) {x["fact"]} ({x["where"]}) In your command: {x["conflict"]}')
        if not n:
            L.append('- (no note was written)')
        L.append('')
    open(OUT + '/judge_input.md', 'w').write('\n'.join(L))
    print('written', OUT + '/judge_input.md', len('\n'.join(L)), 'chars')


def score():
    items = json.load(open(OUT + '/sample.json'))
    D = [json.loads(l) for l in open(OUT + '/calls.jsonl')]
    V = {v['id']: v for v in json.load(open(OUT + '/judge_verdict.json'))}
    need = [i for i in items if i['kind'] == 'need']
    st = lambda S: collections.Counter(str((V.get(i['id']) or {}).get('verdict', 'missing')).lower() for i in S)
    a, d = st(need), st([i for i in need if i['decisive']])
    per = sum(len(x['notes']) for x in D) / max(len(D), 1)
    by = {(x['task'], x['seed'], x['step']): x for x in D}
    ctrl = [len(by[(i['task'], i['seed'], i['points'][0])]['notes']) for i in items if i['kind'] == 'control']
    print(f'sampled facts {len(need)}: {dict(a)} | decisive {sum(i["decisive"] for i in need)}: {dict(d)}')
    print(f'calls {len(D)}, notes {sum(len(x["notes"]) for x in D)}, notes per call {per:.2f}; notes at the {len(ctrl)} control points: {ctrl}')
    ok = d['stated'] >= 4 and a['stated'] >= 7 and per <= 1.5
    print(f'continue line (at least 4 of 9 decisive, at least 7 of 15, at most 1.5 notes per call): {"MET" if ok else "NOT MET"}')
    for i in need:
        v = V.get(i['id']) or {}
        print(f'  {i["id"]} {"D" if i["decisive"] else "-"} {i["type"]} {i["task"][:28]:28s} {str(v.get("verdict")):7s} {i["what"][:90]} || {str(v.get("why"))[:150]}')


if __name__ == '__main__':
    {'sample': sample, 'run': run, 'judge-input': judge_input, 'score': score}.get(ARGV[0] if ARGV else '', lambda: print(__doc__))()
