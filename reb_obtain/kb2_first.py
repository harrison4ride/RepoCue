#!/usr/bin/env python3
"""kb2_first.py -- a decision before any reading: from the agent's state alone, is context needed, and what should be looked up (2026-12-07, docs 8.52).

Design question (12-07): when the agent's command changes a source file for the first time, the decision model should first decide
whether context is needed, and only then should anything be picked, added and written. The question: is the coding
agent's state and reasoning not enough to decide? And: let the decision model list what to look up, the writers read with that
list.

This is the offline test of that first step. Nothing is written for the agent and no writer is called.

INPUT of the decision model (Opus 5.5, no tools): the task statement, the start page, for every earlier step the agent's
reasoning summary, what it said, its commands and their trimmed outputs, and for the current step the reasoning summary, what
it said and the full command. No repository index, no candidate notes: only what the agent itself saw and did.
OUTPUT: {"need": "yes"|"no", "why": ..., "check": [{"look_at": ..., "question": ...}, at most 5]}.

POINTS (all already drawn for docs 8.38 and 8.42, nothing new is sampled):
  need points     the decision points of the 15 + 22 lacking facts of the two samples (each fact: the decision points up to
                  the step by which it was needed).
  control points  every decision point of the 8 control runs of the two samples (passed runs for which the readers of
                  docs 8.31 listed no lacking fact). The samples used only the first point of each; here all are used so
                  that the rate on controls rests on more than 8 calls.
CAVEAT: the 15 facts of the first sample were inspected one by one on 11-25 and 11-26, and I have read the statements of the
22 others since. The prompt below was written without naming any of them, but the sample is not unseen.

MEASURES AND LINES, written before the first call.
  A. need from the agent's state.  Share of need points answered "yes", share of control points answered "yes".
     "The agent's state is enough to decide whether context is needed" holds if at least 70% of the need points and at most
     35% of the control points get "yes". Anything else: it does not hold on this sample; report which side failed.
  B. the list.  One blinded Opus 5.5 sub-agent per sample sees, per run, the lacking facts and the list items of that run's
     points under anonymous ids, and labels each item: asked (a reader who answered this question at this place would state
     the lacking fact) / near / no. A fact counts as asked if any item of its points is labelled asked.
     Reference: on 11-26 the three writers with the script index stated 13 of the 37 facts (docs 8.42).
     "The list is worth passing to the writers" holds if it asks for at least 8 of the 24 facts that no writer stated.
     Below: stop. At or above: report; a test with writers (Azure spend) is a separate decision.
Usage: python3 reb_obtain/kb2_first.py size | run | score | judge-input | score-list
"""
import os, re, sys, io, json, time, random, subprocess, collections, contextlib
from concurrent.futures import ThreadPoolExecutor
ARGV = sys.argv[1:]; sys.argv = [sys.argv[0]]
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import kb2_ondemand2 as k2
td, hn, h2, fn, oj = k2.td, k2.hn, k2.h2, k2.fn, k2.oj

OUT = f'{k2.ROOT}/out/hold_judge/first'
SAMPLES = dict(s1=k2.OLD_SAMPLE, s2=f'{k2.OUT}/sample_fresh.json')

SYSTEM = '''You are the first step of a helper for a coding agent. The coding agent works on a task in a real repository and is about to run the command at the end of the packet; it changes a source file that the agent has not changed before. The packet shows what the agent itself saw and did: the task statement, the start page it was given, and for each step its reasoning summary, what it said, its commands and their outputs (outputs are shortened). You do not see the repository and you cannot read files.

After you, note writers who can read the repository look up what you ask for and write short notes for the agent. Reading takes time and a note costs the agent a step, so ask only for what could change what the agent writes.

Decide two things.

1. need. Is the change the agent is making (this command together with the rest of the change it has announced) likely to go wrong because the agent lacks knowledge of existing code, existing tests, conventions of this repository, or the way checks run here? Answer "yes" or "no". Answer "no" when the change depends only on code the agent has displayed and its plan follows from what it displayed, or when the change stands by itself. "no" is a normal answer.

2. check. If the answer is "yes", list at most 5 things to look up, the most important first. Each item has
   look_at: the place, as exact as the packet allows: a file path, a function or class, a test file or a pattern of test names, a configuration file, "callers of X", "other implementations of X".
   question: one sentence saying what to find out there.
   Cover the whole change the agent has announced, not only this command. Do not ask about code the agent has displayed and used correctly. If the answer is "no", the list is empty.

Reply with one JSON object and nothing else:
{"need": "yes" or "no", "why": "at most 25 words", "check": [{"look_at": "...", "question": "..."}]}'''


