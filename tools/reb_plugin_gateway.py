#!/usr/bin/env python3
"""reb_plugin_gateway.py -- host gateway between the agent and the model that delivers pre-built records step by step
(2026-11-21, docs 8.19; both delivery times are tried).

The agent (mini-swe-agent 2.4.2 in the task container, Responses API through litellm) is unchanged. Its base URL points
here instead of at the model endpoint:

    http://172.17.0.1:443/<mode>/t/<task>/v1          mode = after | before | file | pin | note | nread | nhold | nhold2 | nhold3 | nhold3h | nholdo | pass

Both APIs the agents use are handled: /responses (terra, mini-swe-agent 2.4.2) and /chat/completions (DeepSeek, 2.4.5).

For every model reply that holds a command, the gateway asks the fast model (decision model gpt-6-luna, the same call,
prompt, levels and firing rule P(Needed) >= 0.5 as reb_obtain/fastjudge_replay.py) which pre-built record the agent
needs at this step. Records = the bullets of the page in the agent's own prompt other than the run-card block, plus the
template records of out/runcard_probe2_records_v2.json for the task (cold, warm, whole, harness).

  after    the fired records are appended to the output of that command, so the model reads them on its next step.
           The agent's own log keeps the original output; the gateway re-appends the same text on every later request.
  before   the first time a record fires, the command is held back: the reply the agent receives carries a command that
           only prints the records and the held-back command, so the model reads them before anything ran. A record
           that has already been shown once is appended after the output instead (no second hold).
  file     no fast model: the structural page bullets are appended by the deterministic rule of reb_obtain/file_triggers.py
           (keyed on the file the agent edits; each bullet at most once per run).
  pin      no fast model and no holding (2026-11-23, docs 8.26). Decided on the request path from the newest command and
           its output: (a) the command edits an existing source file -> the pin records of that file (reb_obtain/pins.py:
           existing tests, doctests, snapshots and downstream packages that assert on it) are appended after the output,
           each record once per run, at most two files per step; (b) the command hit the per-command limit -> the
           harness record is appended, once per run.
  note     the design of 11-23 (docs 8.27): the page of the first step is untouched; at every step the fast model
           judges the notes of the files the command names (whole-repository store out/reb_file_notes, built in advance
           by reb_obtain/reb_author_files.py) and the fired facts are appended after the command's output. Candidates,
           exclusions (already delivered, already on the page), levels and limits are in reb_obtain/file_notes.py.
  nread    as note, with the judge levels of the read variant: it fires when the agent opens a file it will probably have
           to change, so the note arrives before the edit; at most 10 facts per run (file_notes.py, VARIANT read).
  nhold    the timing of 11-23 (docs 8.30): notes arrive after the agent has read by itself and before it changes
           anything. At the first command of a run that edits an existing source file, the fast model judges the notes of
           the edited files, of the files whose symbols the command uses and the notes that cite the edited files, minus
           what the page holds and what the agent has already displayed. If a fact fires the command is held back once:
           the reply carries a command that prints the facts. On every later request the agent's original command is put
           back in the history, so the model sees its own command answered by the facts. Later first edits of other files
           get their facts appended after the output, nothing is held. Rules and limits: reb_obtain/hold_notes.py.
  nhold3h  nhold3 with the hold only (docs 8.45, 11-27): notes are written and delivered at the first change to a
           source file, by holding that command back once. No later step gets notes and the writers are not called again.
           Reason: of the 110 notes of the nhold3 run the 45 held ones had no wrong or harmful note, the 65 appended ones had 11.
  nholdo   the ceiling run of docs 8.60 (12-08): at the first change to a source file the command is held back once, as
           in nhold3h, and the agent gets every note of out/hold_judge/oracle/oracle_notes.json for its task (the lacking
           facts the readers of docs 8.31 listed, rewritten by gpt-5.6-terra and checked by hand). No writer, no Opus.
  pass     nothing is added (plumbing check and control).

v2 (2026-11-22): chat completions path; mode file; the upstream connection is kept open per (mode, task) and the client's
own headers are forwarded, as on the direct path (v1 opened a new connection per call and the cached share of input tokens
fell from 0.94 to 0.91).

Fixed delivery rules (written before the first run): a record is delivered at most twice per run and never on two steps
in a row; the submit command is never held back; a failure of the fast model or of any plug-in step means the reply is
passed through unchanged. The gateway holds the model key; the container only gets the gateway token.

Usage:  python3 tools/reb_plugin_gateway.py [--port 443] [--upstream URL] [--state DIR]
Log: <state>/gateway.jsonl (one line per request: mode, task, step, upstream status and seconds, usage, judge seconds and
tokens, fired refs, action). No prompt text and no key is written. Injections persist in <state>/inject.jsonl.
REB_FAKE_JUDGE=<kind> makes every record of that kind fire without calling the fast model (tests only).
"""
import argparse, hashlib, hmac, http.client, json, os, re, sys, threading, time, urllib.error, urllib.parse, urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

P = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.argv, ARGV = [sys.argv[0]], sys.argv[1:]
sys.path.insert(0, P + '/reb_obtain')
import rc_paths
import traj_dump as td                      # secret filter and text helpers
import store_hits as sh                     # heredoc stripping
import fastjudge_replay as fj               # records(), task_text(), judge_input(), LEVELS: identical to the offline replay
import file_triggers as ftg                 # deterministic structural triggers (mode file)
import pins as pn                           # pin records and edited-file detection (mode pin)
import runcard_probe2_records as rpr        # HARNESS: the text of the harness record
import file_notes as fnotes                 # whole-repository file notes: candidates, judge input, delivery rule (mode note)
import hold_notes as hn                     # notes at the first edit, held back once (mode nhold)
import hold_notes2 as h2                    # the corrected moment and candidate rules (mode nhold2, docs 8.32)
import opus_judge as oj                     # Opus 5.5 as the decision maker (mode nhold2, docs 8.34)
import kb2_ondemand2 as k2                  # wider index, three terra writers, script candidates, Opus 5.5 chooses (mode nhold3, docs 8.42)
h2.MAX_CAND = 10 ** 6                       # the strong judge sees every linked note

ap = argparse.ArgumentParser()
ap.add_argument('--host', default='172.17.0.1'); ap.add_argument('--port', type=int, default=443)
ap.add_argument('--upstream', default=rc_paths.AZURE_BASE)
ap.add_argument('--state', default=rc_paths.RUNS + '/plugin_gateway')
A = ap.parse_args(ARGV)
os.makedirs(A.state, exist_ok=True)
TOKEN = open(A.state + '/token.txt').read().strip()
_m = re.search(r'api_key:\s*(\S+)', open(rc_paths.CONFIGS + '/luna.yaml').read())
UPKEY = _m.group(1) if _m else ''
DKEY = open(rc_paths.CONFIGS + '/openai_decision.txt').read().strip()
LOCK = threading.Lock()
PROBE_PATH = rc_paths.DATA + '/out/runcard_probe2_records_v2.json'
PROBE = json.load(open(PROBE_PATH))['records']
PROBE_MTIME = [os.path.getmtime(PROBE_PATH)]


def probe_records(task):
    """records of one task; the file is read again when it changes, so new tasks need no restart"""
    global PROBE
    try:
        mt = os.path.getmtime(PROBE_PATH)
        if mt != PROBE_MTIME[0]:
            with LOCK:
                PROBE = json.load(open(PROBE_PATH))['records']; PROBE_MTIME[0] = mt
    except Exception:
        pass
    return PROBE.get(task, [])
FAKE = os.environ.get('REB_FAKE_JUDGE', '')
THR, MAX_PER_RECORD = 0.5, 2
DELIM = 'REB_NOTE_EOF'
INJECT = {}                                  # call_id -> text appended to that call's output on every request
if os.path.exists(A.state + '/inject.jsonl'):
    for _l in open(A.state + '/inject.jsonl'):
        try:
            _d = json.loads(_l); INJECT[_d['call_id']] = _d['text']
        except Exception:
            pass
HELD = {}                                    # call_id -> the arguments of a held-back call as the model wrote them (mode nhold)
if os.path.exists(A.state + '/held.jsonl'):
    for _l in open(A.state + '/held.jsonl'):
        try:
            _d = json.loads(_l); HELD[_d['call_id']] = _d['arguments']
        except Exception:
            pass


def log(row):
    row['ts'] = round(time.time(), 2)
    with LOCK:
        with open(A.state + '/gateway.jsonl', 'a') as f:
            f.write(json.dumps(row) + '\n')


def ref_of(r):
    return r['kind'] if r.get('kind') else hashlib.sha1(r['text'].encode()).hexdigest()[:6]


def records_for(task, first_user):
    orig = fj.records(first_user)
    new = [dict(block='runcard', kind=r['kind'], text=td.clean(r['text'])[:1400]) for r in probe_records(task)]
    out = new + [dict(block=r['block'], kind='', text=r['text']) for r in orig if r['block'] != 'runcard']
    for k, r in enumerate(out):
        r['id'] = f'R{k + 1}'; r['ref'] = ref_of(r)
    return out


def _cmd(a):
    try:
        return json.loads(a or '{}').get('command', '') or ''
    except Exception:
        return a or ''


def _obs(c, o):
    m = re.search(r'"returncode":\s*(-?\d+)', o)
    c['rc'] = int(m.group(1)) if m else None
    c['to'] = c['rc'] == -1 and 'timed out after' in o
    c['out'] = o


