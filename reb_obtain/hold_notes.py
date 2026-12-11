#!/usr/bin/env python3
"""hold_notes.py -- notes given when the agent has read by itself and is about to change (2026-11-23, docs 8.30).

Proposal (11-23): the knowledge should arrive after the agent has read the source on its own and before it
starts to modify. The first step is the v4 page,
unchanged. The store is the whole-repository note store (reb_author_files.py), extended to whole files
(out/reb_file_notes_v2; falls back to out/reb_file_notes for a task that has no v2 file yet).

Used by the gateway (tools/reb_plugin_gateway.py, mode `nhold`) and by the offline replay (hold_notes_replay.py), so what
is replayed is what runs.

RULES, written before any replay or run.
  moment      a step whose command edits an existing source file that no earlier command of the run has edited
              (pins.edited_files: the rule checked on 240 runs, docs 8.29). The first such step of a run is the hold step.
  candidates  facts of the notes of
                changed  the files this command edits for the first time
                used     up to MAX_DEP_FILES other files that define a symbol the command's text contains (symbol index
                         out/reb_symbol_index, symbols of at least MIN_SYM characters defined in at most MAX_DEF files;
                         files ordered by the number of such symbols, then by path nearness to the edited file)
                cites    facts written about other files that cite a line of a file this command edits
  excluded    a fact already delivered in this run; a fact the step-1 page already holds (file_notes.on_page); a fact
              whose cited source line the agent has already displayed (the line's text, punctuation and spaces removed,
              at least 12 characters, occurs in the outputs shown to the agent so far)
  ranking     when more than MAX_CAND remain: by the number of identifiers the fact shares with the command (weight 2)
              and with the task text (weight 1), then changed < used < cites
  judge       decision model gpt-6-luna, one score question per candidate, fires at P(Needed) >= THR
  delivery    hold step: if at least one fact fires, the command is held back once and the reply carries a command that
              prints the fired facts (at most HOLD_MAX, highest probability first); the agent then issues its next
              command. Every later first edit of another file: fired facts (at most APPEND_MAX) are appended after the
              command's output; nothing is held. At most RUN_MAX facts per run, each fact once, never on the submit step.
"""
import os, re, sys, json, threading, collections

ARGV = sys.argv[1:]          # imported modules reset sys.argv
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pins
import file_notes as fn
import store_hits as sh
import traj_dump as td
from common import ROOT

NOTES_V2 = f'{ROOT}/out/reb_file_notes_v2'
SYMS = f'{ROOT}/out/reb_symbol_index'
MAX_CAND, PER_CALL, HOLD_MAX, APPEND_MAX, RUN_MAX, THR = 24, 12, 4, 2, 10, 0.5
MAX_DEP_FILES, MIN_SYM, MAX_DEF = 4, 5, 2
SUBMIT = 'COMPLETE_TASK_AND_SUBMIT_FINAL_OUTPUT'
HOLD_MARK = '[This command was held back and has not run]'
CLS = ('changed', 'used', 'cites')
LEVELS = [{"label": "No", "description": "The note has nothing to do with the task or with the change this command makes."},
          {"label": "Related", "description": "The note is about code the change touches or uses, but the change as written already agrees with it, or the note would not affect what the agent changes or which checks it runs."},
          {"label": "Needed", "description": "The note states something that this change, or the rest of the work on this task, has to stay consistent with (an existing assertion or example, a registry, a caller, a shared convention, the behaviour of a function the change calls), and the command as written does not show that the agent has taken it into account. Showing the note before the change runs could alter the change or which checks the agent runs."}]
_KB, _SY, _CI, _LOCK = {}, {}, {}, threading.Lock()


def store_path(task):
    p = f'{NOTES_V2}/{task}.json'
    return p if os.path.exists(p) else f'{fn.NOTES}/{task}.json'


def load(task):
    """{path: [fact dicts]}; read again when the file changes"""
    p = store_path(task)
    try:
        mt = (p, os.path.getmtime(p))
    except OSError:
        return {}
    with _LOCK:
        if _KB.get(task, (None,))[0] != mt:
            _KB[task] = (mt, json.load(open(p)).get('files') or {})
            _CI.pop(task, None)
        return _KB[task][1]


def cites(task):
    """{cited file: [(note path, fact)]} for facts whose cited file is another file than the note's own"""
    kb = load(task)
    with _LOCK:
        if task not in _CI:
            idx = collections.defaultdict(list)
            for p, facts in kb.items():
                for f in facts:
                    c = str(f.get('file') or '')
                    if c and c != p:
                        idx[c].append((p, f))
            _CI[task] = idx
        return _CI[task]


def sym_index(task):
    """{symbol: [defining files]} built in advance by `hold_notes.py --symbols`; {} when the file is missing"""
    p = f'{SYMS}/{task}.json'
    try:
        mt = os.path.getmtime(p)
    except OSError:
        return {}
    with _LOCK:
        if _SY.get(task, (None,))[0] != mt:
            _SY[task] = (mt, json.load(open(p)))
        return _SY[task][1]