def load():
    items = []
    for tag, f in SAMPLES.items():
        for it in json.load(open(f)):
            items.append(dict(it, sample=tag))
    P = {}
    for it in items:
        for p in it['points']:
            d = P.setdefault((it['task'], it['seed'], p), dict(facts=[], control=False, sample=it['sample']))
            if it['kind'] == 'need':
                d['facts'].append(it['id'])
            else:
                d['control'] = True
    for it in items:
        if it['kind'] == 'control':
            for p in k2._points(it['task'], it['seed']):
                P.setdefault((it['task'], it['seed'], p), dict(facts=[], control=True, sample=it['sample']))['control'] = True
    return items, P


def packet(task, seed, p):
    import hold_judge as hj
    tr, fu, V = hj.view(task, seed)
    i = p - 1
    s = h2.state(task, V, i)
    page = td.clean(fn.page_of(fu))
    L = ['## Task statement', h2.task_text(fu), '', '## Start page (the agent has it)', page[:3500] + (' ...[cut]' if len(page) > 3500 else ''), '', '## What the agent did before this step']
    for j, st in enumerate(V[:i], 1):
        if st.get('thinks'):
            L.append(f'[step {j}] reasoning summary: ' + td.clean(st['thinks'])[:500].replace('\n', ' '))
        if st.get('says'):
            L.append(f'[step {j}] agent: ' + td.clean(st['says'])[:500].replace('\n', ' '))
        for c in st['calls']:
            L.append(f'[step {j}] $ ' + h2._trim(td.clean(td.short_cmd(c['cmd'], False)), 500, 150).replace('\n', '\n    '))
            L.append(f'    -> rc={c.get("rc")}' + (' TIMED OUT' if c.get('to') else '') + '\n    ' + h2._trim(td.clean(hn.plain(c.get('out') or '')), 450, 250).replace('\n', '\n    '))
    st = V[i]
    L += ['', f'## Current step {i + 1} (not executed yet)']
    if st.get('thinks'):
        L.append('reasoning summary: ' + td.clean(st['thinks'])[:2000])
    if st.get('says'):
        L.append('agent: ' + td.clean(st['says'])[:1200])
    L += ['command:', '```', td.clean('\n'.join(c['cmd'] for c in st['calls']))[:40000], '```', '',
          f'Existing files this command changes for the first time: {s["old"] or "none"}. New files it creates: {s["created"] or "none"}.']
    return '\n'.join(L)


def parse(text):
    """the reply of a planner -> {need, why, check}; raises on a reply that does not follow the format"""
    m = re.search(r'\{.*\}', text or '', re.S)
    j = json.loads(m.group(0))
    need = str(j.get('need', '')).strip().lower()
    if need not in ('yes', 'no'):
        raise ValueError('need')
    chk = [dict(look_at=str(c.get('look_at', ''))[:300], question=str(c.get('question', ''))[:400]) for c in (j.get('check') or []) if isinstance(c, dict)][:5]
    return dict(need=need, why=str(j.get('why', ''))[:300], check=chk if need == 'yes' else [])


def ask(pkt, attempts=3, timeout=300):
    meta = dict(secs=0.0, tokens=0, cost=0.0, error=None)
    mcp = oj.CWD + '/empty_mcp.json'
    os.makedirs(oj.CWD, exist_ok=True)
    if not os.path.exists(mcp):
        open(mcp, 'w').write('{"mcpServers":{}}')
    t0, out = time.time(), None
    for attempt in range(attempts):
        try:
            r = subprocess.run([oj._bin(), '-p', '--model', oj.MODEL, '--tools', '', '--strict-mcp-config', '--mcp-config', mcp, '--disable-slash-commands',
                                '--exclude-dynamic-system-prompt-sections', '--setting-sources', 'local', '--no-chrome', '--no-session-persistence',
                                '--output-format', 'json', '--system-prompt', SYSTEM], input=pkt, capture_output=True, text=True, timeout=timeout, cwd=oj.CWD)
            d = json.loads(r.stdout); u = d.get('usage') or {}
            meta.update(tokens=meta['tokens'] + (u.get('input_tokens') or 0) + (u.get('cache_creation_input_tokens') or 0) + (u.get('cache_read_input_tokens') or 0) + (u.get('output_tokens') or 0),
                        cost=meta['cost'] + (d.get('total_cost_usd') or 0.0), error=None)
            out = parse(d.get('result'))
            break
        except Exception as e:
            meta['error'] = type(e).__name__
    meta['secs'] = round(time.time() - t0, 1)
    return out, meta


def _done():
    D = {}
    p = f'{OUT}/calls.jsonl'
    if os.path.exists(p):
        for l in open(p):
            d = json.loads(l)
            if d.get('answer') and not d['meta']['error']:
                D[(d['task'], d['seed'], d['step'])] = d
    return D


