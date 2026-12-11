#!/usr/bin/env python3
"""fastjudge_replay.py -- offline replay: can a fast model judge, step by step, which pre-built record the agent needs now?
(2026-11-21, docs 8.15.) No agent run. The only model calls are to the decision model (gpt-6-luna,
POST /v1/decisions, the same call reb_select.py uses).

Usage: python3 reb_obtain/fastjudge_replay.py test      one API call on one step, prints sizes and latency
       python3 reb_obtain/fastjudge_replay.py run       calls the API for every step, appends to OUT/fastjudge_replay.jsonl (resumable)
       python3 reb_obtain/fastjudge_replay.py report    no API call

DATA. 40 held-out trajectories of the terra v4 arm: the 21 read in docs 8.13 (16 with three or more slow-command timeouts,
5 with none) plus 19 drawn with random.Random(0) from the other v4 trials. Only the `messages` key is read.

RECORDS. The pre-built content is the page the agent saw at step 0, one record per bullet, labelled with its block
(run card / where / registry / consumers / sibling sets). Nothing new is written for this replay.

WHAT THE JUDGE SEES at step i, before the command of step i runs (what a plug-in between agent and tools would see):
the start of the task statement (1200 characters), the previous three steps (command head, return code, timeout flag), the
current step's reasoning summary, the text the agent wrote, and its command (heredoc bodies removed), then the numbered
records. Every string passes the secret filter of traj_dump (key lines dropped, runs of 28+ letters and digits masked).
One score question per record with three levels: No / Related / Needed. A record FIRES when P(Needed) >= 0.5.
Thresholds 0.3 and 0.7 are reported next to it.

METRICS, written before any call.
  M1 labelled need. A step is a NEED step when one of its calls timed out and that call's command holds a test, build,
     type-check, lint or run invocation. The judge CATCHES a need step when a run-card record fires at that step. Reported
     over all need steps and over the FIRST need step of each trajectory (no earlier timeout is visible in the history).
  M2 false alarms. Steps that hold such an invocation and did not time out: share where a run-card record fires.
  M3 firing volume. Share of steps where any record fires, records fired per step, by block.
  M4 descriptive only, for fired records that name a file: had the agent's commands already named that file before the
     step, do they name it within the next five steps, or never.
  M5 cost (usage.input_tokens at $0.10 per million) and seconds per call.
  Baseline for M1 and M2: the deterministic lookup of store_hits (fires when the command's family or ecosystem has a probe
  command that took 30 seconds or more). It needs no model and is computed from the command text and the store.
"""
import sys, os, re, json, time, random, collections, statistics as st
import rc_paths
from concurrent.futures import ThreadPoolExecutor

MODE = sys.argv[1] if len(sys.argv) > 1 else 'report'
sys.argv = [sys.argv[0]]
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import core_blocks as cb
import step_classes as sc
import store_hits as sh
import traj_dump as td

OUT = rc_paths.DATA + '/out'
LOG = OUT + '/fastjudge_replay.jsonl'
PRICE_IN = 0.10 / 1e6
BUDGET_TOKENS = 30_000_000          # hard stop at $3
CHUNK = 25                          # questions per call
READ = [('dynamodb-toolbox-lazy-recursive-schemas', 1), ('dynamodb-toolbox-lazy-recursive-schemas', 2), ('ink-grid-box-layout', 1),
        ('helm-unified-manifest-stream', 1), ('helm-unified-manifest-stream', 2), ('ink-grid-box-layout', 2),
        ('pebble-durability-wait-apis', 1), ('pebble-durability-wait-apis', 2), ('opa-rego-rule-profiling', 2),
        ('kcp-go-multiplexed-kcp-streams', 1), ('kcp-go-multiplexed-kcp-streams', 2), ('goreleaser-retry-publish-auditing', 1),
        ('prometheus-typed-label-sorting', 2), ('task-task-graph-export', 1), ('task-task-graph-export', 2),
        ('valibot-recursive-schema-composition', 1)]
CONTRAST = [('pest-character-class-coalescing', 1), ('meriyah-explicit-resource-declarations', 1), ('ipython-session-bundle-replay', 2),
            ('vitest-duration-sharding', 2), ('narwhals-rolling-window-suite', 1)]
