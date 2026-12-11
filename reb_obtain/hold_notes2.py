#!/usr/bin/env python3
"""hold_notes2.py -- the hold version with the four implementation faults of docs 8.31 corrected (2026-11-24).

The implementation was suspected (11-24) of causing the unneeded deliveries of hold_notes.py; the check (docs 8.31,
second supplement) confirmed four faults. This module changes exactly those four and keeps the rest (store, links,
threshold, delivery limits, hold text).

  1 moment     hold_notes: a command that matches an edit pattern counts every repository file it names, so files it only
               reads were "edited"; edits made by running a script file were missed; new files did not count.
               here: only write operations count (sed -i, redirects, file-content heredocs, patch bodies, interpreter
               bodies that write); a script written earlier and run now is read for what it writes; creating a new
               non-test source file is a first change too.
  2 candidates hold_notes: a fact was dropped when its cited line's text occurred anywhere on the agent's screen, or when
               the step-1 page named the same files; at most 24 went to the decision model.
               here: nothing is dropped for these reasons. Each candidate carries two marks instead (cited code on screen:
               the cited line and most of its neighbours were displayed; page cites the same line). At most MAX_CAND.
  3 input      hold_notes: first 1,200 characters of the task, first 4,000 of the command, and the sentence "the agent has
               not displayed the code lines they cite".
               here: the whole task statement and the whole command, and the two marks per note.
  4 asking     hold_notes: 12 notes per call. here: PER_CALL notes per call (set after the offline check).
The level texts are tightened to what the readers of 8.31 counted as needed: the command conflicts with the note or leaves
out what the note shows is required.
"""
import os, re, sys, json, collections

ARGV = sys.argv[1:]
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pins
import file_notes as fn
import store_hits as sh
import traj_dump as td
import hold_notes as hn

MAX_CAND, PER_CALL, HOLD_MAX, APPEND_MAX, RUN_MAX, THR = 60, 1, 4, 2, 10, 0.5
LEVELS = [{"label": "No", "description": "The note has nothing to do with the task or with the change this command makes."},
          {"label": "Related", "description": "The note is about code the change touches or uses, but the command as written already agrees with it, or the agent has had that code on screen and its command does not go against it, or the note would not change what the agent edits or which checks it runs."},
          {"label": "Needed", "description": "The note states how existing code, an existing test, a registry or a convention behaves, and the command as written goes against it or leaves out something the note shows is required. Showing the note before the change runs would make the agent change this edit or run a check it would otherwise skip."}]

# ---------------------------------------------------------------------------------------------- 1 the moment
_HEREDOC = re.compile(r'<<-?\s*[\'"]?(\w+)[\'"]?')
_INTERP = re.compile(r'(?:^|[\s;&|(])(python3?|node|ruby|perl|deno|bun|bash|sh|tsx|ts-node)\b')
_WRITE_CALL = re.compile(r'write_text\(|\.write\(|open\([^)]*[\'"][wa]\+?b?[\'"]|writeFileSync|writeFile\(|fs\.write|File\.write|os\.WriteFile|ioutil\.WriteFile|>\s*[\w./-]+')
_PATCH = re.compile(r'apply_patch|\bgit\s+apply\b|\bpatch\s+-p\d')
_INPLACE = re.compile(r'\b(?:sed|perl)\s+(?:-[\w.]+\s+|\'[^\']*\'\s+|"[^"]*"\s+)*-\w*i')
_REDIR = re.compile(r'(?<![0-9&>])>>?\s*([\w@+~./-]+)')
_TEE = re.compile(r'\btee\s+(?:-a\s+)?([\w@+~./-]+)')
_CPMV = re.compile(r'\b(?:cp|mv)\s+(?:-\w+\s+)*\S+\s+([\w@+~./-]+)\s*$')
_RUN = re.compile(r'(?:^|[\s;&|(])(?:python3?|node|ruby|perl|deno\s+run|bun|bash|sh|tsx|ts-node)\s+(?:-\w+\s+)*([\w@+~./-]+)')
_DIFFHDR = re.compile(r'(?m)^(?:\+\+\+ (?:b/)?|\*\*\* (?:Update|Add) File: |diff --git a/\S+ b/)([\w@+~./-]+)')


def _segments(cmd):
    """[(line, heredoc body or None)]: the command cut at newlines, with each heredoc body attached to its line"""
    lines, out, i = (cmd or '').split('\n'), [], 0
    while i < len(lines):
        l = lines[i]; m = _HEREDOC.search(l)
        if m:
            j = i + 1
            while j < len(lines) and lines[j].strip() != m.group(1):
                j += 1
            out.append((l, '\n'.join(lines[i + 1:j]))); i = j + 1
        else:
            out.append((l, None)); i += 1
    return out