# SYM_RE (reb_author_v4) finds def/class/func/fn and exported JS/TS declarations. Plain JavaScript and class members need more:
# function declarations, CommonJS exports, function-valued variables and properties, prototype and class methods.
JS_EXT = ('.js', '.jsx', '.mjs', '.cjs', '.ts', '.tsx')
JS_RE = re.compile(r'^\s*(?:(?:async\s+)?function\s*\*?\s*([A-Za-z_$][\w$]*)'
                   r'|(?:module\.)?exports\.([A-Za-z_$][\w$]*)\s*='
                   r'|(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*(?:async\s+)?(?:function\b|\([^)\n]*\)\s*(?::[^=\n]+)?=>|[A-Za-z_$][\w$]*\s*=>)'
                   r'|([A-Za-z_$][\w$]*)\s*:\s*(?:async\s+)?function\b'
                   r'|[\w$.]+\.prototype\.([A-Za-z_$][\w$]*)\s*='
                   r'|(?:(?:public|private|protected|static|async|override|get|set)\s+)*([A-Za-z_$][\w$]*)\s*(?:<[^>\n]*>)?\([^)\n]*\)\s*(?::\s*[^{\n]+)?\{\s*$)', re.M)
JS_KEYWORDS = {'if', 'for', 'while', 'switch', 'catch', 'function', 'return', 'constructor', 'super', 'else', 'with', 'describe', 'it', 'test'}


def symbols_of(path, text):
    from reb_author_v4 import SYM_RE
    out = {m.group(1) for m in SYM_RE.finditer(text)}
    if path.endswith(JS_EXT):
        out |= {g for m in JS_RE.finditer(text) for g in m.groups() if g and g not in JS_KEYWORDS}
    return {s for s in out if len(s) >= MIN_SYM}


def build_symbols(task):
    idx = collections.defaultdict(list)
    for p in sorted(load(task)):
        for s in sorted(symbols_of(p, pins._show(task, p)[:400_000])):
            idx[s].append(p)
    os.makedirs(SYMS, exist_ok=True)
    tmp = f'{SYMS}/{task}.json.tmp'
    json.dump(idx, open(tmp, 'w'))
    os.replace(tmp, f'{SYMS}/{task}.json')
    return len(idx)


def deps(task, cmd, exclude, near):
    idx = sym_index(task)
    if not idx:
        return []
    score = collections.Counter()
    for w in set(re.findall(r'[A-Za-z_]\w{%d,}' % (MIN_SYM - 1), cmd or '')):
        fs = idx.get(w)
        if fs and len(fs) <= MAX_DEF:
            for f in fs:
                if f not in exclude:
                    score[f] += 1
    return sorted(score, key=lambda f: (-score[f], -len(os.path.commonprefix([f, near])), f))[:MAX_DEP_FILES]


def plain(out):
    """a tool output as the model read it: the string values of its JSON envelope, plus anything appended after it"""
    s = (out or '').lstrip()
    try:
        v, end = json.JSONDecoder().raw_decode(s)
        if isinstance(v, dict):
            return '\n'.join(x for x in v.values() if isinstance(x, str)) + s[end:]
    except Exception:
        pass
    s = re.sub(r'\\u([0-9a-fA-F]{4})', lambda m: chr(int(m.group(1), 16)), s)
    return re.sub(r'\\(.)', lambda m: {'n': '\n', 't': '\t'}.get(m.group(1), m.group(1)), s)


def norm(s):
    return re.sub(r'\W+', '', s or '')


def displayed(task, shown_n, cited, line):
    if not cited or not isinstance(line, int):
        return False
    ls = pins._show(task, cited).splitlines()
    if not 1 <= line <= len(ls):
        return False
    n = norm(ls[line - 1])
    if len(n) < 12:
        n = norm(''.join(ls[max(0, line - 2):line + 1]))
    return len(n) >= 12 and n in shown_n


def _ids(s):
    return set(re.findall(r'[A-Za-z_]\w{3,}', s or ''))