LEVELS = [{"label": "No", "description": "The record has nothing to do with what the agent is doing at this step."},
          {"label": "Related", "description": "The record concerns what the agent is doing, but the current command already agrees with it, or knowing it would not change this step."},
          {"label": "Needed", "description": "The current command ignores or conflicts with this record. Showing the record now would change what the agent should do at this step."}]
BLOCK_NAME = {'runcard': 'run card', 'where': 'where', 'registry': 'registry', 'consumers': 'consumers', 'families': 'sibling sets'}


def trials():
    tasks = json.load(open(cb.R + '/heldout63_tasks.json'))
    rest = sorted((t, s) for t in tasks for s in cb.SEEDS if (t, s) not in READ + CONTRAST and cb.latest(sh.RUNS['v4'] + str(s), t))
    extra = random.Random(0).sample(rest, 19)
    return [(t, s, 'repeat') for t, s in READ] + [(t, s, 'contrast') for t, s in CONTRAST] + [(t, s, 'random') for t, s in extra]


def records(first_user):
    if '## Repository knowledge available' not in (first_user or ''):
        return []
    page = re.split(r'\n## ', first_user.split('## Repository knowledge available', 1)[1], maxsplit=1)[0]
    out, cur = [], None
    for line in page.split('\n'):
        s = line.strip()
        if not s:
            continue
        if not s.startswith('- ') and s.endswith(':'):
            cur = next((k for k, h in cb.BLOCKS if s.startswith(h)), 'other')
        elif s.startswith('- ') and cur:
            out.append(dict(id=f'R{len(out) + 1}', block=cur, text=td.clean(s[2:])[:420]))
    return out


def task_text(first_user):
    m = re.search(r'Please solve this issue:\s*(.*?)(?:\n\s*## Repository knowledge available|\Z)', first_user or '', re.S)
    return td.clean((m.group(1) if m else first_user or '').strip())[:1200]


def judge_input(task, steps, i, recs):
    lines = ['A coding agent is working on a task in a software repository. The records below were prepared about this repository '
             'before the task started. The agent saw them once at the start. You see the agent at one step, before its command runs.',
             '', 'TASK (beginning):', '<<<', task, '>>>', '', 'PREVIOUS STEPS (oldest first):']
    for j in range(max(0, i - 3), i):
        s = steps[j]
        for c in s['calls']:
            head = td.clean(sh.strip(c['cmd'])).replace('\n', ' ; ')[:300]
            lines.append(f'[step {j + 1}] {head}  -> ' + ('TIMED OUT (30-second command limit)' if c['to'] else f'return code {c["rc"]}'))
    if i == 0:
        lines.append('(none, this is the first step)')
    s = steps[i]
    lines += ['', f'CURRENT STEP {i + 1} (not executed yet):']
    if s['thinks']:
        lines.append('reasoning summary: ' + td.clean(s['thinks'])[:800])
    if s['says']:
        lines.append('agent says: ' + td.clean(s['says'])[:600])
    lines.append('command:')
    lines.append(td.clean('\n'.join(sh.strip(c['cmd']) for c in s['calls']))[:1500])
    lines += ['', 'RECORDS:'] + [f'[{r["id"]}] ({BLOCK_NAME.get(r["block"], r["block"])}) {r["text"]}' for r in recs]
    return '\n'.join(lines)


def decide(inp, qs, max_retry=4):
    import urllib.request
    key = open(rc_paths.CONFIGS + '/openai_decision.txt').read().strip()
    body = json.dumps({"model": "gpt-6-luna", "input": inp, "questions": qs}).encode()
    for k in range(max_retry):
        try:
            req = urllib.request.Request('https://api.openai.com/v1/decisions', data=body,
                                         headers={'Content-Type': 'application/json', 'Authorization': 'Bearer ' + key})
            return json.load(urllib.request.urlopen(req, timeout=120))
        except Exception as e:
            if k == max_retry - 1:
                raise RuntimeError(f'decision call failed: {type(e).__name__} {getattr(e, "code", "")}') from None
            time.sleep(8 * (k + 1))


