#!/usr/bin/env python3
"""step_classes.py -- where does a ReAct run spend its steps, money, tokens and time? (2026-11-20, docs 8.11)

Offline, existing None-arm trajectories only. Reads the `messages` key only and prints aggregates only (no command text, no
tool output), so nothing an agent printed into a tool output can reach the terminal.

Usage: python3 reb_obtain/step_classes.py [terra|ds4|ds41]
  terra  held-out confirmation, 63 tasks x 2 seeds   runs/reb_pilot/tho_deepswe_none_seed{1,2}   (Responses format)
  ds4    DeepSeek-V4-Flash, matrix 15 x 2 seeds      runs/reb_pilot/ds4_deepswe_none_seed{1,2}   (chat format, no cost field)
  ds41   DeepSeek-V4.1, matrix 15 x 2 seeds          runs/reb_pilot/ds41_deepswe_none_seed{1,2}  (chat format, no cost field)

Rule, written before computing. One step = one model response with its tool call(s). Class of a step by its command text,
first match wins:
  edit   the command writes a file (core_blocks.EDIT_RE); such a command often also runs a test in the same call
  run    the command runs tests, a build or the program (core_blocks.TEST_RE or RUN_RE)
  look   the command only reads (LOOK_RE: cat, sed -n, head, tail, nl, grep, rg, find, ls, git log/show/diff/status, ...)
  other  anything else, including the final submit
Per step: cost = extra.cost of the response (terra only); output tokens from usage; reasoning = reasoning tokens (terra) or
characters of reasoning_content (DeepSeek); model seconds = this response's timestamp minus the previous event's timestamp;
tool seconds = tool-output timestamp minus this response's timestamp. Phase: before the first edit step / from it on.
"""
import sys, re, json, os, collections, statistics as st

MODEL = sys.argv[1] if len(sys.argv) > 1 else 'terra'
sys.argv = [sys.argv[0]]
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import core_blocks as cb

PREFIX = {'terra': 'tho_deepswe_none_seed', 'ds4': 'ds4_deepswe_none_seed', 'ds41': 'ds41_deepswe_none_seed'}[MODEL]
RUN_RE = re.compile(r'\b(go (build|vet|run)|cargo (build|check|run|clippy)|npm run \w+|pnpm (run )?\w*build|yarn build|tsc\b|make\b|'
                    r'python3? [\w./-]+\.py|python3? -c|python3? - <<|node [\w./-]+|node -e|deno (run|check)|bun run|ruff|eslint|mypy|gofmt -l|go fmt)')
LOOK_RE = re.compile(r'^\s*(cd [^&;]+(&&|;)\s*)?(cat|sed -n|head|tail|nl|grep|rg|find|ls|tree|wc|git (log|show|diff|status|blame|grep|ls-files)|awk|cut|sort|file|stat|pwd|which|echo)\b')


def cls(cmd):
    if cb.EDIT_RE.search(cmd):
        return 'edit'
    if cb.TEST_RE.search(cmd) or RUN_RE.search(cmd):
        return 'run'
    if LOOK_RE.search(cmd):
        return 'look'
    return 'other'


def _args(a):
    try:
        return json.loads(a or '{}').get('command', '')
    except Exception:
        return a or ''