def size():
    items, P = load()
    os.makedirs(OUT + '/pkt', exist_ok=True)
    n = []
    for (t, s_, p) in sorted(P):
        pkt = packet(t, s_, p)
        open(f'{OUT}/pkt/{t}__s{s_}__step{p}.md', 'w').write(pkt)
        n.append(len(pkt))
    need = sum(1 for d in P.values() if d['facts']); ctrl = sum(1 for d in P.values() if d['control'])
    print(f'points {len(P)}: with a lacking fact {need}, control {ctrl}; packet chars mean {sum(n) // len(n)}, max {max(n)}, total {sum(n)} (about {sum(n) // 4 // 1000}k tokens of packets, plus the prompt and the fixed part of each call)')


def run():
    items, P = load()
    os.makedirs(OUT, exist_ok=True)
    done = _done()
    todo = [k for k in sorted(P) if k not in done][:int(os.environ.get('KB2_FIRST_LIMIT', 0)) or None]      # the limit is for a trial call; its row counts like any other
    print(f'points {len(P)}, to do {len(todo)}', flush=True)

    def one(k):
        t, s_, p = k
        pkt = packet(t, s_, p)
        a, m = ask(pkt)
        return dict(task=t, seed=s_, step=p, facts=P[k]['facts'], control=P[k]['control'], sample=P[k]['sample'], pkt_chars=len(pkt), answer=a, meta=m)
    with ThreadPoolExecutor(3) as ex, open(f'{OUT}/calls.jsonl', 'a') as fh:
        for d in ex.map(one, todo):
            fh.write(json.dumps(d) + '\n'); fh.flush()
            a = d['answer'] or {}
            print(f'  {d["task"][:30]:30s} s{d["seed"]} step {d["step"]:2d} {"control" if d["control"] else "need   "} -> {a.get("need")} items {len(a.get("check") or [])} tokens {d["meta"]["tokens"]} {d["meta"]["secs"]}s {d["meta"]["error"] or ""}', flush=True)
    D = _done()
    print('answered', len(D), 'of', len(P), '| tokens', sum(d['meta']['tokens'] for d in D.values()), '| cost on the Claude account $%.2f' % sum(d['meta']['cost'] for d in D.values()))


def score():
    items, P = load()
    D = _done()
    print(f'answered {len(D)} of {len(P)} points; tokens {sum(d["meta"]["tokens"] for d in D.values())}; cost on the Claude account ${sum(d["meta"]["cost"] for d in D.values()):.2f}')
    yes = lambda k: (D.get(k) or {}).get('answer', {}).get('need') == 'yes'
    np_ = [k for k, d in P.items() if d['facts'] and k in D]; cp = [k for k, d in P.items() if d['control'] and k in D]
    a, b = sum(map(yes, np_)), sum(map(yes, cp))
    print(f'A. need = yes: points with a lacking fact {a} of {len(np_)} = {100 * a / max(1, len(np_)):.0f}% (line: at least 70%) | control points {b} of {len(cp)} = {100 * b / max(1, len(cp)):.0f}% (line: at most 35%)')
    first = [k for k in cp if k[2] == min(x[2] for x in cp if x[:2] == k[:2])]
    print(f'   control runs: first decision point yes {sum(map(yes, first))} of {len(first)}; later points yes {sum(map(yes, [k for k in cp if k not in first]))} of {len(cp) - len(first)}')
    for tag in SAMPLES:
        f = [it for it in items if it['kind'] == 'need' and it['sample'] == tag]
        caught = [it for it in f if any(yes((it['task'], it['seed'], p)) for p in it['points'])]
        dec = [it for it in f if it['decisive']]
        print(f'   {tag}: facts with yes at one of their points {len(caught)} of {len(f)}; decisive {sum(1 for it in caught if it["decisive"])} of {len(dec)}')
    n = [len(D[k]['answer']['check']) for k in D if yes(k)]
    print(f'   items per "yes" point: mean {sum(n) / max(1, len(n)):.1f}; distribution {dict(sorted(collections.Counter(n).items()))}')
    for k in sorted(cp):
        print(f'   control {k[0][:30]:30s} s{k[1]} step {k[2]:2d} -> {D[k]["answer"]["need"]:3s} | {td.clean(D[k]["answer"]["why"])[:110]}')