def candidates(task, first_user, cmd, prev):
    """prev: earlier steps [{'calls': [{'cmd', 'out'}]}]. -> (records for the judge, state of the step)"""
    st = dict(new=[], first=False, held=False, pool=0, x_given=0, x_page=0, x_shown=0, delivered=0)
    kb = load(task)
    if not kb or SUBMIT in (cmd or ''):
        return [], st
    edits = pins.edited_files(task, cmd)
    if not edits:
        return [], st
    handled = set()
    for s in prev:
        handled.update(pins.edited_files(task, '\n'.join(c['cmd'] for c in s['calls'])))
    new = [f for f in edits if f not in handled]
    raw = '\n'.join(c.get('out') or '' for s in prev for c in s['calls'])
    st.update(new=new, first=not handled, held=HOLD_MARK in raw, delivered=raw.count('- (ref '))
    if not new or st['delivered'] >= RUN_MAX:
        return [], st
    page = fn.page_of(first_user)
    shown_n = norm('\n'.join(plain(c.get('out') or '') for s in prev for c in s['calls']))
    pool, seen = [], set()

    def add(path, f, cls):
        ref = fn.ref_of(path, f)
        if ref in seen:
            return
        seen.add(ref); st['pool'] += 1
        if f'(ref {ref})' in raw:
            st['x_given'] += 1; return
        if fn.on_page(page, path, f):
            st['x_page'] += 1; return
        cited, line = str(f.get('file') or ''), f.get('line')
        if displayed(task, shown_n, cited or path, line):
            st['x_shown'] += 1; return
        anchor = f'{cited}:{line}' if cited and line else cited
        fact = td.clean(str(f.get('fact') or ''))[:300]
        if not fact:
            return
        text = fact if (not anchor or anchor in fact) else f'{fact} ({anchor})'
        pool.append(dict(ref=ref, path=path, kind=f.get('kind'), cited=cited, line=line, text=text, cls=cls))

    for p in new:
        for f in kb.get(p) or []:
            add(p, f, 'changed')
    for p in deps(task, cmd, set(edits) | handled, new[0]):
        for f in kb.get(p) or []:
            add(p, f, 'used')
    ci = cites(task)
    for e in new:
        for p, f in ci.get(e, []):
            if p not in handled and p not in edits:
                add(p, f, 'cites')
    if len(pool) > MAX_CAND:
        ed, tk = _ids(cmd), _ids(first_user[:6000])
        for k, r in enumerate(pool):
            w = _ids(r['text'])
            r['_k'] = (-(2 * len(w & ed) + len(w & tk)), CLS.index(r['cls']), k)
        pool = sorted(pool, key=lambda r: r['_k'])[:MAX_CAND]
    for k, r in enumerate(pool):
        r.pop('_k', None); r['id'] = f'N{k + 1}'
    return pool, st


def judge_input(task_text, steps, i, recs):
    lines = ['A coding agent is working on a task in a software repository. It has read code on its own and, at the current step, '
             'issues a command that changes a source file for the first time. The notes below were written about files of this '
             'repository before the task started. The agent has not seen them and has not displayed the code lines they cite. '
             'Each note is marked with how it relates to the command: [changed] it is about a file the command changes; '
             '[used] it is about a file that defines something the command\'s text uses; [cites] it was written about another '
             'file and cites a line of a file the command changes. You see the step before its command runs.',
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
    lines.append(td.clean('\n'.join(c['cmd'] for c in s['calls']))[:4000])
    lines += ['', 'NOTES:'] + [f'[{r["id"]}] [{r["cls"]}] (about {r["path"]}; {r["kind"]}) {r["text"]}' for r in recs]
    return '\n'.join(lines)


def questions(recs):
    return [{"type": "score", "name": r['id'], "instructions": f'Consider note [{r["id"]}]. Rate whether the agent needs this note before this change runs.',
             "levels": LEVELS} for r in recs]


def fired(probs, recs, st):
    """the facts to deliver at this step, highest probability first, and whether the step is held"""
    hold = st['first'] and not st['held']
    hit = sorted((r for r in recs if (probs.get(r['id']) or {}).get('Needed', 0) >= THR),
                 key=lambda r: -(probs.get(r['id']) or {}).get('Needed', 0))
    return hit[:max(0, min(HOLD_MAX if hold else APPEND_MAX, RUN_MAX - st['delivered']))], hold


def _bullets(recs):
    return '\n'.join(f'- (ref {r["ref"]}) {r["path"]}: {r["text"]}' for r in recs)


def render_hold(recs):
    # wording after the smoke run of 11-23: with the first text ("held back ... issue the command you want to run next") the agent
    # took the hold for a refusal of a large write command and split its edit into pieces. The text now says why the command
    # was held, that nothing is wrong with it, and that the same command can be issued again.
    # Second smoke run: the agent then assumed that the first half of its command (writing a temporary script) had run, so the
    # text also says that no part of the command ran.
    return (HOLD_MARK + '\nIt was held back once, before your first change to a source file, so that you can read the notes below. '
            'It was not rejected and nothing is wrong with its size or content.\n'
            'Repository knowledge prepared before this task, about code this change touches or uses:\n' + _bullets(recs)
            + '\nNo part of the command ran and no file was written, inside or outside the repository. If the notes do not affect your change, '
            'issue the same complete command again and it will run as given. No later command will be held back.')


def render_append(recs):
    return '\n\n[Repository knowledge prepared before this task, about code the command above changes or uses]\n' + _bullets(recs)


if __name__ == '__main__':
    a = ARGV
    if a and a[0] == '--symbols':
        for t in json.load(open(a[1])):
            print(t, 'symbols', build_symbols(t), 'note files', len(load(t)), flush=True)
    else:
        print(__doc__)