def parse_responses(items):
    """Responses API request input -> (first user text, previous steps in fastjudge format)"""
    first_user, steps, by_id, cur, last_was_output = None, [], {}, None, True
    for it in items:
        if not isinstance(it, dict):
            continue
        typ = it.get('type')
        if it.get('role') == 'user' and first_user is None:
            first_user = td.text_of(it.get('content'))
            continue
        if typ in ('reasoning', 'function_call') or (typ == 'message' and it.get('role') == 'assistant'):
            if last_was_output or cur is None:
                cur = dict(calls=[], thinks='', says=''); steps.append(cur)
            last_was_output = False
            if typ == 'function_call':
                c = dict(cmd=_cmd(it.get('arguments')), rc=None, to=False, out='')
                cur['calls'].append(c); by_id[it.get('call_id')] = c
            elif typ == 'reasoning':
                cur['thinks'] += td.text_of(it.get('summary'))
            else:
                cur['says'] += td.text_of(it.get('content'))
        elif typ == 'function_call_output':
            last_was_output = True
            o = it.get('output'); o = o if isinstance(o, str) else json.dumps(o)
            if it.get('call_id') in by_id:
                _obs(by_id[it.get('call_id')], o)
    return first_user or '', [x for x in steps if x['calls']]


def parse_chat(messages):
    """chat completions request messages -> (first user text, previous steps)"""
    first_user, steps, by_id = None, [], {}
    for m in messages:
        if not isinstance(m, dict):
            continue
        role = m.get('role')
        if role == 'user' and first_user is None:
            first_user = td.text_of(m.get('content'))
        elif role == 'assistant' and m.get('tool_calls'):
            cur = dict(calls=[], thinks=m.get('reasoning_content') or '', says=td.text_of(m.get('content')) or '')
            for tc in m['tool_calls']:
                c = dict(cmd=_cmd((tc.get('function') or {}).get('arguments')), rc=None, to=False, out='')
                cur['calls'].append(c); by_id[tc.get('id')] = c
            steps.append(cur)
        elif role == 'tool' and m.get('tool_call_id') in by_id:
            o = m.get('content'); o = o if isinstance(o, str) else td.text_of(o)
            _obs(by_id[m.get('tool_call_id')], o)
    return first_user or '', steps


def judge(inp, recs):
    if FAKE:
        return {r['id']: {'Needed': 0.9 if r.get('kind') == FAKE else 0.0} for r in recs}, 0
    qs = [{"type": "score", "name": r['id'], "instructions": f'Consider record [{r["id"]}]. Rate whether the agent needs this record right now, at the current step.',
           "levels": fj.LEVELS} for r in recs]
    body = json.dumps({"model": "gpt-6-luna", "input": inp, "questions": qs}).encode()
    req = urllib.request.Request('https://api.openai.com/v1/decisions', data=body,
                                 headers={'Content-Type': 'application/json', 'Authorization': 'Bearer ' + DKEY})
    res = json.load(urllib.request.urlopen(req, timeout=10))
    probs = {a['name']: {p['label']: p['probability'] for p in a.get('probabilities', [])} for a in res.get('answers', [])}
    return probs, (res.get('usage') or {}).get('input_tokens', 0)


def decide_q(inp, qs):
    """one decision-model call for prepared questions -> ({name: {label: probability}}, input tokens)"""
    if FAKE:
        return {q['name']: {'Needed': 0.9 if FAKE == 'note' else 0.0} for q in qs}, 0
    body = json.dumps({"model": "gpt-6-luna", "input": inp, "questions": qs}).encode()
    req = urllib.request.Request('https://api.openai.com/v1/decisions', data=body,
                                 headers={'Content-Type': 'application/json', 'Authorization': 'Bearer ' + DKEY})
    res = json.load(urllib.request.urlopen(req, timeout=10))
    return ({a['name']: {p['label']: p['probability'] for p in a.get('probabilities', [])} for a in res.get('answers', [])},
            (res.get('usage') or {}).get('input_tokens', 0))


def note_text(recs):
    return '\n'.join(f'- (ref {r["ref"]}) {r["text"]}' for r in recs)


PIN_MAX_FILES = 2


