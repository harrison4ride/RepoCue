#!/usr/bin/env python3
"""traj_dump.py -- print one mini-swe-agent trajectory step by step for reading (2026-11-21, docs 8.13).

Usage: python3 reb_obtain/traj_dump.py <trial_dir> [--prompt] [--steps A-B] [--out N] [--tail M] [--full-cmd] [--index]
  <trial_dir>   .../runs/reb_pilot/<run>/<task>/<date>/<trial>/
  --prompt      print the first user message (task statement plus the knowledge page) and stop
  --index       one line per step (number, clock, seconds, timeout flag, command head) and stop
  --steps A-B   print only steps A to B (1-based, inclusive)
  --out N       characters of each tool output head (default 1500); --tail M characters of its tail (default 700)
  --full-cmd    print heredoc bodies in full (default: first 8 lines of each body)

Reads only the `messages` key of agent/mini-swe-agent.trajectory.json. It never opens config.json, result.json, the verifier
directory or `info.config`. Every printed line passes the filter below, because agents sometimes printed their environment:
lines holding API_KEY, Authorization, Bearer or api-key are dropped and any run of 28 or more letters and digits becomes <R>.
"""
import sys, re, json, os
import rc_paths

# header and variable forms only: a bare "authorization" also matches ordinary file names (crud.authorization.service.ts)
KEYLINE = re.compile(r'API_KEY|Authorization\s*["\']?\s*[:=]|Bearer\s+\S|api-key', re.I)
# what the plug-in gateway appended after a command's output (after / file modes); the agent's own log does not hold it
INJECT = {}
_INJ = rc_paths.RUNS + '/plugin_gateway/inject.jsonl'
if os.path.exists(_INJ):
    for _l in open(_INJ):
        try:
            _d = json.loads(_l); INJECT[_d['call_id']] = _d['text']
        except Exception:
            pass
LONG = re.compile(r'[A-Za-z0-9]{28,}')
HEREDOC = re.compile(r'(<<-?\s*[\'"]?(\w+)[\'"]?[^\n]*\n)(.*?)(\n\s*\2\b)', re.S)


CRED = re.compile(r'://[^/\s:@"\']+:[^/\s@"\']+@')     # user:password@ inside a URL (the egress proxy address shows up in error output)


def clean(s):
    s = '\n'.join(l for l in (s or '').split('\n') if not KEYLINE.search(l))
    return LONG.sub('<R>', CRED.sub('://<credentials>@', s))


def short_cmd(c, full):
    if full:
        return c

    def f(m):
        body = m.group(3).split('\n')
        if len(body) <= 10:
            return m.group(0)
        return m.group(1) + '\n'.join(body[:8]) + f'\n... ({len(body) - 8} more lines of heredoc body)' + m.group(4)
    return HEREDOC.sub(f, c)


def _cmd(a):
    try:
        return json.loads(a or '{}').get('command', '') or ''
    except Exception:
        return a or ''


def text_of(content):
    if isinstance(content, str):
        return content
    out = []
    for c in content or []:
        if isinstance(c, dict):
            out.append(c.get('text') or c.get('content') or '')
    return '\n'.join(x for x in out if isinstance(x, str))