def _split(line):
    """a shell line cut at ; && || outside quotes"""
    out, cur, q, i = [], '', None, 0
    while i < len(line):
        ch = line[i]
        if q:
            cur += ch
            if ch == q:
                q = None
        elif ch in '\'"':
            q = ch; cur += ch
        elif ch == ';' or line[i:i + 2] in ('&&', '||'):
            out.append(cur); cur = ''
            i += 1 if ch == ';' else 2
            continue
        else:
            cur += ch
        i += 1
    return out + [cur]


def _resolve(task, p, fs, bb):
    """a path token -> the repository file it names, or None"""
    for pre in ('./', 'a/', 'b/'):
        if p.startswith(pre) and p[len(pre):] in fs:
            return p[len(pre):]
    if p in fs:
        return p
    c = bb.get(os.path.basename(p), [])
    if p.startswith('/'):
        c = [f for f in c if p.endswith('/' + f)]
        return max(c, key=len) if c else None
    q = p[2:] if p.startswith('./') else p
    c = [f for f in c if f.endswith('/' + q)]
    return c[0] if len(c) == 1 and ('/' in q or len(q) >= 8) else None


def _src(f):
    return f.endswith(pins.SRC_EXT) and not pins.is_test(f)


def writes(task, cmd, scripts=None):
    """(existing source files the command writes, new source files it creates), in order of appearance.
    scripts: {path outside the repository: body} of files written by earlier commands; updated in place."""
    scripts = scripts if scripts is not None else {}
    if task not in pins._tasks():
        return [], []
    fs = set(pins._files(task)); bb = pins._by_base(task)
    old, new = [], []

    def hit(tok, create_ok):
        tok = tok.strip('\'"`,;()')
        f = _resolve(task, tok, fs, bb)
        if f:
            if _src(f) and f not in old:
                old.append(f)
            return
        if not create_ok:
            return
        t = re.sub(r'^(?:\./|/testbed/|/app/|/workspace/|/repo/)', '', tok)
        if not t.startswith(('/', '-', '$', '~', '..')) and _src(t) and t not in new:
            new.append(t)

    def code(body):
        if body and _WRITE_CALL.search(body):
            for m in pins._TOKEN.finditer(body):
                hit(m.group(0), False)

    for line, body in _segments(cmd):
        targets = [m.group(1) for m in _REDIR.finditer(line)] + [m.group(1) for m in _TEE.finditer(line)]
        targets = [t for t in targets if not t.startswith(('/dev/', '&'))]
        if body is not None:
            if _PATCH.search(line):
                for m in _DIFFHDR.finditer(body):
                    hit(m.group(1), True)
            elif targets and re.search(r'\b(?:cat|tee)\b', line):
                for t in targets:
                    if _resolve(task, t, fs, bb) is None and (t.startswith('/tmp') or not _src(re.sub(r'^\./', '', t))):
                        scripts[t] = body                       # a scratch file: remember what it holds
                    hit(t, True)
            elif _INTERP.search(line):
                code(body)
                for t in targets:
                    hit(t, True)
            continue
        for seg in _split(line):                               # one simple command at a time, so a read next to a write is not counted
            if _PATCH.search(seg):
                continue                                        # patch read from a file: not seen here
            if _INPLACE.search(seg):
                for m in pins._TOKEN.finditer(seg):
                    hit(m.group(0), False)
            for m in list(_REDIR.finditer(seg)) + list(_TEE.finditer(seg)):
                if not m.group(1).startswith(('/dev/', '&')):
                    hit(m.group(1), True)
            m = _CPMV.search(seg)
            if m:
                hit(m.group(1), True)
            for m in _RUN.finditer(seg):
                if m.group(1) in scripts:
                    code(scripts[m.group(1)])
    return old, [f for f in new if f not in old]


# ---------------------------------------------------------------------------------------------- 2 candidates
def on_screen(task, shown_n, cited, line):
    """the cited line and at least 60% of its neighbours (8 lines each way, 12 or more characters) were displayed"""
    if not cited or not isinstance(line, int):
        return False
    ls = pins._show(task, cited).splitlines()
    if not 1 <= line <= len(ls):
        return False
    if not hn.displayed(task, shown_n, cited, line):
        return False
    near = [hn.norm(x) for x in ls[max(0, line - 9):line + 8]]
    near = [x for x in near if len(x) >= 12]
    return bool(near) and sum(1 for x in near if x in shown_n) >= 0.6 * len(near)


