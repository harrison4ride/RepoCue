#!/usr/bin/env python3
"""file_triggers.py -- deterministic delivery of the structural page bullets, keyed on the file the agent edits
(2026-11-22, docs 8.21; direction 2 of three).

No model decides here. The same function is used by the gateway (tools/reb_plugin_gateway.py, mode `file`) and by the
offline simulation below, so what is simulated is what runs.

RECORDS. The bullets of the page in the agent's own prompt, blocks where / registry / consumers / sibling sets. Each bullet
names files: its HEAD (the path the bullet starts with) and the other paths in its text.

RULE, written before any run. Triggers are evaluated only at an EDIT step (the command writes a file, core_blocks.EDIT_RE).
E = the bullet-named files that this command names. "Untouched" = a file no command of the run has named so far.
  consumers  head C consumes symbols of the files in its text: fires when E holds one of those files and C is untouched
  registry   head H is where new elements are registered: fires when E holds a file in the directory of a file the
             bullet names, or the command creates a file in such a directory, and H is untouched
  where      head W is a landing file: fires at the first edit step of the run when W is untouched
  sibling    head D is a directory or file of a sibling set: fires when E holds a member the bullet names and at least
             one other named member is untouched
Each bullet is delivered at most once per run, at most MAX_PER_STEP bullets per step (page order), never on the submit step.
Delivery is an append after the command's output.

Offline simulation: python3 reb_obtain/file_triggers.py   (existing v4 runs of the 53 unread held-out tasks; outcome-blind:
it reads commands, final patches and the reference patch's file list, never pass or fail)
"""
import os, re, sys, json, collections

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import core_blocks as cb
import store_hits as sh

MAX_PER_STEP = 3
STRUCT = ('where', 'registry', 'consumers', 'families')
CREATE_RE = re.compile(r'(?:cat\s*>|tee\s+(?:-a\s+)?|>\s*)\s*([\w@+./-]+\.\w+)')


def paths(text):
    out = []
    for m in cb.PATH_RE.finditer(text or ''):
        p = cb.norm(m.group(1))
        if p.rsplit('.', 1)[-1].lower() not in cb.SKIP_EXT and not re.fullmatch(r'[\d.]+', p) and p not in out:
            out.append(p)
    return out


def bullet_files(rec):
    """-> (head, other files named in the bullet text)"""
    m = re.match(r'([\w@+./-]+?)(?::\d+(?:-\d+)?)?: ', rec['text'])
    head = cb.norm(m.group(1)) if m else None
    rest = [p for p in paths(rec['text']) if p != head]
    return head, rest


def named(cmd, f):
    """does the command name file f (full path, or a basename of 6+ characters as a whole word)"""
    if not f:
        return False
    b = os.path.basename(f)
    return f in cmd or (len(b) >= 6 and re.search(r'(?<![\w.-])' + re.escape(b) + r'(?![\w-])', cmd) is not None)


def fire(recs, prev_cmds, cur_cmd, already):
    """recs: page records (dicts with id, block, text); prev_cmds: commands of earlier steps; cur_cmd: this step's command;
    already: ids delivered before in this run. Returns the records to deliver at this step."""
    c = sh.strip(cur_cmd)
    if 'COMPLETE_TASK_AND_SUBMIT_FINAL_OUTPUT' in c or not cb.EDIT_RE.search(cur_cmd):
        return []
    hist = '\n'.join(sh.strip(x) for x in prev_cmds)
    touched = lambda f: named(hist, f) or named(c, f)
    first_edit = not any(cb.EDIT_RE.search(x) for x in prev_cmds)
    created_dirs = {os.path.dirname(cb.norm(p)) for p in CREATE_RE.findall(c)}
    out = []
    for r in recs:
        if r['block'] not in STRUCT or r['id'] in already:
            continue
        head, rest = bullet_files(r)
        if not head:
            continue
        E = [f for f in rest if named(c, f)]
        ok = False
        if r['block'] == 'consumers':
            ok = bool(E) and not touched(head)
        elif r['block'] == 'registry':
            dirs = {os.path.dirname(f) for f in rest if os.path.dirname(f)}
            ok = (any(os.path.dirname(f) in dirs for f in E) or bool(created_dirs & dirs)) and not touched(head)
        elif r['block'] == 'where':
            ok = first_edit and not touched(head)
        elif r['block'] == 'families':
            ok = bool(E) and any(not touched(f) for f in rest if f not in E)
        if ok:
            out.append(r)
        if len(out) >= MAX_PER_STEP:
            break
    return out


def simulate():
    import heldout_tally as ht
    import fastjudge_replay as fj
    import traj_dump as td
    tasks = json.load(open(cb.R + '/heldout53_unread_tasks.json'))
    tot = collections.Counter(); per_run = []; steps_at = []
    for seed in (1, 2):
        for t in tasks:
            tr = ht.latest(f'thov4_deepswe_reb_seed{seed}', t)
            first_user, steps = td.load(tr)
            steps = [s for s in steps if s['calls']]
            recs = fj.records(first_user)
            G = cb.gold_src(t)
            ps = __import__('glob').glob(tr + 'artifacts/**/*.patch', recursive=True)
            edited = cb.pfiles(ps[0]) if ps else set()
            already, prev, n = set(), [], 0
            for i, s in enumerate(steps):
                cmd = '\n'.join(c['cmd'] for c in s['calls'])
                for r in fire(recs, prev, cmd, already):
                    already.add(r['id']); n += 1; steps_at.append(i + 1)
                    head, _ = bullet_files(r)
                    gold = any(head == g or g.endswith('/' + head) or head.endswith('/' + g) for g in G)
                    did = any(head == e or e.endswith('/' + head) or head.endswith('/' + e) for e in edited)
                    later = any(named(sh.strip('\n'.join(c['cmd'] for c in x['calls'])), head) for x in steps[i + 1:])
                    tot[(r['block'], 'fired')] += 1
                    tot[(r['block'], 'head in reference patch')] += gold
                    tot[(r['block'], 'head in reference patch, agent did not edit it')] += gold and not did
                    tot[(r['block'], 'head not in reference patch')] += not gold
                    tot[(r['block'], 'agent named the head later anyway')] += later
                prev.append(cmd)
            per_run.append(n)
    print(f'runs {len(per_run)}; deliveries per run mean {sum(per_run) / len(per_run):.2f}; runs with any {sum(1 for x in per_run if x)}; '
          f'step of delivery median {sorted(steps_at)[len(steps_at) // 2] if steps_at else "-"}')
    for b in STRUCT:
        if tot[(b, 'fired')]:
            print(f'  {b:10s} fired {tot[(b, "fired")]:3d} | head in reference patch {tot[(b, "head in reference patch")]:3d}, of which the agent did not edit it '
                  f'{tot[(b, "head in reference patch, agent did not edit it")]:3d} | head not in reference patch {tot[(b, "head not in reference patch")]:3d} | '
                  f'agent named the head later anyway {tot[(b, "agent named the head later anyway")]:3d}')
    f = sum(tot[(b, 'fired')] for b in STRUCT)
    print(f'  all        fired {f} | pointing at a reference-patch file the agent did not edit: '
          f'{sum(tot[(b, "head in reference patch, agent did not edit it")] for b in STRUCT)} | pointing at a file outside the reference patch: {sum(tot[(b, "head not in reference patch")] for b in STRUCT)}')


if __name__ == '__main__':
    sys.argv = [sys.argv[0]]
    simulate()
