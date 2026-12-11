#!/usr/bin/env python3
"""file_notes.py -- per-step delivery of whole-repository file notes (2026-11-23, docs 8.27).

Design (11-23): the first step is the v4 page, unchanged; at every later step a fast model judges whether to
insert something and which pre-written piece. The store is out/reb_file_notes/<task>.json (reb_author_files.py): notes
for every source file of the repository, written before any run.

This module is used by the gateway (tools/reb_plugin_gateway.py, mode `note`) and by the offline replay
(file_notes_replay.py), so what is replayed is what runs.

RULES, written before any replay or run.
  candidates  at a step: the facts of the notes of the source files that the step's command names (reads or edits), files
              in order of appearance, at most MAX_FILES files and MAX_CAND facts
  excluded    a fact already delivered in this run; a fact the step-1 page already holds (the page shows the same
              file:line anchor, or one page bullet names both the note's file and the file the fact cites)
  judge       decision model gpt-6-luna, one score question per candidate (No / Related / Needed), fires at P(Needed) >= THR
  delivery    appended after the command's output, at most MAX_PER_STEP facts per step, each fact once per run, never on
              the submit step; no command is held back; the page is not changed

VARIANT read (2026-11-23, after the first live run). In the first run all 71 delivered facts reached the agent
after it had written its edit of the file (56 at the first-edit step, 15 later), because Needed was defined as "the command
changes the thing the note is about". The read variant keeps the store, candidates, exclusions and delivery and changes only
the judge's levels: Needed = the agent is opening a file it will probably have to change for the task and the note states
something a change must stay consistent with. So the note arrives with the file's content, before the edit. To bound how
much is inserted, a run receives at most MAX_PER_RUN_READ facts. Written before the replay and the run of this variant.
"""
import os, re, json, hashlib, threading
import rc_paths

import pins
import store_hits as sh
import traj_dump as td

NOTES = rc_paths.DATA + '/out/reb_file_notes'
MAX_FILES, MAX_CAND, MAX_PER_STEP, THR = 3, 12, 2, 0.5
LEVELS = [{"label": "No", "description": "The note has nothing to do with what the agent is doing at this step."},
          {"label": "Related", "description": "The note is about a file the command touches, but the step only looks around, or the note would not change what the agent does with this file."},
          {"label": "Needed", "description": "The command changes the thing the note is about, or the agent is clearly about to, and nothing in the steps shown indicates that the agent has taken the note's fact into account. Showing the note now could change the edit or which checks the agent runs."}]
LEVELS_READ = [{"label": "No", "description": "The note has nothing to do with the task or with what the agent is doing at this step."},
               {"label": "Related", "description": "The note is about a file the command touches, but the agent is unlikely to change that file for this task, or the note would not affect how it changes it."},
               {"label": "Needed", "description": "The agent is reading or changing a file that it will probably have to change for this task, and the note states something that a change to this file must stay consistent with. Showing the note now, before or while the agent edits, could change the edit or which checks the agent runs."}]
MAX_PER_RUN_READ = 10
_KB, _LOCK = {}, threading.Lock()


def load(task):
    """{path: [fact dicts]} of one task; read again when the file changes"""
    p = f'{NOTES}/{task}.json'
    try:
        mt = os.path.getmtime(p)
    except OSError:
        return {}
    with _LOCK:
        if _KB.get(task, (None,))[0] != mt:
            _KB[task] = (mt, json.load(open(p)).get('files') or {})
        return _KB[task][1]


def named_files(task, cmd):
    """repository files that the command names, in order of appearance (the resolution rule of pins.edited_files, for any
    command; heredoc bodies that are file content are dropped)"""
    if task not in pins._tasks():
        return []
    files = pins._files(task); fs = set(files); bb = pins._by_base(task)
    text = pins._CONTENT_DOC.sub(lambda m: m.group(0).split('\n', 1)[0], cmd or '')
    out = []
    for m in pins._TOKEN.finditer(text):
        p = m.group(0)
        for pre in ('./', 'a/', 'b/'):
            if p.startswith(pre) and p[len(pre):] in fs:
                p = p[len(pre):]
        hit = None
        if p in fs:
            hit = p
        else:
            cands = bb.get(os.path.basename(p), [])
            if p.startswith('/'):
                c = [f for f in cands if p.endswith('/' + f)]
                hit = max(c, key=len) if c else None
            else:
                q = p[2:] if p.startswith('./') else p
                c = [f for f in cands if f.endswith('/' + q)]
                if len(c) == 1 and ('/' in q or len(q) >= 8):
                    hit = c[0]
        if hit and hit not in out:
            out.append(hit)
    return out