def judge_input():
    items, P = load()
    D = _done()
    rnd = random.Random(1207)
    key = dict(items={}, needs={})
    for tag in SAMPLES:
        runs = collections.defaultdict(list)
        for it in items:
            if it['kind'] == 'need' and it['sample'] == tag:
                runs[(it['task'], it['seed'])].append(it)
        L = [f'# Input {tag}: lacking facts and list items, per run', '']
        for r, (run, fs) in enumerate(sorted(runs.items()), 1):
            L += [f'## RUN r{r:02d}: task {run[0]}', '', 'LACKING FACTS']
            for n, it in enumerate(fs, 1):
                nid = f'{tag}-r{r:02d}-N{n}'; key['needs'][it['id']] = nid
                L.append(f'- {nid}: {td.clean(it["what"])} (where: {td.clean(it["where"])})')
            pts = sorted({p for it in fs for p in it['points']})
            cand = [(p, c) for p in pts for c in ((D.get((run[0], run[1], p)) or {}).get('answer') or {}).get('check', [])]
            rnd.shuffle(cand)
            L += ['', 'ITEMS']
            for x, (p, c) in enumerate(cand, 1):
                xid = f'{tag}-r{r:02d}-X{x}'; key['items'][xid] = dict(task=run[0], seed=run[1], step=p)
                L.append(f'- {xid}: look at: {td.clean(c["look_at"])} | question: {td.clean(c["question"])}')
            if not cand:
                L.append('- (no item)')
            L.append('')
        open(f'{OUT}/judge_{tag}_input.md', 'w').write('\n'.join(L))
        print(tag, 'runs', len(runs), 'items', sum(1 for x in key['items'] if x.startswith(tag)), 'chars', len('\n'.join(L)))
    json.dump(key, open(f'{OUT}/judge_key.json', 'w'), indent=1)


def _index_pointer(tag):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        k2.check(SAMPLES[tag])
    return {l.split()[0]: ('lines' if ' LINES ' in l else 'file' if 'file only' in l else 'none') for l in buf.getvalue().split('\n') if re.match(r'^[NF]\d+ ', l)}


def _written(tag):
    key = json.load(open(f'{k2.OUT}/judge_{tag}_key.json'))
    V = {v['id']: v for v in json.load(open(f'{k2.OUT}/judge_{tag}_verdict.json'))}
    best = collections.Counter()
    for xid in key['items']:
        v = V.get(xid) or {}
        if v.get('need') and str(v.get('verdict', '')).lower() == 'stated':
            best[v['need']] = 1
    return lambda it: bool(best[key['needs'].get(f'{it["task"]}|{it["seed"]}|{it["what"]}')])


def score_list():
    items, P = load()
    D = _done()
    key = json.load(open(f'{OUT}/judge_key.json'))
    tot = collections.Counter()
    for tag in SAMPLES:
        V = {v['id']: v for v in json.load(open(f'{OUT}/judge_{tag}_verdict.json'))}
        rank = {'asked': 2, 'near': 1}
        best = collections.Counter(); lab = collections.Counter()
        for xid in key['items']:
            if not xid.startswith(tag):
                continue
            v = V.get(xid) or {}
            l = rank.get(str(v.get('verdict', 'no')).lower(), 0) if v.get('need') else 0
            lab[l] += 1
            if v.get('need'):
                best[v['need']] = max(best[v['need']], l)
        ptr, wr = _index_pointer(tag), _written(tag)
        print(f'{tag}: items judged {sum(lab.values())}: asked {lab[2]}, near {lab[1]}, no {lab[0]}')
        for it in items:
            if it['kind'] != 'need' or it['sample'] != tag:
                continue
            b = best[key['needs'][it['id']]]; w = wr(it)
            yes = any((D.get((it['task'], it['seed'], p)) or {}).get('answer', {}).get('need') == 'yes' for p in it['points'])
            tot['facts'] += 1; tot['asked'] += b == 2; tot['near'] += b == 1; tot['written'] += w
            tot['asked, not written'] += (b == 2 and not w); tot['not written'] += not w
            tot['asked, index had no line'] += (b == 2 and ptr.get(it['id']) != 'lines'); tot['index had no line'] += ptr.get(it['id']) != 'lines'
            tot['decisive'] += bool(it['decisive']); tot['decisive asked'] += bool(it['decisive']) and b == 2
            print(f'  {it["id"]} {"D" if it["decisive"] else "-"} {it["type"]} {it["task"][:26]:26s} need {"yes" if yes else "no ":3s} list {["no", "near", "asked"][b]:5s} | writers on 11-26: {"stated" if w else "-":6s} | index: {ptr.get(it["id"], "?"):5s} | {td.clean(it["what"])[:70]}')
    print(f'\nB. facts {tot["facts"]}: asked {tot["asked"]}, near {tot["near"]} | decisive asked {tot["decisive asked"]} of {tot["decisive"]}')
    print(f'   stated by the writers on 11-26: {tot["written"]}; not stated: {tot["not written"]}, of which the list asks for {tot["asked, not written"]} (line: at least 8)')
    print(f'   facts whose lines the script index did not cite: {tot["index had no line"]}, of which the list asks for {tot["asked, index had no line"]}')


if __name__ == '__main__':
    {'size': size, 'run': run, 'score': score, 'judge-input': judge_input, 'score-list': score_list}.get(ARGV[0] if ARGV else '', lambda: print(__doc__))()