def pin_request(task, api, items):
    """mode pin, request path. Looks only at the outputs that are new in this request (those after the last model reply);
    appends to them in place and registers the text in INJECT so later requests carry the same text."""
    cmds, outs, last_call = {}, [], -1
    for k, it in enumerate(items):
        if not isinstance(it, dict):
            continue
        if api == 'responses':
            if it.get('type') == 'function_call':
                cmds[it.get('call_id')] = _cmd(it.get('arguments')); last_call = k
            elif it.get('type') == 'function_call_output' and isinstance(it.get('output'), str):
                outs.append((k, it.get('call_id'), it, 'output'))
        else:
            if it.get('role') == 'assistant' and it.get('tool_calls'):
                for tc in it['tool_calls']:
                    cmds[tc.get('id')] = _cmd((tc.get('function') or {}).get('arguments'))
                last_call = k
            elif it.get('role') == 'tool' and isinstance(it.get('content'), str):
                outs.append((k, it.get('tool_call_id'), it, 'content'))
    info = dict(pin_files=[], pin_refs=[], pin_harness=False)
    new = [x for x in outs if x[0] > last_call and x[1] in cmds and x[1] not in INJECT]
    if not new:
        return info
    shown = '\n'.join(x[2][x[3]] for x in outs)        # earlier injections are already re-appended, so refs given before are in here
    for _, cid, it, key in new:
        cmd, out, parts = cmds[cid], it[key], []
        if 'COMPLETE_TASK_AND_SUBMIT_FINAL_OUTPUT' in cmd:
            continue
        for f in pn.edited_files(task, cmd):
            if len(info['pin_files']) >= PIN_MAX_FILES:
                break
            recs = []
            for r in pn.pins_for(task, f, cmd):
                # doctest and collection records are per file; snapshot and downstream texts are shared by sibling files
                ref = hashlib.sha1((r['kind'] + '|' + (f if r['kind'] in ('doctest', 'collection') else r['text'])).encode()).hexdigest()[:6]
                if f'(ref {ref})' not in shown and ref not in info['pin_refs']:
                    recs.append((ref, td.clean(r['text'])))
            if recs:
                parts.append(f'[Repository knowledge prepared before this task: existing checks that cover {f}, which the command above edits]\n'
                             + '\n'.join(f'- (ref {ref}) {text}' for ref, text in recs))
                info['pin_files'].append(f); info['pin_refs'] += [ref for ref, _ in recs]
        m = re.search(r'"returncode":\s*(-?\d+)', out)
        if m and m.group(1) == '-1' and 'timed out after' in out and '(ref harness)' not in shown and not info['pin_harness']:
            parts.append('[Repository knowledge prepared before this task, about the limit that ended the command above]\n- (ref harness) ' + rpr.HARNESS)
            info['pin_harness'] = True
        if parts:
            text = '\n\n' + '\n\n'.join(parts)
            with LOCK:
                INJECT[cid] = text
                with open(A.state + '/inject.jsonl', 'a') as fh:
                    fh.write(json.dumps(dict(call_id=cid, text=text, task=task, mode='pin')) + '\n')
            it[key] += text
    return info


K3_MARK = '- (note) '
ORACLE_PATH = rc_paths.DATA + '/out/hold_judge/oracle/oracle_notes.json'
_ORACLE = [None, None]


def oracle_notes(task):
    """the checked notes of a task (mode nholdo); the file is read again when it changes"""
    mt = os.path.getmtime(ORACLE_PATH)
    if _ORACLE[0] != mt:
        with LOCK:
            _ORACLE[1] = json.load(open(ORACLE_PATH)); _ORACLE[0] = mt
    return (_ORACLE[1].get(task) or {}).get('notes') or []


KO_HOLD = (hn.HOLD_MARK + '\nIt was held back once, before your first change to a source file, so that you can read the notes below. '
           'It was not rejected and nothing is wrong with its size or content.\n'
           'Notes on this repository at its starting state (existing code, tests, configuration, and how commands behave in this environment):\n%s'
           '\nNo part of the command ran and no file was written, inside or outside the repository. If the notes do not affect your change, '
           'issue the same complete command again and it will run as given. No later command will be held back.')
K3_HOLD = (hn.HOLD_MARK + '\nIt was held back once, before your first change to a source file, so that you can read the notes below. '
           'It was not rejected and nothing is wrong with its size or content.\n'
           'Notes on existing code and tests that this change touches or uses, read from the repository at its starting state:\n%s'
           '\nNo part of the command ran and no file was written, inside or outside the repository. If the notes do not affect your change, '
           'issue the same complete command again and it will run as given. No later command will be held back.')