def ref_of(path, f):
    return hashlib.sha1(f'{path}|{f.get("kind")}|{f.get("fact")}'.encode()).hexdigest()[:6]


def page_of(first_user):
    if '## Repository knowledge available' not in (first_user or ''):
        return ''
    return re.split(r'\n## ', first_user.split('## Repository knowledge available', 1)[1], maxsplit=1)[0]


def on_page(page, path, f):
    cited, line = str(f.get('file') or ''), f.get('line')
    if cited and line and f'{cited}:{line}' in page:
        return True
    if cited and cited != path:
        return any(cited in b and path in b for b in page.split('\n') if b.strip().startswith('- '))
    return False


def candidates(task, first_user, cmd, shown):
    """records for the judge at this step: [{id, ref, path, kind, text}]"""
    kb = load(task)
    if not kb or 'COMPLETE_TASK_AND_SUBMIT_FINAL_OUTPUT' in (cmd or ''):
        return []
    page = page_of(first_user)
    out, nfiles = [], 0
    for p in named_files(task, cmd):
        facts = kb.get(p)
        if not facts:
            continue
        nfiles += 1
        for f in facts:
            ref = ref_of(p, f)
            if f'(ref {ref})' in shown or on_page(page, p, f):
                continue
            cited = str(f.get('file') or '')
            anchor = f'{cited}:{f["line"]}' if cited and f.get('line') else cited
            fact = td.clean(str(f.get('fact') or ''))[:300]
            text = fact if (not anchor or anchor in fact) else f'{fact} ({anchor})'
            out.append(dict(id=f'N{len(out) + 1}', ref=ref, path=p, kind=f.get('kind'), cited=cited, text=text))
            if len(out) >= MAX_CAND:
                return out
        if nfiles >= MAX_FILES:
            break
    return out


def judge_input(task_text, steps, i, recs):
    lines = ['A coding agent is working on a task in a software repository. The notes below were written about files of this '
             'repository before the task started. The agent has not seen them. You see the agent at one step, before its command '
             'runs. Each note is about a file that this command names.',
             '', 'TASK (beginning):', '<<<', task_text, '>>>', '', 'PREVIOUS STEPS (oldest first):']
    for j in range(max(0, i - 3), i):
        for c in steps[j]['calls']:
            head = td.clean(sh.strip(c['cmd'])).replace('\n', ' ; ')[:300]
            lines.append(f'[step {j + 1}] {head}  -> ' + ('TIMED OUT (30-second command limit)' if c.get('to') else f'return code {c.get("rc")}'))
    if i == 0:
        lines.append('(none, this is the first step)')
    s = steps[i]
    lines += ['', f'CURRENT STEP {i + 1} (not executed yet):']
    if s.get('thinks'):
        lines.append('reasoning summary: ' + td.clean(s['thinks'])[:800])
    if s.get('says'):
        lines.append('agent says: ' + td.clean(s['says'])[:600])
    lines.append('command:')
    # the command is shown with heredoc bodies here: an edit is judged by what it writes
    lines.append(td.clean('\n'.join(c['cmd'] for c in s['calls']))[:3000])
    lines += ['', 'NOTES:'] + [f'[{r["id"]}] (about {r["path"]}; {r["kind"]}) {r["text"]}' for r in recs]
    return '\n'.join(lines)


def questions(recs, variant='edit'):
    return [{"type": "score", "name": r['id'], "instructions": f'Consider note [{r["id"]}]. Rate whether the agent needs this note right now, at the current step.',
             "levels": LEVELS_READ if variant == 'read' else LEVELS} for r in recs]


def fired(probs, recs, shown='', variant='edit'):
    out = [r for r in recs if (probs.get(r['id']) or {}).get('Needed', 0) >= THR][:MAX_PER_STEP]
    if variant == 'read':
        left = MAX_PER_RUN_READ - shown.count('\n- (ref ')
        out = out[:max(left, 0)]
    return out


def render(recs):
    return ('\n\n[Repository knowledge prepared before this task, about files the command above names]\n'
            + '\n'.join(f'- (ref {r["ref"]}) {r["path"]}: {r["text"]}' for r in recs))
