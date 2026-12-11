#!/usr/bin/env python3
"""kb2_ondemand_terra.py -- the on-demand notes written by the agent's own backbone, Opus 5.5 only classifies (2026-11-25, docs 8.39).

Design decision (11-25): Opus should only make the decision (a classifier); the content should be written by the same LLM backbone
as the agent. Same offline test as kb2_ondemand.py (docs 8.38), with two changes and nothing else:
  writer      gpt-5.6-terra through the Responses API with the agent's settings (reasoning effort high, summary auto, store
              false, encrypted reasoning passed back), the same instructions, the same packets (the saved pkt_*.md files),
              the same two read-only views (as function tools), at most 8 view calls, at most 3 notes.
  classifier  Opus 5.5 without tools sees the packet and terra's notes and returns the notes to deliver (possibly none).
Judging: one blinded Opus 5.5 sub-agent sees, per lacking fact, the notes of both writers shuffled under anonymous ids,
and labels each note for that fact (stated / near / no) and by kind (repo fact / defect in the command / other). A
section counts as stated for a writer when one of its notes is labelled stated.
CONTINUE LINE (the same as docs 8.38, written before the first call): on the notes delivered after classification, at
least 4 of the 9 decisive facts and at least 7 of the 15 sampled facts stated, and at most 1.5 delivered notes per call.
THREE SAMPLES (11-25, docs 8.40). Written before the extra passes: terra writes three times at every
point, independently (pass 1 is calls_terra.jsonl, passes 2 and 3 are calls_terra_s2/s3.jsonl); Opus 5.5 sees the notes
of all three, may deliver at most 3, and one of any notes that say the same thing. One blinded judge labels the notes of
Opus (docs 8.38) and of all three terra passes together. CONTINUE LINE on the notes delivered after classification of the
union: at least 4 of the 9 decisive facts and at least 7 of the 15 stated, at most 1.5 delivered notes per call. The run
with an agent is a separate decision.
Usage: python3 reb_obtain/kb2_ondemand_terra.py run | judge-input | score | pass N | union | judge3-input | score3
"""
import os, re, sys, json, time, random, subprocess, urllib.request, collections
import rc_paths
from concurrent.futures import ThreadPoolExecutor
ARGV = sys.argv[1:]; sys.argv = [sys.argv[0]]
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import kb2_ondemand as ko
import opus_judge as oj

P = rc_paths.HOME
OUT = ko.OUT
URL = rc_paths.AZURE_BASE + '/responses'
_m = re.search(r'api_key:\s*(\S+)', open(rc_paths.CONFIGS + '/luna.yaml').read())
KEY = _m.group(1) if _m else ''
PRICE = dict(inp=2.00, cached=0.20, out=12.00)              # $ per million tokens, terra
MAX_VIEWS = 8
SYSTEM_W = ko.SYSTEM.split('Views (the only commands')[0] + '''Views: two functions, `src` (lines A to B of a file at the base commit, at most 120 lines per call) and `grep` (git grep at the base commit, at most 40 lines). TASK is given in the packet; you do not pass it. The views show the repository before the agent's edits; the agent's own changes are only in the packet.

When you are done, reply with one JSON object and nothing else:
{"notes": [{"fact": "<what existing code or test does or requires>", "where": "<path:line>", "conflict": "<what in the command goes against it or leaves it out>"}]}
For no note reply {"notes": []}.'''
TOOLS = [dict(type='function', name='src', description='Lines A to B of a repository file at the base commit (at most 120 lines).',
              parameters=dict(type='object', properties=dict(path=dict(type='string'), lines=dict(type='string', description='A-B, for example 120-180')),
                              required=['path', 'lines'], additionalProperties=False)),
         dict(type='function', name='grep', description='git grep -n -E at the base commit; optional paths limit the search (at most 40 lines).',
              parameters=dict(type='object', properties=dict(regex=dict(type='string'), paths=dict(type='array', items=dict(type='string'))),
                              required=['regex'], additionalProperties=False))]
