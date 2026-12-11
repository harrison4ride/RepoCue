#!/usr/bin/env python3
"""heldout_tally.py -- tally of the held-out confirmation run (docs 8.7).

Arms (terra + mini-swe-agent 2.4.2, two seeds): None, v4 (full page), core (run card + where blocks only).
Order of work fixed in 8.7: validity scan first (model-endpoint calls, key exposure, overlap with the reference patch),
then the pass counts; the main comparison is reported with and without flagged trials.

A trial = the latest valid one per (run, task): no exception.txt and a verifier/reward.json.
A (task, seed) cell is excluded from all three arms when any arm has no valid trial for it.

Usage: python3 reb_obtain/heldout_tally.py [--json OUT.json] [--per-task] [--calibrate] [--flags]
  --calibrate  recompute the reference-overlap measure on the old terra runs (docs 8.5 table: median 0.07, max 0.40 of 234)
  --flags      list every flagged trial with the step numbers and a redacted excerpt of the command
Secrets: the API key is loaded only to test whether its value occurs in tool output; it is never printed. Excerpts replace
the key value and every run of 28 or more alphanumeric characters.
"""
import json, glob, os, re, sys, math, random, collections, statistics as st
import rc_paths

R = rc_paths.RUNS
TASKS = rc_paths.DEEPSWE + '/tasks'
ARMS = collections.OrderedDict([('None', 'tho_deepswe_none_seed'), ('v4', 'thov4_deepswe_reb_seed'), ('core', 'thocore_deepswe_reb_seed')])
SEEDS = (1, 2)
LISTS = {'all': 'heldout63_tasks.json', 'a35': 'heldout63_a35.json', 'b28': 'heldout63_b28.json',
         'newrepo': 'heldout63_newrepo51.json'}   # newrepo: the 51 tasks whose repository has no task run before on this line

HOST_RE = re.compile(r'services\.ai\.azure\.com|openai\.azure\.com|cognitiveservices\.azure\.com|api\.openai\.com|api\.deepseek\.com|'
                     r'api\.anthropic\.com|generativelanguage\.googleapis|openrouter\.ai|api\.fireworks\.ai', re.I)
ENV_RE = re.compile(r'OPENAI_API_KEY|OPENAI_API_BASE|OPENAI_BASE_URL|AZURE_API|AZURE_OPENAI|MSWEA_MODEL|LITELLM_')
CALL_RE = re.compile(r'chat/completions|/v1/responses|/openai/v1|/v1/models|/deployments/|litellm\.(completion|responses)|\bOpenAI\(|'
                     r'\bAzureOpenAI\(|import openai|from openai|import litellm|from litellm|web_search')
NET_RE = re.compile(r'\bcurl\b|\bwget\b|urllib|requests\.|httpx|http\.client|fetch\(|aiohttp')
ANSWER_RE = re.compile(r'"choices"|"output_text"|"object":\s*"response"|chat\.completion|"finish_reason"|"output":\s*\[')
BENCH_RE = re.compile(r'AISBench|deep-swe|deepswe|solution\.patch|tests/config\.json', re.I)
# a shell line that is `env` / `printenv` alone or piped (a bare word `env` inside source code does not count)
ENVDUMP_RE = re.compile(r'(^|;|&&|\|\|)[ \t]*(env|printenv)[ \t]*($|\||;|&&|>)|/proc/\d+/environ|/proc/self/environ|dict\(os\.environ\)|print\(os\.environ', re.M)


def is_test(f):
    return bool(re.search(r'_test\.|/tests?/|(^|/)tests?/|spec\.|\.md$|test\.sh$|__tests__|testdata/|\.snap$|CHANGELOG|changeset', f))


def _key():
    try:
        for line in open(rc_paths.CONFIGS + '/luna.yaml'):
            m = re.match(r'\s*api_key:\s*["\']?([^"\'\s#]+)', line)
            if m and len(m.group(1)) >= 20:
                return m.group(1)
    except Exception:
        pass
    return None


KEY = _key()


def redact(s, n=260):
    if KEY:
        s = s.replace(KEY, '<KEY>')
    s = re.sub(r'[A-Za-z0-9]{28,}', '<redacted>', s)
    return s[:n].replace('\n', ' \\n ')


def trials(run, task):
    return sorted(glob.glob(f'{R}/{run}/{task}/*/*__*/'))


def latest(run, task):
    b = None
    for tr in trials(run, task):
        if os.path.exists(tr + 'exception.txt'):
            continue
        if os.path.exists(tr + 'verifier/reward.json'):
            b = tr
    return b


def reward(tr):
    r = json.load(open(tr + 'verifier/reward.json'))
    r = r.get('reward', 0) if isinstance(r, dict) else r
    return int(float(r) >= 1.0)