def plugin(mode, task, first_user, prev, cur, calls, set_cmd, call_id):
    """calls: the reply's tool calls; set_cmd(call, command) rewrites one; call_id(call) gives its id.
    May rewrite the reply in place (before) or register an injection (after, file)."""
    info = dict(action='none', fired=[], judge_s=0.0, judge_tokens=0)
    if mode in ('pass', 'pin') or not calls:
        return info
    if mode == 'nholdo':                                        # docs 8.60: every known fact, at the first change to a source file
        info['step'] = len(prev) + 1
        V = prev + [cur]
        s = h2.state(task, V, len(prev))
        original = s['cmd']
        raw = '\n'.join(c.get('out') or '' for x in prev for c in x['calls'])
        first, held = not s['handled'], hn.HOLD_MARK in raw
        info.update(first_edit=first, edit_new=(s['old'] + s['created'])[:4], created=len(s['created']))
        if hn.SUBMIT in original or not (s['old'] or s['created']) or not first or held or DELIM in original:
            return info
        notes = oracle_notes(task)
        if not notes:
            return info
        bullets = '\n'.join(K3_MARK + f"{n['fact']} ({n['where']})" for n in notes)
        rows = []
        for k, c in enumerate(calls):
            cid = call_id(c)
            args = c.get('arguments') if 'arguments' in c else (c.get('function') or {}).get('arguments')
            rows.append(dict(call_id=cid, arguments=args, task=task))
            body = KO_HOLD % bullets if k == 0 else '[Held back together with the first command of this step; see its output]'
            set_cmd(c, f"cat <<'{DELIM}'\n{body}\n{DELIM}")
        with LOCK:
            with open(A.state + '/held.jsonl', 'a') as f:
                for r in rows:
                    HELD[r['call_id']] = r['arguments']; f.write(json.dumps(r) + '\n')
            with open(A.state + '/oracle_shown.jsonl', 'a') as f:
                f.write(json.dumps(dict(ts=round(time.time(), 2), task=task, step=len(prev) + 1, n=len(notes))) + '\n')
        info.update(action='block', fired=[f'O{k + 1}' for k in range(len(notes))])
        return info
    if mode in ('nhold3', 'nhold3h'):                           # docs 8.42: the notes are written at the decision point
        info['step'] = len(prev) + 1
        V = prev + [cur]
        s = h2.state(task, V, len(prev))
        original = s['cmd']
        raw = '\n'.join(c.get('out') or '' for x in prev for c in x['calls'])
        first, held, given = not s['handled'], hn.HOLD_MARK in raw, raw.count(K3_MARK)
        info.update(first_edit=first, edit_new=(s['old'] + s['created'])[:4], created=len(s['created']))
        if hn.SUBMIT in original or not (s['old'] or s['created']) or given >= h2.RUN_MAX:
            return info
        hold = first and not held
        if mode == 'nhold3h' and not (hold and DELIM not in original):   # hold only: later decision points get nothing, no writer is called
            return info
        pkt, recs, _ = k2.packet2(task, first_user, V, len(prev), f'{task}__step{len(prev) + 1}')
        info['n_cand'] = len(recs)
        if FAKE:
            row = dict(notes=[dict(fact='fake note', where='x:1', conflict='none', role='calls')], scripts=[], delivered=['T1'], writers={}, classifier=dict(secs=0.0, tokens=0, cost=0.0, error=None))
        else:
            row = k2.decide(task, pkt, recs, budget_s=150)
        wm = list(row['writers'].values())
        info.update(judge_s=round(max([m['secs'] for m in wm] or [0]) + row['classifier']['secs'], 1), opus_tokens=row['classifier']['tokens'], opus_cost=round(row['classifier']['cost'], 4),
                    judge_error=row['classifier']['error'], writer_cost=round(sum(m['cost'] for m in wm), 4), writer_errors=[m['error'] for m in wm if m['error']],
                    n_notes=len(row['notes']), n_script=len(row['scripts']))
        if wm:                                                  # the writers' Azure spend, in the form the budget guard reads
            log(dict(mode='nhold3w', task=task, model='gpt-5.6-terra', status=200, step=len(prev) + 1,
                     usage=dict(input=sum(m['inp'] + m['cached'] for m in wm), output=sum(m['out'] for m in wm), cached=sum(m['cached'] for m in wm))))
        lines = k2.chosen(row)[:max(0, min(3, h2.RUN_MAX - given))]
        ts = round(time.time(), 2)
        with LOCK:
            os.makedirs(A.state + '/pkt3', exist_ok=True)
            open(f'{A.state}/pkt3/{task}__step{len(prev) + 1}__{int(ts)}.md', 'w').write(pkt)
            with open(A.state + '/ondemand3.jsonl', 'a') as f:
                f.write(json.dumps(dict(ts=ts, task=task, step=len(prev) + 1, hold=hold, n_index=len(recs), shown=lines, **row)) + '\n')
        if not lines:
            return info
        info['fired'] = row['delivered'][:len(lines)]
        bullets = '\n'.join(K3_MARK + x[2:] for x in lines)
        if hold and DELIM not in original:
            rows = []
            for k, c in enumerate(calls):
                cid = call_id(c)
                args = c.get('arguments') if 'arguments' in c else (c.get('function') or {}).get('arguments')
                rows.append(dict(call_id=cid, arguments=args, task=task))
                body = K3_HOLD % bullets if k == 0 else '[Held back together with the first command of this step; see its output]'
                set_cmd(c, f"cat <<'{DELIM}'\n{body}\n{DELIM}")
            with LOCK:
                with open(A.state + '/held.jsonl', 'a') as f:
                    for r in rows:
                        HELD[r['call_id']] = r['arguments']; f.write(json.dumps(r) + '\n')
            info['action'] = 'block'
            return info
        text = '\n\n[Notes on existing code and tests that the command above touches or uses, read from the repository at its starting state]\n' + bullets
        cid = call_id(calls[0])
        with LOCK:
            INJECT[cid] = text
            with open(A.state + '/inject.jsonl', 'a') as f:
                f.write(json.dumps(dict(call_id=cid, text=text, task=task, mode=mode)) + '\n')
        info['action'] = 'append'
        return info
    if mode in ('nhold', 'nhold2'):
        info['step'] = len(prev) + 1
        original = '\n'.join(c['cmd'] for c in cur['calls'])
        if mode == 'nhold':
            recs, st = hn.candidates(task, first_user, original, prev)
            info.update(n_cand=len(recs), first_edit=st['first'], edit_new=st['new'][:4], pool=st['pool'], x_page=st['x_page'], x_shown=st['x_shown'])
            if not recs:
                return info
            t0 = time.time(); probs, tokens = {}, 0
            for k in range(0, len(recs), hn.PER_CALL):
                part = recs[k:k + hn.PER_CALL]
                pr, tk = decide_q(hn.judge_input(fj.task_text(first_user), prev + [cur], len(prev), part), hn.questions(part))
                probs.update(pr); tokens += tk
            info['judge_s'] = round(time.time() - t0, 2); info['judge_tokens'] = tokens
            hit, hold = hn.fired(probs, recs, st)
        else:                                                   # corrected rules, Opus 5.5 decides (docs 8.34)
            V = prev + [cur]
            recs, st = h2.candidates(task, first_user, V, len(prev))
            info.update(n_cand=len(recs), first_edit=st['first'], edit_new=(st['new'] + st['created'])[:4], created=len(st['created']), pool=st['pool'])
            if not recs:
                return info
            hold = st['first'] and not st['held']
            if FAKE:
                picks, meta = [dict(ref=recs[0]['ref'], why='fake judge')], dict(secs=0.0, tokens=0, out_tokens=0, cost=0.0, error=None)
            else:
                picks, meta = oj.decide(h2.packet_text(task, first_user, V, len(prev), recs, st, f'{task}__step{len(prev) + 1}'))
            info.update(judge_s=meta['secs'], opus_tokens=meta['tokens'], opus_out=meta['out_tokens'], opus_cost=round(meta['cost'], 4), judge_error=meta['error'])
            by = {r['ref']: r for r in recs}
            lim = max(0, min(h2.HOLD_MAX if hold else h2.APPEND_MAX, h2.RUN_MAX - st['delivered']))
            hit = [by[x['ref']] for x in picks if x['ref'] in by][:lim]
            with LOCK:
                with open(A.state + '/opus_judge.jsonl', 'a') as f:
                    f.write(json.dumps(dict(ts=round(time.time(), 2), task=task, step=len(prev) + 1, hold=hold, n_cand=len(recs), picks=picks,
                                            delivered=[r['ref'] for r in hit], meta=meta)) + '\n')
        if not hit:
            return info
        info['fired'] = [r['ref'] for r in hit]; info['fired_cls'] = [r['cls'] for r in hit]; info['note_files'] = sorted({r['path'] for r in hit})
        if hold and DELIM not in original:
            rows = []
            for k, c in enumerate(calls):
                cid = call_id(c)
                args = c.get('arguments') if 'arguments' in c else (c.get('function') or {}).get('arguments')
                rows.append(dict(call_id=cid, arguments=args, task=task))
                body = hn.render_hold(hit) if k == 0 else '[Held back together with the first command of this step; see its output]'
                set_cmd(c, f"cat <<'{DELIM}'\n{body}\n{DELIM}")
            with LOCK:
                with open(A.state + '/held.jsonl', 'a') as f:
                    for r in rows:
                        HELD[r['call_id']] = r['arguments']; f.write(json.dumps(r) + '\n')
            info['action'] = 'block'
            return info
        text = hn.render_append(hit)
        cid = call_id(calls[0])
        with LOCK:
            INJECT[cid] = text
            with open(A.state + '/inject.jsonl', 'a') as f:
                f.write(json.dumps(dict(call_id=cid, text=text, task=task, mode=mode)) + '\n')
        info['action'] = 'append'
        return info
    if mode in ('note', 'nread'):
        variant = 'read' if mode == 'nread' else 'edit'
        info['step'] = len(prev) + 1
        original = '\n'.join(c['cmd'] for c in cur['calls'])
        shown = '\n'.join(c['out'] for x in prev for c in x['calls'])
        recs = fnotes.candidates(task, first_user, original, shown)
        info['n_cand'] = len(recs)
        if not recs:
            return info
        t0 = time.time()
        probs, tokens = decide_q(fnotes.judge_input(fj.task_text(first_user), prev + [cur], len(prev), recs), fnotes.questions(recs, variant))
        info['judge_s'] = round(time.time() - t0, 2); info['judge_tokens'] = tokens
        fired = fnotes.fired(probs, recs, shown, variant)
        if not fired:
            return info
        text = fnotes.render(fired)
        cid = call_id(calls[0])
        with LOCK:
            INJECT[cid] = text
            with open(A.state + '/inject.jsonl', 'a') as f:
                f.write(json.dumps(dict(call_id=cid, text=text, task=task, mode=mode)) + '\n')
        info['action'] = 'append'; info['fired'] = [r['ref'] for r in fired]; info['note_files'] = sorted({r['path'] for r in fired})
        return info
    recs = records_for(task, first_user)
    if not recs:
        info['action'] = 'no-records'
        return info
    info['step'] = len(prev) + 1
    original = '\n'.join(c['cmd'] for c in cur['calls'])
    if 'COMPLETE_TASK_AND_SUBMIT_FINAL_OUTPUT' in original:
        return info
    shown = '\n'.join(c['out'] for x in prev for c in x['calls'])
    last = '\n'.join(c['out'] for c in (prev[-1]['calls'] if prev else []))
    count = lambda r: shown.count(f'(ref {r["ref"]})')
    if mode == 'file':
        already = {r['id'] for r in recs if count(r) > 0}
        fired = ftg.fire(recs, ['\n'.join(c['cmd'] for c in x['calls']) for x in prev], original, already)
        if not fired:
            return info
        fresh = []
    else:
        t0 = time.time()
        probs, tokens = judge(fj.judge_input(fj.task_text(first_user), prev + [cur], len(prev), recs), recs)
        info['judge_s'] = round(time.time() - t0, 2); info['judge_tokens'] = tokens
        fired = [r for r in recs if (probs.get(r['id']) or {}).get('Needed', 0) >= THR]
        if not fired:
            return info
        fired = [r for r in fired if count(r) < MAX_PER_RECORD and f'(ref {r["ref"]})' not in last]
        if not fired:
            info['action'] = 'deduped'
            return info
        fresh = [r for r in fired if count(r) == 0]
    info['fired'] = [r['ref'] for r in fired]
    if mode == 'before' and fresh and DELIM not in original:
        note = ('[This command was held back and has not run]\n'
                'Repository knowledge prepared before this task applies to it:\n' + note_text(fresh) + '\n'
                'The held-back command was:\n' + original + '\n'
                'Issue the command you want to run next; it will be executed as given.')
        for k, c in enumerate(calls):
            body = note if k == 0 else '[Held back together with the first command of this step; see its output]'
            set_cmd(c, f"cat <<'{DELIM}'\n{body}\n{DELIM}")
        info['action'] = 'block'
        info['fired'] = [r['ref'] for r in fresh]
        return info
    text = '\n\n[Repository knowledge prepared before this task, relevant to the command above]\n' + note_text(fired)
    cid = call_id(calls[0])
    with LOCK:
        INJECT[cid] = text
        with open(A.state + '/inject.jsonl', 'a') as f:
            f.write(json.dumps(dict(call_id=cid, text=text, task=task, mode=mode)) + '\n')
    info['action'] = 'append'
    return info