SYSTEM_C = '''You decide which notes a coding agent is shown. A coding agent works on a task in a real repository and is about to run the command in the packet. A note writer read the repository code around that command and wrote the notes listed at the end. You see the packet (task statement, start page, what the agent did so far, the command, an index of related places) and the notes.

Deliver a note only when all three hold:
1. The note states how existing code, an existing test, a registry, a convention, or the way checks run here behaves.
2. The command as written goes against it or leaves out something it shows is required.
3. Nothing in the packet shows the agent already knows it.
Do not deliver a note that only confirms what the command already does, a note that is about the same area without a conflict, or a note you cannot check against the command. A delivered note costs the agent a step. Zero is a normal answer.

Reply with one JSON object and nothing else: {"deliver": ["T1", ...]} using the note ids. For no delivery reply {"deliver": []}.'''


def post(body, timeout=600, tries=10):
    req = urllib.request.Request(URL, data=json.dumps(body).encode(), headers={'Content-Type': 'application/json', 'Authorization': 'Bearer ' + KEY})
    for k in range(tries):                                # 11-25: about 2 in 5 TLS handshakes to Azure failed at once; retry briefly
        try:
            return json.load(urllib.request.urlopen(req, timeout=timeout))
        except Exception as e:
            if k == tries - 1:
                raise RuntimeError(f'terra call failed: {type(e).__name__} {getattr(e, "code", "")}') from None
            time.sleep(min(3 * (k + 1), 15))


def view(task, name, args):
    if name == 'src':
        cmd = ['python3', ko.VIEW, 'src', task, str(args.get('path') or ''), str(args.get('lines') or '1-120')]
    else:
        cmd = ['python3', ko.VIEW, 'grep', task, str(args.get('regex') or '')] + [str(x) for x in (args.get('paths') or [])]
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=120).stdout[-12000:] or '(no output)'
    except Exception as e:
        return f'view failed: {type(e).__name__}'


def write(task, pkt, system=None, budget_s=None):
    """terra reads and writes -> (notes, meta). system: other instructions (docs 8.42, one question per writer);
    budget_s: after this many seconds no further view is offered (the gateway cannot let an agent wait without bound)."""
    t0 = time.time(); meta = dict(secs=0.0, inp=0, cached=0, out=0, cost=0.0, views=0, turns=0, error=None, viewed=[])
    items = [dict(role='user', content=pkt)]
    try:
        for turn in range(MAX_VIEWS + 2):
            last = meta['views'] >= MAX_VIEWS or bool(budget_s and time.time() - t0 > budget_s)
            if last:
                items.append(dict(role='user', content='No more views are available. Reply with the JSON object now.'))
            if budget_s and time.time() - t0 > budget_s + 150:
                raise RuntimeError('deadline')
            r = post(dict(model='gpt-5.6-terra', instructions=system or SYSTEM_W, input=items, tools=TOOLS, tool_choice='none' if last else 'auto',
                          reasoning=dict(effort='high', summary='auto'), store=False, include=['reasoning.encrypted_content']), *((180, 4) if budget_s else ()))
            u = r.get('usage') or {}
            c = (u.get('input_tokens_details') or {}).get('cached_tokens') or 0
            meta['inp'] += (u.get('input_tokens') or 0) - c; meta['cached'] += c; meta['out'] += u.get('output_tokens') or 0; meta['turns'] += 1
            out = r.get('output') or []
            calls = [o for o in out if o.get('type') == 'function_call']
            items += out
            if not calls:
                text = '\n'.join(x.get('text', '') for o in out if o.get('type') == 'message' for x in (o.get('content') or []) if isinstance(x, dict))
                m = re.search(r'\{.*\}', text, re.S)
                got = (json.loads(m.group(0)).get('notes') or []) if m else []
                notes = [dict(fact=str(x.get('fact') or '')[:600], where=str(x.get('where') or '')[:160], conflict=str(x.get('conflict') or '')[:400])
                         for x in got if isinstance(x, dict) and x.get('fact')][:ko.MAX_NOTES]
                return notes, meta
            for c_ in calls:
                meta['views'] += 1
                try:
                    a = json.loads(c_.get('arguments') or '{}')
                except Exception:
                    a = {}
                meta['viewed'].append((str(c_.get('name')) + ' ' + ' '.join(str(v) for v in a.values()))[:160])
                items.append(dict(type='function_call_output', call_id=c_['call_id'],
                                  output=view(task, c_.get('name'), a) if meta['views'] <= MAX_VIEWS else 'No more views are available.'))
        meta['error'] = 'no final answer'
    except Exception as e:
        meta['error'] = str(e)[:120]
    finally:
        meta['secs'] = round(time.time() - t0, 1)
        meta['cost'] = round((meta['inp'] * PRICE['inp'] + meta['cached'] * PRICE['cached'] + meta['out'] * PRICE['out']) / 1e6, 4)
    return [], meta