def state(task, V, i):
    """what the run has changed before step i and what step i changes for the first time"""
    scripts, handled = {}, set()
    for s in V[:i]:
        o, n = writes(task, '\n'.join(c['cmd'] for c in s['calls']), scripts)
        handled.update(o); handled.update(n)
    cmd = '\n'.join(c['cmd'] for c in V[i]['calls'])
    ran = '\n'.join(scripts[m.group(1)] for m in _RUN.finditer(cmd) if m.group(1) in scripts)
    o, n = writes(task, cmd, scripts)
    return dict(cmd=cmd, text=cmd + '\n' + ran, old=[f for f in o if f not in handled], created=[f for f in n if f not in handled],
                edits=set(o) | set(n), handled=handled)


def candidates(task, first_user, V, i):
    """-> (records for the judge, state of the step). V: the run as the gateway sees it (hold_judge.view)."""
    st = dict(new=[], created=[], first=False, held=False, pool=0, x_given=0, cut=0, delivered=0, on_screen=0, on_page=0)
    kb = hn.load(task)
    s = state(task, V, i)
    if not kb or hn.SUBMIT in s['cmd']:
        return [], st
    new = s['old'] + s['created']
    raw = '\n'.join(c.get('out') or '' for x in V[:i] for c in x['calls'])
    st.update(new=s['old'], created=s['created'], first=not s['handled'], held=hn.HOLD_MARK in raw, delivered=raw.count('- (ref '))
    if not new or st['delivered'] >= RUN_MAX:
        return [], st
    page = fn.page_of(first_user)
    shown_n = hn.norm('\n'.join(hn.plain(c.get('out') or '') for x in V[:i] for c in x['calls']))
    pool, seen = [], set()

    def add(path, f, cls):
        ref = fn.ref_of(path, f)
        if ref in seen:
            return
        seen.add(ref); st['pool'] += 1
        if f'(ref {ref})' in raw:
            st['x_given'] += 1; return
        cited, line = str(f.get('file') or ''), f.get('line')
        fact = td.clean(str(f.get('fact') or ''))[:300]
        if not fact:
            return
        anchor = f'{cited}:{line}' if cited and line else cited
        r = dict(ref=ref, path=path, kind=f.get('kind'), cited=cited, line=line, cls=cls, text=fact if (not anchor or anchor in fact) else f'{fact} ({anchor})',
                 screen=on_screen(task, shown_n, cited or path, line), page=bool(cited and line and f'{cited}:{line}' in page))
        st['on_screen'] += r['screen']; st['on_page'] += r['page']
        pool.append(r)
    for p in s['old']:
        for f in kb.get(p) or []:
            add(p, f, 'changed')
    for p in hn.deps(task, s['text'], s['edits'] | s['handled'], new[0]):
        for f in kb.get(p) or []:
            add(p, f, 'used')
    ci = hn.cites(task)
    for e in s['old']:
        for p, f in ci.get(e, []):
            if p not in s['handled'] and p not in s['edits']:
                add(p, f, 'cites')
    if len(pool) > MAX_CAND:
        ed, tk = hn._ids(s['text']), hn._ids(first_user[:6000])
        for k, r in enumerate(pool):
            w = hn._ids(r['text'])
            r['_k'] = (-(2 * len(w & ed) + len(w & tk)), hn.CLS.index(r['cls']), k)
        st['cut'] = len(pool) - MAX_CAND
        pool = sorted(pool, key=lambda r: r['_k'])[:MAX_CAND]
    for k, r in enumerate(pool):
        r.pop('_k', None); r['id'] = f'N{k + 1}'
    return pool, st


# ---------------------------------------------------------------------------------------------- 3 input, 4 asking
def task_text(first_user):
    m = re.search(r'Please solve this issue:\s*(.*?)(?:\n\s*## Repository knowledge available|\Z)', first_user or '', re.S)
    return td.clean((m.group(1) if m else first_user or '').strip())[:12000]