# ---- upstream: one kept-open connection per (mode, task), as the agent's own client keeps one per run
_UP = urllib.parse.urlsplit(A.upstream)
_CONN = {}
SKIP_HDR = {'host', 'authorization', 'api-key', 'content-length', 'connection', 'accept-encoding', 'transfer-encoding',
            'proxy-authorization', 'proxy-connection', 'keep-alive', 'te', 'upgrade'}


def upstream(key, path, body, client_headers):
    with LOCK:
        ent = _CONN.setdefault(key, dict(lock=threading.Lock(), conn=None))
    hdr = {k: v for k, v in client_headers.items() if k.lower() not in SKIP_HDR}
    hdr.update({'Content-Type': 'application/json', 'Authorization': 'Bearer ' + UPKEY, 'Accept-Encoding': 'identity', 'Content-Length': str(len(body))})
    with ent['lock']:
        for attempt in (0, 1):
            try:
                if ent['conn'] is None:
                    cls = http.client.HTTPSConnection if _UP.scheme == 'https' else http.client.HTTPConnection
                    ent['conn'] = cls(_UP.netloc, timeout=1200)
                ent['conn'].request('POST', _UP.path.rstrip('/') + path, body=body, headers=hdr)
                r = ent['conn'].getresponse()
                return r.status, r.read()
            except Exception:
                try:
                    ent['conn'].close()
                except Exception:
                    pass
                ent['conn'] = None
                if attempt == 1:
                    raise