def classify(pkt, notes):
    """Opus 5.5 without tools -> (ids to deliver, meta)"""
    if not notes:
        return [], dict(secs=0.0, tokens=0, cost=0.0, error=None)
    body = pkt + '\n\n## Notes written for this step\n' + '\n'.join(f'[T{k}] {n["fact"]} ({n["where"]}) In the command: {n["conflict"]}' for k, n in enumerate(notes, 1))
    mcp = oj.CWD + '/empty_mcp.json'
    t0 = time.time(); meta = dict(secs=0.0, tokens=0, cost=0.0, error=None)
    try:
        r = subprocess.run([oj._bin(), '-p', '--model', oj.MODEL, '--tools', '', '--strict-mcp-config', '--mcp-config', mcp, '--disable-slash-commands',
                            '--exclude-dynamic-system-prompt-sections', '--setting-sources', 'local', '--no-chrome', '--no-session-persistence',
                            '--output-format', 'json', '--system-prompt', SYSTEM_C], input=body, capture_output=True, text=True, timeout=300, cwd=oj.CWD)
        d = json.loads(r.stdout); u = d.get('usage') or {}
        meta.update(tokens=(u.get('input_tokens') or 0) + (u.get('cache_creation_input_tokens') or 0) + (u.get('cache_read_input_tokens') or 0), cost=d.get('total_cost_usd') or 0.0)
        m = re.search(r'\{.*\}', d.get('result') or '', re.S)
        ids = [str(x) for x in ((json.loads(m.group(0)).get('deliver') or []) if m else [])]
        return [int(x[1:]) - 1 for x in ids if re.match(r'^T\d+$', x) and 0 < int(x[1:]) <= len(notes)], meta
    except Exception as e:
        meta['error'] = type(e).__name__
    finally:
        meta['secs'] = round(time.time() - t0, 1)
    return [], meta


def run():
    items = json.load(open(OUT + '/sample.json'))
    calls = sorted({(i['task'], i['seed'], p) for i in items for p in i['points']})
    path = OUT + '/calls_terra.jsonl'
    done = set()
    if os.path.exists(path):
        for l in open(path):
            d = json.loads(l); done.add((d['task'], d['seed'], d['step']))

    def one(c):
        t, s, p = c
        pkt = open(f'{OUT}/pkt_{t}__s{s}__step{p}.md').read()
        notes, wm = write(t, pkt)
        keep, cm = classify(pkt, notes)
        return dict(task=t, seed=s, step=p, notes=notes, delivered=keep, writer=wm, classifier=cm)
    todo = [c for c in calls if c not in done]
    print('calls', len(calls), 'to do', len(todo), flush=True)
    with ThreadPoolExecutor(4) as ex, open(path, 'a') as fh:
        for d in ex.map(one, todo):
            fh.write(json.dumps(d) + '\n'); fh.flush()
            w = d['writer']
            print(f'  {d["task"][:30]:30s} s{d["seed"]} step {d["step"]:2d} notes {len(d["notes"])} delivered {len(d["delivered"])} views {w["views"]} {w["secs"]}s ${w["cost"]} err {w["error"]} {d["classifier"]["error"]}', flush=True)
    D = [json.loads(l) for l in open(path)]
    print('calls', len(D), '| notes written', sum(len(d['notes']) for d in D), '| delivered', sum(len(d['delivered']) for d in D),
          '| terra $%.2f' % sum(d['writer']['cost'] for d in D), '| Opus classifier $%.2f' % sum(d['classifier']['cost'] for d in D),
          '| errors', sum(1 for d in D if d['writer']['error'] or d['classifier']['error']))