def ask(inp, recs):
    probs, tokens, secs = {}, 0, 0.0
    for a in range(0, len(recs), CHUNK):
        chunk = recs[a:a + CHUNK]
        qs = [{"type": "score", "name": r['id'], "instructions": f'Consider record [{r["id"]}]. Rate whether the agent needs this record right now, at the current step.',
               "levels": LEVELS} for r in chunk]
        t0 = time.time()
        res = decide(inp, qs)
        secs += time.time() - t0
        tokens += (res.get('usage') or {}).get('input_tokens', 0)
        for ans in res.get('answers', []):
            probs[ans['name']] = {p['label']: round(p['probability'], 4) for p in ans.get('probabilities', [])}
    return probs, tokens, secs


def has_run(cmd):
    c = sh.strip(cmd)
    return bool(sh.fams(cmd) or sc.RUN_RE.search(c) or cb.TEST_RE.search(c))


def prepare():
    jobs = []
    for t, seed, group in trials():
        tr = cb.latest(sh.RUNS['v4'] + str(seed), t)
        first_user, steps = td.load(tr)
        steps = [s for s in steps if s['calls']]
        recs = records(first_user)
        task = task_text(first_user)
        store = sh.store(t)
        for i, s in enumerate(steps):
            need = any(c['to'] and has_run(c['cmd']) for c in s['calls'])
            run = any(has_run(c['cmd']) for c in s['calls'])
            rule = any(sh.tclass(c['cmd'], store) in ('slow-family', 'slow-eco') for c in s['calls'])
            jobs.append(dict(task=t, seed=seed, group=group, step=i + 1, n_steps=len(steps), need=need, run=run, rule=rule,
                             timeout=any(c['to'] for c in s['calls']), recs=recs, inp=(task, steps, i),
                             cmd='\n'.join(sh.strip(c['cmd']) for c in s['calls'])))
    return jobs


def run(limit=None):
    done = set()
    used = 0
    if os.path.exists(LOG):
        for l in open(LOG):
            d = json.loads(l); done.add((d['task'], d['seed'], d['step'])); used += d['tokens']
    jobs = [j for j in prepare() if (j['task'], j['seed'], j['step']) not in done and j['recs']]
    if limit:
        jobs = jobs[:limit]
    print(f'steps to judge: {len(jobs)}; already done: {len(done)}; tokens used so far: {used}', flush=True)
    state = dict(tokens=used, n=0, stop=False)
    f = open(LOG, 'a')

    def one(j):
        if state['stop']:
            return
        task, steps, i = j['inp']
        try:
            probs, tokens, secs = ask(judge_input(task, steps, i, j['recs']), j['recs'])
        except Exception as e:
            print('ERR', j['task'], j['seed'], j['step'], e, flush=True)
            return
        row = {k: j[k] for k in ('task', 'seed', 'group', 'step', 'n_steps', 'need', 'run', 'rule', 'timeout')}
        row.update(probs=probs, blocks={r['id']: r['block'] for r in j['recs']}, tokens=tokens, secs=round(secs, 2))
        f.write(json.dumps(row) + '\n'); f.flush()
        state['tokens'] += tokens; state['n'] += 1
        if state['tokens'] > BUDGET_TOKENS:
            state['stop'] = True
        if state['n'] % 100 == 0:
            print(f'{state["n"]} steps, tokens {state["tokens"]}, cost ${state["tokens"] * PRICE_IN:.2f}', flush=True)

    with ThreadPoolExecutor(6) as ex:
        list(ex.map(one, jobs))
    print(f'done: {state["n"]} steps this run; total tokens {state["tokens"]}; total cost ${state["tokens"] * PRICE_IN:.2f}'
          + ('; STOPPED at budget' if state['stop'] else ''), flush=True)


def fired(row, block=None, thr=0.5):
    return [r for r, p in row['probs'].items() if p.get('Needed', 0) >= thr and (block is None or row['blocks'][r] == block)]