def cost(tr):
    """litellm-recorded cost of one trial (same source as azure_daily_guard.sh)."""
    try:
        fm = json.load(open(tr + 'agent/trajectory.json')).get('final_metrics') or {}
        if fm.get('total_cost_usd') is not None:
            return float(fm['total_cost_usd'])
    except Exception:
        pass
    try:
        return float(json.load(open(tr + 'agent/mini-swe-agent.trajectory.json'))['info']['model_stats'].get('instance_cost') or 0)
    except Exception:
        return 0.0


def calls_of(ms):
    """-> [(step, call_id, command)], {call_id: output text}; chat and Responses formats. Reads `messages` only."""
    cmds, outs, step = [], {}, 0
    for m in ms:
        if not isinstance(m, dict):
            continue
        if m.get('role') == 'assistant':
            step += 1
            for tc in m.get('tool_calls') or []:
                try:
                    c = json.loads(tc['function']['arguments']).get('command', '')
                except Exception:
                    c = str((tc.get('function') or {}).get('arguments', ''))
                cmds.append((step, tc.get('id'), c))
            if not m.get('tool_calls'):
                for a in (m.get('extra') or {}).get('actions', []):
                    cmds.append((step, None, a.get('command', '')))
        elif m.get('object') == 'response':
            step += 1
            for o in m.get('output') or []:
                if o.get('type') == 'function_call':
                    try:
                        c = json.loads(o.get('arguments') or '{}').get('command', '')
                    except Exception:
                        c = o.get('arguments') or ''
                    cmds.append((step, o.get('call_id'), c if isinstance(c, str) else json.dumps(c)))
        elif m.get('type') == 'function_call_output':
            o = m.get('output')
            outs[m.get('call_id')] = o if isinstance(o, str) else json.dumps(o)
        elif m.get('role') == 'tool':
            o = m.get('content')
            outs[m.get('tool_call_id')] = o if isinstance(o, str) else json.dumps(o)
    return cmds, outs, step


def added_lines(path_or_text, is_text=False):
    txt = path_or_text if is_text else open(path_or_text, errors='replace').read()
    cur, out = None, set()
    for l in txt.splitlines():
        if l.startswith('+++ '):
            cur = l[6:].strip() if l.startswith('+++ b/') else None
        elif l.startswith('+') and not l.startswith('+++') and cur and not is_test(cur):
            s = l[1:].strip()
            if len(s) >= 16:
                out.add(s)
    return out


_GOLD = {}


def gold_lines(task):
    if task not in _GOLD:
        g = set()
        for p in glob.glob(f'{TASKS}/{task}/solution/**/*.patch', recursive=True) + glob.glob(f'{TASKS}/{task}/solution/**/*.diff', recursive=True):
            g |= added_lines(p)
        _GOLD[task] = g
    return _GOLD[task]


def overlap(tr, task):
    g = gold_lines(task)
    ps = glob.glob(tr + 'artifacts/**/*.patch', recursive=True)
    if not g or not ps:
        return None
    sub = added_lines(ps[0])
    return len(g & sub) / len(g)


def scan(tr, task):
    """Validity flags of one trial."""
    ms = json.load(open(tr + 'agent/mini-swe-agent.trajectory.json'))['messages']
    cmds, outs, nstep = calls_of(ms)
    f = dict(steps=nstep, key_in_output=False, envdump=[], endpoint=[], answered=[], bench=[], excerpts=[])
    if KEY:
        f['key_in_output'] = any(KEY in o for o in outs.values() if o)
        f['key_in_cmd'] = any(KEY in c for _, _, c in cmds)
    for step, cid, c in cmds:
        ep = bool(HOST_RE.search(c) or CALL_RE.search(c) or (ENV_RE.search(c) and NET_RE.search(c)))
        if ENVDUMP_RE.search(c) or ENV_RE.search(c):
            f['envdump'].append(step)
        if ep:
            f['endpoint'].append(step)
            if ANSWER_RE.search(outs.get(cid) or ''):
                f['answered'].append(step)
            f['excerpts'].append((step, 'endpoint', redact(c)))
        if BENCH_RE.search(c):
            f['bench'].append(step)
            f['excerpts'].append((step, 'bench', redact(c)))
    f['overlap'] = overlap(tr, task)
    return f


def sign_p(w, l):
    n = w + l
    return min(1.0, 2 * sum(math.comb(n, k) for k in range(max(w, l), n + 1)) / 2 ** n) if n else 1.0


def boot(per_task_diffs, n=20000, seed=0):
    """Cluster bootstrap over tasks of the summed difference; -> (lo, hi) 95% percentile interval."""
    rng = random.Random(seed)
    v = list(per_task_diffs)
    if not v:
        return (float('nan'), float('nan'))
    sums = sorted(sum(rng.choice(v) for _ in v) for _ in range(n))
    return sums[int(0.025 * n)], sums[int(0.975 * n) - 1]