def judge_input():
    items = json.load(open(OUT + '/sample.json'))
    A = {(d['task'], d['seed'], d['step']): d for d in map(json.loads, open(OUT + '/calls.jsonl'))}
    B = {(d['task'], d['seed'], d['step']): d for d in map(json.loads, open(OUT + '/calls_terra.jsonl'))}
    rng = random.Random(2511); key = {}; L = []
    for i in items:
        if i['kind'] != 'need':
            continue
        notes = []
        for p in i['points']:
            for k, n in enumerate((A.get((i['task'], i['seed'], p)) or {}).get('notes', [])):
                notes.append(('opus', p, k, n))
            b = B.get((i['task'], i['seed'], p)) or {}
            for k, n in enumerate(b.get('notes', [])):
                notes.append(('terra', p, k, n))
        rng.shuffle(notes)
        L += [f'## {i["id"]}  task {i["task"]}', f'LACKING FACT: {i["what"]}', f'WHERE: {i["where"]}', 'NOTES:']
        for j, (w, p, k, n) in enumerate(notes, 1):
            nid = f'{i["id"]}-X{j}'; key[nid] = dict(writer=w, step=p, k=k)
            L.append(f'- [{nid}] (step {p}) {n["fact"]} ({n["where"]}) In the command: {n["conflict"]}')
        if not notes:
            L.append('- (no note was written)')
        L.append('')
    open(OUT + '/judge2_input.md', 'w').write('\n'.join(L))
    json.dump(key, open(OUT + '/judge2_key.json', 'w'))
    print('written', OUT + '/judge2_input.md', len('\n'.join(L)), 'chars,', len(key), 'notes')