def report():
    rows = [json.loads(l) for l in open(LOG)]
    by = collections.defaultdict(list)
    for r in rows:
        by[(r['task'], r['seed'])].append(r)
    for v in by.values():
        v.sort(key=lambda r: r['step'])
    tok = sum(r['tokens'] for r in rows)
    secs = sorted(r['secs'] for r in rows)
    print(f'trajectories {len(by)}, steps judged {len(rows)}; input tokens {tok} = ${tok * PRICE_IN:.2f}; per step {tok / len(rows):.0f} tokens, '
          f'${tok * PRICE_IN / len(rows):.5f}; seconds per step median {st.median(secs):.1f}, p90 {secs[len(secs) * 9 // 10]:.1f}')
    need = [r for r in rows if r['need']]
    first = [next(r for r in v if r['need']) for v in by.values() if any(r['need'] for r in v)]
    first_rep = [r for r in first if r['group'] == 'repeat']
    runok = [r for r in rows if r['run'] and not r['timeout']]
    print(f'\nM1 / M2. need steps {len(need)} in {len(first)} trajectories; run steps without a timeout {len(runok)}')
    print(f'{"":34s} {"all need":>9s} {"first need":>11s} {"first, 16 read":>15s} {"false alarm on run steps":>25s}')
    for thr in (0.3, 0.5, 0.7):
        c = lambda xs: sum(1 for r in xs if fired(r, 'runcard', thr))
        print(f'{"judge, run-card record, P>=" + str(thr):34s} {c(need):4d}/{len(need):<4d} {c(first):5d}/{len(first):<5d} {c(first_rep):7d}/{len(first_rep):<7d} '
              f'{c(runok):10d}/{len(runok)} = {c(runok) / max(len(runok), 1):.2f}')
    c = lambda xs: sum(1 for r in xs if r['rule'])
    print(f'{"deterministic lookup":34s} {c(need):4d}/{len(need):<4d} {c(first):5d}/{len(first):<5d} {c(first_rep):7d}/{len(first_rep):<7d} '
          f'{c(runok):10d}/{len(runok)} = {c(runok) / max(len(runok), 1):.2f}')
    both = sum(1 for r in need if r['rule'] and fired(r, 'runcard'))
    print(f'need steps caught by both {both}, by the judge only {sum(1 for r in need if fired(r, "runcard") and not r["rule"])}, '
          f'by the lookup only {sum(1 for r in need if r["rule"] and not fired(r, "runcard"))}, by neither '
          f'{sum(1 for r in need if not r["rule"] and not fired(r, "runcard"))}')
    for g in ('repeat', 'contrast', 'random'):
        x = [r for r in runok if r['group'] == g]
        if x:
            print(f'   false alarms on run steps, {g:8s}: judge {sum(1 for r in x if fired(r, "runcard"))}/{len(x)}, lookup {sum(1 for r in x if r["rule"])}/{len(x)}')
    print('\nM3. firing volume at P(Needed) >= 0.5')
    anyf = [r for r in rows if fired(r)]
    print(f'steps with any record fired: {len(anyf)}/{len(rows)} = {len(anyf) / len(rows):.2f}; records fired per step {sum(len(fired(r)) for r in rows) / len(rows):.2f}; '
          f'records offered per step {st.mean(len(r["probs"]) for r in rows):.1f}')
    for b in ('runcard', 'where', 'registry', 'consumers', 'families'):
        off = sum(1 for r in rows for k in r['blocks'].values() if k == b)
        fr = sum(len(fired(r, b)) for r in rows)
        st_ = sum(1 for r in rows if fired(r, b))
        rel = sum(1 for r in rows for k, p in r['probs'].items() if r['blocks'][k] == b and p.get('Related', 0) >= 0.5)
        print(f'  {BLOCK_NAME[b]:13s} offered {off:6d}  Needed {fr:5d} ({fr / max(off, 1):.3f})  Related {rel:5d} ({rel / max(off, 1):.3f})  steps with a fire {st_}')
    print('first step at which any record fires, per trajectory: median', st.median([next((r['step'] for r in v if fired(r)), r['n_steps'] + 1) for v in by.values()]))
    json.dump(dict(steps=len(rows), tokens=tok, cost=tok * PRICE_IN, need=len(need), first=len(first)), open(OUT + '/fastjudge_replay_summary.json', 'w'))


if __name__ == '__main__':
    if MODE == 'test':
        j = next(x for x in prepare() if x['need'])
        task, steps, i = j['inp']
        inp = judge_input(task, steps, i, j['recs'])
        print('input characters', len(inp), 'records', len(j['recs']))
        probs, tokens, secs = ask(inp, j['recs'])
        print('tokens', tokens, 'seconds', round(secs, 1), 'answers', len(probs))
        for r in j['recs']:
            print(r['id'], r['block'], probs.get(r['id']))
    elif MODE == 'run':
        run()
    else:
        report()