def load(trial):
    ms = json.load(open(os.path.join(trial, 'agent/mini-swe-agent.trajectory.json')))['messages']
    first_user, steps, by_id, cur, prev, t0 = None, [], {}, None, None, None
    for m in ms:
        if not isinstance(m, dict):
            continue
        ex = m.get('extra') or {}
        ts = ex.get('timestamp')
        if ts and t0 is None:
            t0 = ts
        if m.get('role') == 'user' and first_user is None:
            first_user = text_of(m.get('content'))
        if m.get('object') == 'response' or m.get('role') == 'assistant':
            says, thinks, calls = [], [], []
            if m.get('object') == 'response':
                for o in m.get('output') or []:
                    if not isinstance(o, dict):
                        continue
                    if o.get('type') == 'function_call':
                        calls.append((o.get('call_id'), _cmd(o.get('arguments'))))
                    elif o.get('type') == 'message':
                        says.append(text_of(o.get('content')))
                    elif o.get('type') == 'reasoning':
                        thinks.append(text_of(o.get('summary')))
            else:
                says.append(text_of(m.get('content')))
                thinks.append(m.get('reasoning_content') or '')
                calls = [(tc.get('id'), _cmd((tc.get('function') or {}).get('arguments'))) for tc in m.get('tool_calls') or []]
            cur = dict(says='\n'.join(x for x in says if x), thinks='\n'.join(x for x in thinks if x),
                       calls=[dict(cmd=c, rc=None, to=False, out='', secs=None, cid=cid) for cid, c in calls],
                       clock=(ts - t0) if (ts and t0) else None, model_s=(ts - prev) if (ts and prev) else None, ts=ts)
            for (cid, _), c in zip(calls, cur['calls']):
                by_id[cid] = c
            steps.append(cur)
            if ts:
                prev = ts
        elif m.get('type') == 'function_call_output' or m.get('role') == 'tool':
            c = by_id.get(m.get('call_id') or m.get('tool_call_id'))
            if c is None and cur and cur['calls']:
                c = cur['calls'][-1]
            if c is not None:
                ei = ex.get('exception_info') or ''
                c['rc'] = ex.get('returncode')
                c['to'] = c['rc'] == -1 and isinstance(ei, str) and ei.startswith('An error occurred while executing the command')
                o = m.get('output') if m.get('type') == 'function_call_output' else m.get('content')
                c['out'] = o if isinstance(o, str) else json.dumps(o)
                if ts and cur and cur['ts']:
                    c['secs'] = ts - cur['ts']
            if ts:
                prev = max(prev or ts, ts)
        elif ts:
            prev = ts
    return first_user, steps


def clock(x):
    return '  ?  ' if x is None else f'{int(x) // 60:d}m{int(x) % 60:02d}s'


def main():
    a = sys.argv[1:]
    trial = a[0]
    opt = lambda k, d: int(a[a.index(k) + 1]) if k in a else d
    n_out, n_tail, full = opt('--out', 1500), opt('--tail', 700), '--full-cmd' in a
    first_user, steps = load(trial)
    if '--prompt' in a:
        print(clean(first_user))
        return
    lo, hi = 1, len(steps)
    if '--steps' in a:
        lo, hi = (int(x) for x in a[a.index('--steps') + 1].split('-'))
    if '--index' in a:
        for i, s in enumerate(steps, 1):
            to = any(c['to'] for c in s['calls'])
            secs = max([c['secs'] or 0 for c in s['calls']] or [0])
            head = clean(short_cmd(' ; '.join(c['cmd'] for c in s['calls']), False)).replace('\n', ' ⏎ ')[:150]
            mark = 'HELD   ' if head.startswith("cat <<'REB_NOTE_EOF'") else ('APPEND ' if any(c.get('cid') in INJECT for c in s['calls']) else ('TIMEOUT' if to else '       '))
            print(f'{i:3d} {clock(s["clock"]):>8s} tool {secs:5.0f}s {mark} {head}')
        return
    for i, s in enumerate(steps, 1):
        if not (lo <= i <= hi):
            continue
        ms_ = '?' if s['model_s'] is None else f'{s["model_s"]:.0f}s'
        print(f'\n=================== step {i} of {len(steps)} | clock {clock(s["clock"])} | model {ms_}')
        if s['thinks']:
            print('[reasoning summary] ' + clean(s['thinks'])[:1500])
        if s['says']:
            print('[agent says] ' + clean(s['says'])[:2000])
        for c in s['calls']:
            print('$ ' + clean(short_cmd(c['cmd'], full)))
            secs = '?' if c['secs'] is None else f'{c["secs"]:.0f}s'
            print(f'--> rc={c["rc"]} after {secs}' + ('  *** TIMEOUT (harness limit) ***' if c['to'] else ''))
            o = clean(c['out'])
            if len(o) > n_out + n_tail + 50:
                o = o[:n_out] + f'\n... [{len(o) - n_out - n_tail} characters omitted] ...\n' + o[-n_tail:]
            print(o)
            if c.get('cid') in INJECT:
                print('[PLUG-IN APPENDED THIS AFTER THE OUTPUT ABOVE; the model saw it from the next step on]' + clean(INJECT[c['cid']]))


if __name__ == '__main__':
    main()