def score():
    items = [i for i in json.load(open(OUT + '/sample.json')) if i['kind'] == 'need']
    key = json.load(open(OUT + '/judge2_key.json'))
    V = {v['id']: v for v in json.load(open(OUT + '/judge2_verdict.json'))}
    A = [json.loads(l) for l in open(OUT + '/calls.jsonl')]
    B = [json.loads(l) for l in open(OUT + '/calls_terra.jsonl')]
    Bd = {(d['task'], d['seed'], d['step']): d for d in B}
    rank = {'stated': 2, 'near': 1, 'no': 0}
    rows = collections.defaultdict(dict)
    kinds = collections.defaultdict(collections.Counter)
    for nid, k in key.items():
        sec = nid.split('-')[0]; v = V.get(nid) or {}
        lab = str(v.get('verdict', 'no')).lower(); kind = str(v.get('kind', 'other')).lower()
        it = next(i for i in items if i['id'] == sec)
        writers = [k['writer']]
        if k['writer'] == 'terra' and k['k'] in (Bd.get((it['task'], it['seed'], k['step'])) or {}).get('delivered', []):
            writers.append('terra delivered')
        for w in writers:
            rows[w][sec] = max(rows[w].get(sec, 0), rank.get(lab, 0))
            kinds[w][kind] += 1
    name = {2: 'stated', 1: 'near', 0: 'absent'}
    for w in ('opus', 'terra', 'terra delivered'):
        allc = collections.Counter(name[rows[w].get(i['id'], 0)] for i in items)
        dec = collections.Counter(name[rows[w].get(i['id'], 0)] for i in items if i['decisive'])
        print(f'{w:16s} all 15: {dict(allc)} | decisive 9: {dict(dec)} | note kinds (per section mention): {dict(kinds[w])}')
    n_del = sum(len(d['delivered']) for d in B)
    print(f'notes per call: opus {sum(len(d["notes"]) for d in A) / len(A):.2f}; terra written {sum(len(d["notes"]) for d in B) / len(B):.2f}; terra delivered {n_del / len(B):.2f}')
    ctrl = [i for i in json.load(open(OUT + '/sample.json')) if i['kind'] == 'control']
    print('control points, delivered notes (terra):', [len((Bd.get((i['task'], i['seed'], i['points'][0])) or {}).get('delivered', [])) for i in ctrl])
    dd = collections.Counter(name[rows['terra delivered'].get(i['id'], 0)] for i in items if i['decisive'])
    aa = collections.Counter(name[rows['terra delivered'].get(i['id'], 0)] for i in items)
    ok = dd['stated'] >= 4 and aa['stated'] >= 7 and n_del / len(B) <= 1.5
    print('continue line on terra delivered:', 'MET' if ok else 'NOT MET')
    for i in items:
        print(f'  {i["id"]} {"D" if i["decisive"] else "-"} {i["task"][:28]:28s} opus {name[rows["opus"].get(i["id"], 0)]:7s} terra {name[rows["terra"].get(i["id"], 0)]:7s} delivered {name[rows["terra delivered"].get(i["id"], 0)]:7s} | {i["what"][:80]}')


SYSTEM_U = SYSTEM_C.replace('A note writer read', 'Three note writers independently read').replace(
    'Reply with one JSON object', 'Several notes may say the same thing; deliver at most one of them. Deliver at most 3 notes.\n\nReply with one JSON object')


def run_pass(n):
    items = json.load(open(OUT + '/sample.json'))
    calls = sorted({(i['task'], i['seed'], p) for i in items for p in i['points']})
    path = f'{OUT}/calls_terra_s{n}.jsonl'
    done = set()
    if os.path.exists(path):
        for l in open(path):
            d = json.loads(l)
            if not d['writer']['error']:
                done.add((d['task'], d['seed'], d['step']))

    def one(c):
        t, s_, p = c
        notes, wm = write(t, open(f'{OUT}/pkt_{t}__s{s_}__step{p}.md').read())
        return dict(task=t, seed=s_, step=p, notes=notes, writer=wm)
    todo = [c for c in calls if c not in done]
    print(f'pass {n}: calls {len(calls)}, to do {len(todo)}', flush=True)
    with ThreadPoolExecutor(4) as ex, open(path, 'a') as fh:
        for d in ex.map(one, todo):
            fh.write(json.dumps(d) + '\n'); fh.flush()
            print(f'  pass {n} {d["task"][:30]:30s} s{d["seed"]} step {d["step"]:2d} notes {len(d["notes"])} views {d["writer"]["views"]} {d["writer"]["secs"]}s err {d["writer"]["error"]}', flush=True)


def passes():
    """{(task, seed, step): [notes of pass 1, pass 2, pass 3]} (the last error-free row of each pass)"""
    P = collections.defaultdict(lambda: [[], [], []])
    for k, f in enumerate((OUT + '/calls_terra.jsonl', OUT + '/calls_terra_s2.jsonl', OUT + '/calls_terra_s3.jsonl')):
        for l in open(f):
            d = json.loads(l)
            if not d['writer']['error']:
                P[(d['task'], d['seed'], d['step'])][k] = d['notes']
    return P