def steps(tr):
    ms = json.load(open(tr + 'agent/mini-swe-agent.trajectory.json'))['messages']
    out, prev, cur = [], None, None
    for m in ms:
        if not isinstance(m, dict):
            continue
        ex = m.get('extra') or {}
        ts = ex.get('timestamp')
        is_resp = m.get('object') == 'response'
        is_asst = m.get('role') == 'assistant'
        if is_resp or is_asst:
            if is_resp:
                cmds = [_args(o.get('arguments')) for o in m.get('output') or [] if isinstance(o, dict) and o.get('type') == 'function_call']
                u = m.get('usage') or {}
                otok = u.get('output_tokens') or 0
                reason = (u.get('output_tokens_details') or {}).get('reasoning_tokens') or 0
            else:
                cmds = [_args((tc.get('function') or {}).get('arguments')) for tc in m.get('tool_calls') or []]
                u = ((ex.get('response') or {}).get('usage')) or {}
                otok = u.get('completion_tokens') or 0
                reason = len(m.get('reasoning_content') or '')
            cur = dict(cmd='\n'.join(cmds), cost=float(ex.get('cost') or 0), out=otok, reason=reason,
                       model_s=(ts - prev) if (ts and prev) else 0.0, tool_s=0.0, ts=ts, has=bool(cmds))
            out.append(cur)
            if ts:
                prev = ts
        elif m.get('type') == 'function_call_output' or m.get('role') == 'tool':
            if cur and ts and cur['ts']:
                cur['tool_s'] = max(cur['tool_s'], ts - cur['ts'])
            if ts:
                prev = max(prev or ts, ts)
        elif ts:
            prev = ts
    return [s for s in out if s['has']]


def main():
    agg = collections.defaultdict(collections.Counter)
    per_run = []
    for seed in cb.SEEDS:
        run = PREFIX + str(seed)
        if not os.path.isdir(f'{cb.R}/{run}'):
            continue
        for t in sorted(os.listdir(f'{cb.R}/{run}')):
            tr = cb.latest(run, t)
            if not tr:
                continue
            ss = steps(tr)
            if not ss:
                continue
            fe = next((i for i, s in enumerate(ss) if cls(s['cmd']) == 'edit'), len(ss))
            tot = collections.Counter()
            for i, s in enumerate(ss):
                c = cls(s['cmd'])
                for key in (c, 'ALL', ('pre' if i < fe else 'post') + ':ALL'):
                    a = agg[key]
                    a['n'] += 1; a['cost'] += s['cost']; a['out'] += s['out']; a['reason'] += s['reason']
                    a['model_s'] += s['model_s']; a['tool_s'] += s['tool_s']
                tot['n'] += 1; tot[c] += 1; tot['model_s'] += s['model_s']; tot['tool_s'] += s['tool_s']
            per_run.append(tot)
    n, A = len(per_run), agg['ALL']
    print(f'{MODEL}: runs {n}; steps/run {A["n"] / n:.1f}; cost/run ${A["cost"] / n:.3f}; '
          f'model min/run {A["model_s"] / n / 60:.1f}; tool min/run {A["tool_s"] / n / 60:.1f}')
    print(f'{"class":10s} {"steps":>6s} {"cost":>6s} {"out tok":>8s} {"reason":>7s} {"model t":>8s} {"tool t":>7s}   reason/step  model s/step  tool s/step')
    for key in ('look', 'run', 'edit', 'other', 'pre:ALL', 'post:ALL'):
        a = agg[key]
        if not a['n']:
            continue
        print(f'{key:10s} {a["n"] / A["n"]:6.2f} {a["cost"] / max(A["cost"], 1e-9):6.2f} {a["out"] / max(A["out"], 1):8.2f} '
              f'{a["reason"] / max(A["reason"], 1):7.2f} {a["model_s"] / A["model_s"]:8.2f} {a["tool_s"] / max(A["tool_s"], 1e-9):7.2f}   '
              f'{a["reason"] / a["n"]:11.0f}  {a["model_s"] / a["n"]:12.1f}  {a["tool_s"] / a["n"]:11.1f}')
    looks = sorted(r['look'] / r['n'] for r in per_run)
    print('look share of steps per run: median', round(st.median(looks), 2), 'p10', round(looks[len(looks) // 10], 2),
          'p90', round(looks[len(looks) * 9 // 10], 2))
    mt = [r['model_s'] / max(r['model_s'] + r['tool_s'], 1e-9) for r in per_run]
    print('model share of (model + tool) time per run: median', round(st.median(mt), 2))


if __name__ == '__main__':
    main()