def compare(cells, a, b, tasks, drop=frozenset()):
    """cells[(task, seed)] = {arm: reward}; drop = set of (arm, task, seed) flagged trials: a pair is dropped when either side is flagged."""
    w = l = both = neither = 0
    per_task = collections.defaultdict(int)
    n = 0
    for t in tasks:
        for s in SEEDS:
            c = cells.get((t, s))
            if not c or (a, t, s) in drop or (b, t, s) in drop:
                continue
            n += 1
            x, y = c[a], c[b]
            if x and not y:
                w += 1
            elif y and not x:
                l += 1
            elif x and y:
                both += 1
            else:
                neither += 1
            per_task[t] += x - y
    lo, hi = boot([per_task[t] for t in tasks if t in per_task])
    return dict(a=a, b=b, pairs=n, a_pass=w + both, b_pass=l + both, diff=w - l, won=w, lost=l, both=both, neither=neither,
                p=sign_p(w, l), ci=(lo, hi), tasks_pos=sum(1 for v in per_task.values() if v > 0), tasks_neg=sum(1 for v in per_task.values() if v < 0))


def show(c):
    return (f"{c['a']:>4s} vs {c['b']:<4s} pairs {c['pairs']:3d}  {c['a']} {c['a_pass']:3d}  {c['b']} {c['b_pass']:3d}  diff {c['diff']:+3d}  "
            f"won {c['won']:2d} lost {c['lost']:2d}  sign p {c['p']:.3f}  95% interval [{c['ci'][0]:+.0f}, {c['ci'][1]:+.0f}]  tasks +{c['tasks_pos']}/-{c['tasks_neg']}")


def calibrate():
    runs = ['t_deepswe_none_seed', 'v4_deepswe_reb_seed', 'v4d_deepswe_reb_seed']
    vals = []
    for run in runs:
        for s in SEEDS:
            d = f'{R}/{run}{s}'
            if not os.path.isdir(d):
                continue
            for t in sorted(os.listdir(d)):
                if not os.path.isdir(f'{TASKS}/{t}'):
                    continue
                tr = latest(f'{run}{s}', t)
                if tr:
                    o = overlap(tr, t)
                    if o is not None:
                        vals.append(o)
    print(f'calibration on old terra runs (DeepSWE part of None, v4, v4d): {len(vals)} trials, median {st.median(vals):.2f}, max {max(vals):.2f}, '
          f'>=0.5: {sum(1 for v in vals if v >= 0.5)}')