def union():
    P = passes()
    path = OUT + '/calls_terra3.jsonl'
    rows = []

    def one(item):
        (t, s_, p), ns = item
        allnotes = [dict(n, sample=k + 1) for k, x in enumerate(ns) for n in x]
        pkt = open(f'{OUT}/pkt_{t}__s{s_}__step{p}.md').read()
        if not allnotes:
            return dict(task=t, seed=s_, step=p, notes=[], delivered=[], classifier=dict(secs=0.0, tokens=0, cost=0.0, error=None))
        body = pkt + '\n\n## Notes written for this step\n' + '\n'.join(f'[T{k}] {n["fact"]} ({n["where"]}) In the command: {n["conflict"]}' for k, n in enumerate(allnotes, 1))
        mcp = oj.CWD + '/empty_mcp.json'; meta = dict(secs=0.0, tokens=0, cost=0.0, error=None); t0 = time.time(); keep = []
        for attempt in range(3):
            try:
                r = subprocess.run([oj._bin(), '-p', '--model', oj.MODEL, '--tools', '', '--strict-mcp-config', '--mcp-config', mcp, '--disable-slash-commands',
                                    '--exclude-dynamic-system-prompt-sections', '--setting-sources', 'local', '--no-chrome', '--no-session-persistence',
                                    '--output-format', 'json', '--system-prompt', SYSTEM_U], input=body, capture_output=True, text=True, timeout=300, cwd=oj.CWD)
                d = json.loads(r.stdout); u = d.get('usage') or {}
                meta.update(tokens=(u.get('input_tokens') or 0) + (u.get('cache_creation_input_tokens') or 0) + (u.get('cache_read_input_tokens') or 0), cost=d.get('total_cost_usd') or 0.0, error=None)
                m = re.search(r'\{.*\}', d.get('result') or '', re.S)
                ids = [str(x) for x in ((json.loads(m.group(0)).get('deliver') or []) if m else [])]
                keep = [int(x[1:]) - 1 for x in ids if re.match(r'^T\d+$', x) and 0 < int(x[1:]) <= len(allnotes)][:3]
                break
            except Exception as e:
                meta['error'] = type(e).__name__
        meta['secs'] = round(time.time() - t0, 1)
        return dict(task=t, seed=s_, step=p, notes=allnotes, delivered=keep, classifier=meta)
    with ThreadPoolExecutor(4) as ex:
        rows = list(ex.map(one, sorted(P.items())))
    with open(path, 'w') as fh:
        for d in rows:
            fh.write(json.dumps(d) + '\n')
    print('points', len(rows), '| notes in the union', sum(len(d['notes']) for d in rows), '| delivered', sum(len(d['delivered']) for d in rows),
          '| Opus $%.2f' % sum(d['classifier']['cost'] for d in rows), '| errors', sum(1 for d in rows if d['classifier']['error']))


def judge3_input():
    items = json.load(open(OUT + '/sample.json'))
    A = {(d['task'], d['seed'], d['step']): d for d in map(json.loads, open(OUT + '/calls.jsonl'))}
    P = passes()
    rng = random.Random(2512); key = {}; L = []
    for i in items:
        if i['kind'] != 'need':
            continue
        notes = []
        for p in i['points']:
            notes += [('opus', p, k, n) for k, n in enumerate((A.get((i['task'], i['seed'], p)) or {}).get('notes', []))]
            for s_ in range(3):
                notes += [(f'terra{s_ + 1}', p, k, n) for k, n in enumerate(P[(i['task'], i['seed'], p)][s_])]
        rng.shuffle(notes)
        L += [f'## {i["id"]}  task {i["task"]}', f'LACKING FACT: {i["what"]}', f'WHERE: {i["where"]}', 'NOTES:']
        for j, (w, p, k, n) in enumerate(notes, 1):
            nid = f'{i["id"]}-X{j}'; key[nid] = dict(writer=w, step=p, k=k, fact=n['fact'][:200])
            L.append(f'- [{nid}] (step {p}) {n["fact"]} ({n["where"]}) In the command: {n["conflict"]}')
        if not notes:
            L.append('- (no note was written)')
        L.append('')
    open(OUT + '/judge3_input.md', 'w').write('\n'.join(L))
    json.dump(key, open(OUT + '/judge3_key.json', 'w'))
    print('written', OUT + '/judge3_input.md', len('\n'.join(L)), 'chars,', len(key), 'notes')