class H(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'

    def log_message(self, *a):
        pass

    def send(self, code, body, ctype='application/json'):
        body = body if isinstance(body, bytes) else body.encode()
        self.send_response(code); self.send_header('Content-Type', ctype); self.send_header('Content-Length', str(len(body)))
        self.send_header('Connection', 'close'); self.end_headers(); self.wfile.write(body)

    def authed(self):
        got = (self.headers.get('Authorization') or '').removeprefix('Bearer ').strip() or (self.headers.get('api-key') or '').strip()
        return hmac.compare_digest(got.encode(), TOKEN.encode())

    def do_GET(self):
        if self.path == '/health':
            return self.send(200, 'ok', 'text/plain')
        if not self.authed():
            return self.send(401, '{"error":{"message":"unauthorized"}}')
        if self.path.split('?')[0].endswith('/models'):
            return self.send(200, json.dumps({"object": "list", "data": [{"id": "gpt-5.6-terra", "object": "model"}]}))
        self.send(404, '{"error":{"message":"not found"}}')

    def do_POST(self):
        m = re.match(r'^/(after|before|file|pin|note|nread|nholdo|nhold3h|nhold3|nhold2|nhold|pass)/t/([\w.+-]+)/v1/(responses|chat/completions)(\?.*)?$', self.path)
        if not m:
            return self.send(404, '{"error":{"message":"not found"}}')
        if not self.authed():
            return self.send(401, '{"error":{"message":"unauthorized"}}')
        mode, task, api = m.group(1), m.group(2), ('chat' if m.group(3).startswith('chat') else 'responses')
        raw = self.rfile.read(int(self.headers.get('Content-Length') or 0))
        row = dict(mode=mode, task=task, api=api)
        try:
            req = json.loads(raw)
            row['model'] = req.get('model')
            n_inj = 0
            if api == 'responses':
                items = req.get('input') if isinstance(req.get('input'), list) else []
                for it in items:                      # re-append what earlier steps were given
                    if isinstance(it, dict) and it.get('type') == 'function_call_output' and it.get('call_id') in INJECT and isinstance(it.get('output'), str):
                        it['output'] += INJECT[it['call_id']]; n_inj += 1
                    elif isinstance(it, dict) and it.get('type') == 'function_call' and it.get('call_id') in HELD:
                        it['arguments'] = HELD[it['call_id']]; n_inj += 1      # a held-back call is shown as the model wrote it
            else:
                items = req.get('messages') if isinstance(req.get('messages'), list) else []
                for it in items:
                    if isinstance(it, dict) and it.get('role') == 'tool' and it.get('tool_call_id') in INJECT and isinstance(it.get('content'), str):
                        it['content'] += INJECT[it['tool_call_id']]; n_inj += 1
                    elif isinstance(it, dict) and it.get('role') == 'assistant':
                        for tc in it.get('tool_calls') or []:
                            if isinstance(tc, dict) and tc.get('id') in HELD and isinstance(tc.get('function'), dict):
                                tc['function']['arguments'] = HELD[tc['id']]; n_inj += 1
            row['n_items'] = len(items); row['n_injected'] = n_inj
            if mode == 'pin':
                try:
                    pinfo = pin_request(task, api, items)
                    row.update(pinfo)
                    n_inj += len(pinfo['pin_files']) + pinfo['pin_harness']
                except Exception as e:
                    row['pin_error'] = type(e).__name__
            out_raw = json.dumps(req).encode() if n_inj else raw
        except Exception as e:
            req, items, out_raw = None, [], raw
            row['parse_error'] = type(e).__name__
        t0 = time.time()
        try:
            code, body = upstream((mode, task), '/' + m.group(3) + (m.group(4) or ''), out_raw, self.headers)
        except Exception as e:
            row.update(status=502, upstream_s=round(time.time() - t0, 1), error=type(e).__name__); log(row)
            return self.send(502, '{"error":{"message":"gateway: upstream call failed","type":"gateway"}}')
        row.update(status=code, upstream_s=round(time.time() - t0, 1))
        if code == 200 and req is not None:
            try:
                resp = json.loads(body)
                u = resp.get('usage') or {}
                if api == 'responses':
                    row['usage'] = dict(input=u.get('input_tokens'), output=u.get('output_tokens'),
                                        cached=(u.get('input_tokens_details') or {}).get('cached_tokens'))
                    first_user, prev = parse_responses(items)
                    out = resp.get('output') or []
                    calls = [o for o in out if isinstance(o, dict) and o.get('type') == 'function_call']
                    cur = dict(calls=[dict(cmd=_cmd(c.get('arguments')), rc=None, to=False) for c in calls],
                               thinks=''.join(td.text_of(o.get('summary')) for o in out if isinstance(o, dict) and o.get('type') == 'reasoning'),
                               says=''.join(td.text_of(o.get('content')) for o in out if isinstance(o, dict) and o.get('type') == 'message'))
                    set_cmd = lambda c, command: c.__setitem__('arguments', json.dumps({'command': command}))
                    call_id = lambda c: c.get('call_id')
                else:
                    row['usage'] = dict(input=u.get('prompt_tokens'), output=u.get('completion_tokens'),
                                        cached=(u.get('prompt_tokens_details') or {}).get('cached_tokens'))
                    first_user, prev = parse_chat(items)
                    msg = ((resp.get('choices') or [{}])[0].get('message')) or {}
                    calls = [tc for tc in (msg.get('tool_calls') or []) if isinstance(tc, dict)]
                    cur = dict(calls=[dict(cmd=_cmd((tc.get('function') or {}).get('arguments')), rc=None, to=False) for tc in calls],
                               thinks=msg.get('reasoning_content') or '', says=td.text_of(msg.get('content')) or '')
                    set_cmd = lambda c, command: c['function'].__setitem__('arguments', json.dumps({'command': command}))
                    call_id = lambda c: c.get('id')
                info = plugin(mode, task, first_user, prev, cur, calls, set_cmd, call_id)
                row.update(info)
                if info['action'] == 'block':
                    body = json.dumps(resp).encode()
            except Exception as e:
                row['plugin_error'] = type(e).__name__
        log(row)
        self.send(code, body)


if __name__ == '__main__':
    ThreadingHTTPServer.request_queue_size = 128
    srv = ThreadingHTTPServer((A.host, A.port), H)
    srv.daemon_threads = True
    open(A.state + '/gateway.pid', 'w').write(str(os.getpid()))
    print(f'reb plugin gateway v9 on http://{A.host}:{A.port} -> {A.upstream} (injections loaded: {len(INJECT)}, fake judge: {FAKE or "off"})', flush=True)
    srv.serve_forever()