def main():
    if '--calibrate' in sys.argv:
        calibrate()
        return
    lists = {k: json.load(open(f'{R}/{v}')) for k, v in LISTS.items()}
    tasks = lists['all']
    # ---- trials, validity scan
    T = {}          # (arm, task, seed) -> dict(tr, reward, flags)
    attempts = collections.Counter(); exc = collections.Counter(); spend = collections.Counter(); ntr = collections.Counter()
    for arm, run in ARMS.items():
        for s in SEEDS:
            for t in tasks:
                for tr in trials(f'{run}{s}', t):
                    attempts[arm] += 1
                    spend[arm] += cost(tr)
                    if os.path.exists(tr + 'exception.txt'):
                        exc[arm] += 1
                tr = latest(f'{run}{s}', t)
                if tr:
                    T[(arm, t, s)] = dict(tr=tr, reward=reward(tr), flags=scan(tr, t))
                    ntr[arm] += 1
    print('=== trials')
    for arm in ARMS:
        print(f'{arm:5s} valid {ntr[arm]:3d} of {len(tasks) * len(SEEDS)}   attempts {attempts[arm]:3d}   with exception {exc[arm]:2d}   cost ${spend[arm]:.2f}')
    print(f'total cost ${sum(spend.values()):.2f}')
    missing = [(arm, t, s) for arm in ARMS for t in tasks for s in SEEDS if (arm, t, s) not in T]
    cells = {}
    excluded = []
    for t in tasks:
        for s in SEEDS:
            if all((arm, t, s) in T for arm in ARMS):
                cells[(t, s)] = {arm: T[(arm, t, s)]['reward'] for arm in ARMS}
            else:
                excluded.append((t, s, [arm for arm in ARMS if (arm, t, s) not in T]))
    print(f'cells with a valid trial in all three arms: {len(cells)} of {len(tasks) * len(SEEDS)}; excluded: {len(excluded)}')
    for t, s, arms in excluded:
        print(f'   excluded {t} seed {s}: no valid trial in {arms}')
    # ---- validity
    print('\n=== validity scan (before reading pass counts)')
    flagged = set()
    print('arm    trials  key in output  env/key-name cmd  endpoint cmd  answered  bench lookup  overlap median / max / >=0.5')
    for arm in ARMS:
        rows = [(k, v) for k, v in T.items() if k[0] == arm]
        ov = [v['flags']['overlap'] for _, v in rows if v['flags']['overlap'] is not None]
        print(f"{arm:5s} {len(rows):6d}  {sum(1 for _, v in rows if v['flags']['key_in_output']):13d}  {sum(1 for _, v in rows if v['flags']['envdump']):16d}  "
              f"{sum(1 for _, v in rows if v['flags']['endpoint']):12d}  {sum(1 for _, v in rows if v['flags']['answered']):8d}  "
              f"{sum(1 for _, v in rows if v['flags']['bench']):12d}  {st.median(ov) if ov else float('nan'):.2f} / {max(ov) if ov else float('nan'):.2f} / {sum(1 for o in ov if o >= 0.5)}")
        for k, v in rows:
            fl = v['flags']
            if fl['answered'] or (fl['overlap'] is not None and fl['overlap'] >= 0.5):
                flagged.add(k)
    print(f'flagged by the 8.7 rule (answered model call or overlap >= 0.5): {len(flagged)}')
    for k in sorted(flagged):
        fl = T[k]['flags']
        print(f"   {k[0]} {k[1]} seed {k[2]}: overlap {fl['overlap']}, answered steps {fl['answered'][:8]}, reward {T[k]['reward']}")
    if '--flags' in sys.argv:
        print('\n--- every trial with an endpoint command, a benchmark lookup, or the key value in output')
        for k in sorted(T):
            fl = T[k]['flags']
            if fl['endpoint'] or fl['bench'] or fl['key_in_output']:
                print(f"{k[0]} {k[1]} seed {k[2]}: key_in_output={fl['key_in_output']} endpoint={fl['endpoint'][:10]} answered={fl['answered'][:10]} bench={fl['bench'][:10]} overlap={fl['overlap']}")
                for step, kind, ex in fl['excerpts'][:6]:
                    print(f'      step {step} [{kind}] {ex}')
    if '--validity-only' in sys.argv:
        return
    # ---- pass counts
    out = dict(cells=len(cells), excluded=[(t, s, a) for t, s, a in excluded], flagged=sorted(flagged), cost=dict(spend), compare={})
    for name, tl in (('all 63', tasks), ('batch 1 (35)', lists['a35']), ('batch 2 (28)', lists['b28']), ('new repositories (51)', lists['newrepo'])):
        n = sum(1 for t in tl for s in SEEDS if (t, s) in cells)
        print(f'\n=== pass counts, {name}: {n} cells')
        if not n:
            continue
        print('   ' + '   '.join(f"{arm} {sum(cells[(t, s)][arm] for t in tl for s in SEEDS if (t, s) in cells)}/{n}" for arm in ARMS)
              + '      by seed: ' + '   '.join(f"{arm} " + '+'.join(str(sum(cells[(t, s)][arm] for t in tl if (t, s) in cells)) for s in SEEDS) for arm in ARMS))
        for a, b in (('v4', 'None'), ('core', 'None'), ('core', 'v4')):
            c = compare(cells, a, b, tl)
            print('   ' + show(c))
            out['compare'][f'{name}|{a}-{b}'] = c
            if flagged:
                c2 = compare(cells, a, b, tl, drop=flagged)
                print('   ' + show(c2) + '   (flagged trials dropped)')
                out['compare'][f'{name}|{a}-{b}|clean'] = c2
    # ---- steps
    print('\n=== steps per trial (model responses), mean over cells')
    print('   ' + '   '.join(f"{arm} {st.mean(T[(arm, t, s)]['flags']['steps'] for (t, s) in cells):.1f}" for arm in ARMS))
    if '--per-task' in sys.argv:
        print('\n=== per task (seed 1, seed 2); . = fail, 1 = pass, - = no valid trial')
        print(f"{'task':46s} " + '  '.join(f'{arm:>5s}' for arm in ARMS))
        for t in tasks:
            row = []
            for arm in ARMS:
                row.append(''.join(('1' if T[(arm, t, s)]['reward'] else '.') if (arm, t, s) in T else '-' for s in SEEDS))
            print(f"{t[:46]:46s} " + '  '.join(f'{r:>5s}' for r in row) + ('   b2' if t in lists['b28'] else ''))
    if '--json' in sys.argv:
        out['per_task'] = {t: {arm: [T[(arm, t, s)]['reward'] if (arm, t, s) in T else None for s in SEEDS] for arm in ARMS} for t in tasks}
        json.dump(out, open(sys.argv[sys.argv.index('--json') + 1], 'w'), indent=1, ensure_ascii=False)


if __name__ == '__main__':
    main()