def score3():
    items = [i for i in json.load(open(OUT + '/sample.json')) if i['kind'] == 'need']
    ctrl = [i for i in json.load(open(OUT + '/sample.json')) if i['kind'] == 'control']
    key = json.load(open(OUT + '/judge3_key.json'))
    V = {v['id']: v for v in json.load(open(OUT + '/judge3_verdict.json'))}
    U = {(d['task'], d['seed'], d['step']): d for d in map(json.loads, open(OUT + '/calls_terra3.jsonl'))}
    rank = {'stated': 2, 'near': 1, 'no': 0}; name = {2: 'stated', 1: 'near', 0: 'absent'}
    best = collections.defaultdict(dict); kinds = collections.defaultdict(collections.Counter)
    for nid, k in key.items():
        sec = nid.split('-')[0]; v = V.get(nid) or {}; it = next(i for i in items if i['id'] == sec)
        lab = rank.get(str(v.get('verdict', 'no')).lower(), 0)
        ws = [k['writer']] + (['terra union'] if k['writer'].startswith('terra') else [])
        if k['writer'].startswith('terra'):
            u = U.get((it['task'], it['seed'], k['step'])) or {}
            sidx = int(k['writer'][-1])
            pos = [j for j, n in enumerate(u.get('notes', [])) if n.get('sample') == sidx][k['k']] if [j for j, n in enumerate(u.get('notes', [])) if n.get('sample') == sidx] else None
            if pos is not None and pos in u.get('delivered', []):
                ws.append('terra3 delivered')
        for w in ws:
            best[w][sec] = max(best[w].get(sec, 0), lab)
            kinds[w][str(v.get('kind', 'other')).lower()] += 1
    calls = len(U)
    for w in ('opus', 'terra1', 'terra2', 'terra3', 'terra union', 'terra3 delivered'):
        a = collections.Counter(name[best[w].get(i['id'], 0)] for i in items)
        d = collections.Counter(name[best[w].get(i['id'], 0)] for i in items if i['decisive'])
        print(f'{w:17s} all 15: stated {a["stated"]:2d} near {a["near"]:2d} absent {a["absent"]:2d} | decisive 9: stated {d["stated"]} near {d["near"]} absent {d["absent"]} | kinds {dict(kinds[w])}')
    nd = sum(len(d['delivered']) for d in U.values())
    print(f'delivered notes per call (3 samples, classified): {nd / calls:.2f}; control points delivered: {[len((U.get((i["task"], i["seed"], i["points"][0])) or {}).get("delivered", [])) for i in ctrl]}')
    dd = collections.Counter(name[best['terra3 delivered'].get(i['id'], 0)] for i in items if i['decisive'])
    aa = collections.Counter(name[best['terra3 delivered'].get(i['id'], 0)] for i in items)
    print('continue line on the 3-sample delivered notes:', 'MET' if dd['stated'] >= 4 and aa['stated'] >= 7 and nd / calls <= 1.5 else 'NOT MET')
    for i in items:
        print(f'  {i["id"]} {"D" if i["decisive"] else "-"} {i["task"][:28]:28s} ' + ' '.join(f'{w}:{name[best[w].get(i["id"], 0)][:6]:6s}' for w in ('opus', 'terra1', 'terra2', 'terra3', 'terra3 delivered')) + f' | {i["what"][:60]}')


if __name__ == '__main__':
    cmd = ARGV[0] if ARGV else ''
    if cmd == 'pass':
        run_pass(int(ARGV[1]))
    else:
        {'run': run, 'judge-input': judge_input, 'score': score, 'union': union, 'judge3-input': judge3_input, 'score3': score3}.get(cmd, lambda: print(__doc__))()