def judge_input(first_user, V, i, recs):
    s = V[i]
    lines = ['A coding agent is working on a task in a software repository. It has read code on its own and, at the current step, '
             'issues a command that changes or creates a source file for the first time. The notes below were written about files '
             'of this repository before the task started; the agent has not been shown them. Each note is marked with how it '
             'relates to the command: [changed] it is about a file the command changes; [used] it is about a file that defines '
             'something the command\'s text uses; [cites] it was written about another file and cites a line of a file the command '
             'changes. Each note also says whether the agent has already had the cited code on its screen and whether the page '
             'it was given at the start cites the same line. You see the step before its command runs.',
             '', 'TASK:', '<<<', task_text(first_user), '>>>', '', 'PREVIOUS STEPS (oldest first):']
    for j in range(max(0, i - 3), i):
        for c in V[j]['calls']:
            head = td.clean(sh.strip(c['cmd'])).replace('\n', ' ; ')[:300]
            lines.append(f'[step {j + 1}] {head}  -> ' + ('TIMED OUT (30-second command limit)' if c.get('to') else f'return code {c.get("rc")}'))
    if i == 0:
        lines.append('(none, this is the first step)')
    lines += ['', f'CURRENT STEP {i + 1} (not executed yet):']
    if s.get('thinks'):
        lines.append('reasoning summary: ' + td.clean(s['thinks'])[:800])
    if s.get('says'):
        lines.append('agent says: ' + td.clean(s['says'])[:600])
    lines.append('command:')
    lines.append(td.clean('\n'.join(c['cmd'] for c in s['calls']))[:40000])
    lines += ['', 'NOTES:']
    for r in recs:
        marks = f'cited code already on the agent\'s screen: {"yes" if r["screen"] else "no"}; start page cites this line: {"yes" if r["page"] else "no"}'
        lines.append(f'[{r["id"]}] [{r["cls"]}] (about {r["path"]}; {r["kind"]}; {marks}) {r["text"]}')
    return '\n'.join(lines)


def questions(recs):
    return [{"type": "score", "name": r['id'], "instructions": f'Consider note [{r["id"]}]. Rate whether the agent needs this note before this change runs.',
             "levels": LEVELS} for r in recs]


def fired(probs, recs, st):
    hold = st['first'] and not st['held']
    hit = sorted((r for r in recs if (probs.get(r['id']) or {}).get('Needed', 0) >= THR),
                 key=lambda r: -(probs.get(r['id']) or {}).get('Needed', 0))
    return hit[:max(0, min(HOLD_MAX if hold else APPEND_MAX, RUN_MAX - st['delivered']))], hold


# ---------------------------------------------------------------------------------------------- a strong model as the judge
def _trim(s, head, tail):
    s = s or ''
    return s if len(s) <= head + tail + 60 else s[:head] + f'\n... [{len(s) - head - tail} characters omitted] ...\n' + s[-tail:]


def packet_text(task, first_user, V, i, recs, st, pid=''):
    """what a strong model gets to decide one step (docs 8.33): everything known before the step and all linked notes.
    Used by the offline test (hold_judge_packets.py) and by the gateway (mode nhold2), so both see the same text."""
    page = td.clean(fn.page_of(first_user))
    hold = st['first'] and not st['held']
    L = [f'# Packet {pid}', '',
         f'This is {"the FIRST change of the run: the command will be held back once, and you may deliver at most 4 notes" if hold else "a later first change of another file: notes are appended after the command output, and you may deliver at most 2 notes"}.',
         '', '## Task statement', task_text(first_user), '',
         '## Start page (repository knowledge the agent was given with the task)', page[:5000] + (' ...[cut]' if len(page) > 5000 else ''), '',
         '## What the agent did before this step']
    for j, s in enumerate(V[:i], 1):
        if s.get('says'):
            L.append(f'[step {j}] agent: ' + td.clean(s['says'])[:300].replace('\n', ' '))
        for c in s['calls']:
            L.append(f'[step {j}] $ ' + _trim(td.clean(td.short_cmd(c['cmd'], False)), 420, 120).replace('\n', '\n    '))
            if c.get('held'):
                L.append('    -> an earlier note system held this command back once; the agent saw:\n    ' + td.clean(c.get('seen') or '')[:900].replace('\n', '\n    '))
            else:
                L.append(f'    -> rc={c.get("rc")}' + (' TIMED OUT' if c.get('to') else '') + '\n    ' + _trim(td.clean(hn.plain(c.get('out') or '')), 420, 260).replace('\n', '\n    '))
    s = V[i]
    L += ['', f'## Current step {i + 1} (not executed yet)']
    if s.get('thinks'):
        L.append('reasoning summary: ' + td.clean(s['thinks'])[:1200])
    if s.get('says'):
        L.append('agent: ' + td.clean(s['says'])[:800])
    L += ['command:', '```', td.clean('\n'.join(c['cmd'] for c in s['calls']))[:40000], '```', '',
          f'First change of existing files: {st["new"] or "none"}. New files created: {st["created"] or "none"}.', '',
          f'## Notes linked to this command ({len(recs)})',
          'Each line: [ref] [how it is linked] (file the note is about; kind; whether the cited code has already been on the agent\'s screen; whether the start page cites the same line) text']
    for r in recs:
        L.append(f'[{r["ref"]}] [{r["cls"]}] (about {r["path"]}; {r["kind"]}; on screen: {"yes" if r["screen"] else "no"}; page cites: {"yes" if r["page"] else "no"}) {r["text"]}')
    return '\n'.join(L)


if __name__ == '__main__':
    print(__doc__)
