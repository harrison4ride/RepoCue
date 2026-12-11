#!/usr/bin/env python3
"""kb2_ondemand4.py -- offline test: aim the writers' reading at code the agent has not displayed (2026-12-07, docs 8.54).

WHY (docs 8.53, measured without a model). The writers and the agent are the same backbone. 77% of the lines the writers
read had already been displayed by the agent, and 76% of the notes shown to the agent cite code it had displayed. Of 71
lacking facts, 56% sit in code the agent had not displayed, and the writers state 22% of those against 53% of the facts
in displayed code. The reading is spent where the agent has been; the facts only a helper can supply are elsewhere.

ARMS (writers only: gpt-5.6-terra, the settings, the two views, 8 views and 3 notes per writer are those of kb2_ondemand2)
  A0    the three writers as they are. Rows of 11-26 (sample S1) and of 12-02 (sample S2) are reused, not re-run.
  U8    the same three writers, with two changes that need no model:
        (a) the script index leaves out every place the agent has displayed in full before this step, and the freed slots
            go to the next-ranked places; a place it has displayed in part stays, with the line ranges it has not displayed
            (a function the agent printed with its output cut in the middle keeps the middle);
        (b) the packet lists the files and line ranges the agent has displayed, and the instructions say to spend the views
            on the rest.
  UL8   U8 plus a section "Leads": the at most 5 look-ups that Opus 5.5 listed for this point from the agent's steps alone
        (kb2_first.py, docs 8.52). The lists exist for the points of S1; nothing new is asked of Opus for this arm.
"Displayed" = a source line of the base commit whose text (at least 15 characters after trimming) is a line of a command
output the agent received before the step, as the agent saw it (a cut output counts with its head and tail only).
SAMPLES (those of kb2_ondemand3)
  S1    22 lacking facts outside the half set, 12 decisive, 44 points. By the measure above: 14 in code the agent had not
        displayed, 5 in displayed code, 2 partly, 1 without a resolvable line. A0 stated 4 of 22 (3 of the 14).
        I have read the statements of these facts (11-26, 12-02, 12-07). Neither change was designed from any of them:
        both follow from the counts of docs 8.53.
  S2    34 lacking facts never inspected one by one (27 cite no place of an earlier sample), none decisive, 35 points.
        22 in code the agent had not displayed. A0 stated 7, A1 (16 views) 9. Kept for stage 2.
MEASURES  one blinded Opus 5.5 judge per part sees, per run, the lacking facts and the candidates of all arms shuffled
          under anonymous ids, and labels each: stated / near / no (brief of docs 8.49). A0 is judged again in the same
          files so that all arms have the same judge.
LINES, written before the first call
  stage 1 (S1)   "moving the reading helps": U8 states at least 6 of the 14 facts in code the agent had not displayed
                 (A0: 3). 4 or 5: not settled. 3 or fewer: no effect.
                 "the leads add": UL8 states at least 2 facts more than U8 among the 22.
                 Reported besides: the 8 other facts (A0 stated 1), decisive facts (A0 2 of 12), cost and wait per point.
  stage 2 (S2)   only if U8 or UL8 reaches 6 of 14. The better arm is run on S2; it holds if it states at least 3 more of
                 the 22 not-displayed facts than A0 does there. If the better arm is UL8, the leads for the 35 points of S2
                 need Opus calls (about 650k tokens): report first.
  Nothing here leads to a run with an agent.
STAGE 2 (docs 8.55; stage 1 passed with UL8; 12-08: lists written by terra are tested as well)
  ULT8  UL8 with the lists written by gpt-5.6-terra (reasoning effort high, no tools) from the same prompt and the same packet
        as the Opus lists. The writers' instructions are those of UL8; they are not told who wrote the leads.
  S2, 35 points. A0: rows of 12-02, judged again. UL8: 15 of the 35 points are points of S1 and have Opus lists from docs
  8.52; the other 20 get Opus calls with the prompt and packet of kb2_first.py. ULT8: terra lists for all 35 points. The
  writers of UL8 and ULT8 run on all 35 points (the 15 rows of UL8 on S1 are not reused).
  LINES, written before the first call
    the Opus lists hold      UL8 states at least 3 more of the 22 not-displayed facts than A0 (the line of stage 1).
    the terra lists hold     the same line for ULT8.
    terra can replace Opus   both hold and ULT8 states at most 1 fewer of the 22 than UL8. Both hold, ULT8 2 or more fewer:
                             terra lists help but less than Opus lists. Only ULT8 holds: terra lists are enough here and the
                             Opus lists failed. Only UL8 holds: terra lists are not enough. Neither holds: the gain of stage 1
                             does not repeat on facts I have not read; stop.
    Reported besides: all 34, the 27 that cite no place of an earlier sample, the 12 others, near, candidates, cost and wait
    per point, how many points each planner answered "no".
  RESULT (12-08 00:41 UTC): neither holds. Of the 22 not-displayed facts A0 stated 5, UL8 7, ULT8 6 (all 34: 7, 10, 7).
    Stopped as written; docs 8.55.
Usage: python3 reb_obtain/kb2_ondemand4.py index S1|S2 | packets ARM S1|S2 | leads opus|terra S1|S2 | write ARM S1|S2 | reading S1|S2 | judge-input S1|S2 [PARTS] | score S1|S2
"""
import os, re, sys, json, time, glob, random, collections, statistics
from concurrent.futures import ThreadPoolExecutor
ARGV = sys.argv[1:]; sys.argv = [sys.argv[0]]
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import kb2_ondemand3 as k3
k2, kt, td = k3.k2, k3.kt, k3.td
h2, hn, fn, ko, pins = k2.h2, k2.hn, k2.fn, k2.ko, k2.pins
from step_reread import shown_text
from common import ROOT

OUT = f'{ROOT}/out/hold_judge/ondemand4'
FIRST = f'{ROOT}/out/hold_judge/first/calls.jsonl'
ARMS = dict(U8=dict(cap=8, leads=None), UL8=dict(cap=8, leads='opus'), ULT8=dict(cap=8, leads='terra'))
ROLES = ('calls', 'tests', 'copies')
UNSEEN_DOC = ('The packet also lists the code the agent has already displayed (section "Code the agent has already displayed"). The index leaves out the places inside those ranges. '
              'Spend your views on code the agent has not displayed: other callers and users of what the command changes, the bodies of what it calls, tests, sibling implementations, '
              'configuration. Open a displayed range only when a note about undisplayed code depends on it.')
LEADS_DOC = ('The section "Leads" holds look-ups proposed by a planner that saw the agent\'s steps and not the repository. They are guesses about where the change could go wrong; the '
             'places they name may not exist. Follow a lead when it points at code the agent has not displayed and bears on your question.')
PATH = r'[\w./@+\-\[\]()]+\.[A-Za-z]\w*'


def norm(s):
    return re.sub(r'\s+', ' ', s).strip()


def variants(l):
    """a line of command output, and the same line without a line-number or grep prefix"""
    out = {norm(l)}
    for pat in (r'^\s*\d+[\t:|\- ]+', rf'^{PATH}[:\-]\d+[:\-]', r'^[+\- ]'):
        m = re.sub(pat, '', l, count=1)
        if m != l:
            out.add(norm(m))
    return {x for x in out if len(x) >= 15}


_FILES, _LINES = {}, {}


class Seen:
    """what the agent has displayed before step i (0-based) of the run V"""
    def __init__(self, task, V, i):
        self.task = task
        self.set = set()
        cmds, outs = [], []
        for st in V[:i]:
            for c in st['calls']:
                cmds.append(c.get('cmd') or '')
                o = shown_text(c.get('out') or '')[0]
                outs.append(o)
                for l in o.split('\n'):
                    self.set |= variants(l)
        self.cmds = '\n'.join(cmds)
        self.outs = '\n'.join(outs)
        self.text = norm(self.outs)              # the measure of docs 8.53 (a line counts when its text occurs in the outputs)
        if task not in _FILES:
            _FILES[task] = list(pins._files(task))
        self.files = _FILES[task]

    def resolve(self, path):
        if path in self.files:
            return path
        c = [f for f in self.files if f.endswith('/' + path.lstrip('./'))]
        return c[0] if len(c) == 1 else None

    def lines(self, path):
        f = self.resolve(path)
        if f is None:
            return None
        if (self.task, f) not in _LINES:
            _LINES[(self.task, f)] = [norm(x) for x in pins._show(self.task, f).split('\n')]
        return _LINES[(self.task, f)]

    def has(self, x):
        return x in self.set or x in self.text          # the set is a fast path; every entry of it also occurs in the text

    def nums(self, path):
        ls = self.lines(path) or []
        return [n for n, x in enumerate(ls, 1) if len(x) >= 15 and self.has(x)], sum(1 for x in ls if len(x) >= 15)

    def region(self, path, a, b):
        """share of the lines a..b (at least 15 characters) that the agent has displayed"""
        ls = self.lines(path)
        if ls is None:
            return 0.0
        inf = [x for x in ls[max(0, a - 1):min(len(ls), b)] if len(x) >= 15]
        return sum(1 for x in inf if self.has(x)) / len(inf) if inf else 0.0

    def cover(self, path):
        hit, tot = self.nums(path)
        return len(hit) / tot if tot else 0.0

    def gaps(self, path, a, b, least=5):
        """runs of lines a..b that the agent has not displayed and that hold at least `least` lines of 15 characters or more"""
        ls = self.lines(path) or []
        out, cur, k = [], None, 0
        for n in range(max(1, a), min(len(ls), b) + 1):
            x = ls[n - 1]
            if len(x) < 15:
                continue
            if self.has(x):
                if cur and k >= least:
                    out.append(cur)
                cur, k = None, 0
            else:
                cur = (cur[0], n) if cur else (n, n); k += 1
        if cur and k >= least:
            out.append(cur)
        return out

    def judge(self, r):
        """(has the agent displayed in full the code this index record is about, the ranges of it the agent has not displayed).
        Full means no run of 5 or more undisplayed lines and at least 60% displayed. A record about a whole function or test
        file is not displayed because some of it was (an output cut in the middle leaves a gap; docs 8.54)."""
        if r.get('script') or r['type'] == 'run':
            return False, None
        text = r.get('text') or ''
        if r['type'] == 'pin':                                       # one assertion line of a test
            m = re.match(rf'^({PATH}):(\d+)', text)
            return (bool(m) and self.region(m.group(1), int(m.group(2)), int(m.group(2))) >= 1.0), None
        f = r.get('file')
        if not f or self.lines(f) is None:
            return False, None
        if r['type'] == 'tests' or not r.get('line'):                # a whole test file, or a file without a line
            a, b = 1, len(self.lines(f))
        else:
            a = int(r['line'])
            m = re.search(re.escape(f) + r':(\d+)-(\d+)', text)      # a record that names its own span (inside: the changed function)
            b = min(int(m.group(2)) if m and int(m.group(1)) == a else a + 19, a + 399)
        g, sh = self.gaps(f, a, b), self.region(f, a, b)
        if not g and sh >= 0.6:
            return True, None
        return False, (g[:4] if g and sh >= 0.2 else None)

    def record(self, r):
        return self.judge(r)[0]

    def ranges(self, max_files=40, per_file=6):
        out = []
        for f in self.files:
            if f not in self.cmds and f not in self.outs and os.path.basename(f) not in self.cmds:
                continue
            hit, tot = self.nums(f)
            if len(hit) < 4:
                continue
            rs, a, b, k = [], hit[0], hit[0], 1
            for n in hit[1:]:
                if n - b <= 4:
                    b = n; k += 1
                else:
                    rs.append((a, b, k)); a = b = n; k = 1
            rs.append((a, b, k))
            rs = [r for r in rs if r[2] >= 4]
            if rs:
                rs = sorted(sorted(rs, key=lambda r: -r[2])[:per_file])
                out.append((len(hit), f'{f}: ' + ', '.join(f'{a}-{b}' for a, b, _ in rs) + f' ({len(hit)} of {tot} lines)'))
        return [x for _, x in sorted(out, reverse=True)[:max_files]]


def index_unseen(task, first_user, V, i, seen):
    """index2 of kb2_ondemand2 with the displayed places left out before the caps are applied"""
    s = h2.state(task, V, i)
    text, edited = s['text'], set(s['old'])
    files = set(pins._files(task))
    store = ko.kb(task)
    words = set(re.findall(r'[A-Za-z_][\w]{3,}', text))
    defined = ko.defined(task, text, s)
    have = {(r['file'], r['symbol']) for r in defined}
    extra = k2.inside(task, s) + k2.called(task, s, files, have)
    tests = k2.tests_of(task, s, files)
    scr = k2.scripted(task, s, store)
    dropped = 0

    def keep(r):
        """None if the agent has displayed the record's code in full; else the record, with the ranges it has not displayed"""
        nonlocal dropped
        full, g = seen.judge(r)
        if full:
            dropped += 1
            return None
        return dict(r, text='[the agent has not displayed lines ' + ', '.join(f'{a}-{b}' for a, b in g) + ' of this] ' + r['text']) if g else r   # first: the packet cuts long records
    out = [x for x in map(keep, defined + extra + tests) if x] + scr
    tfiles = {r['file'] for r in tests}
    dup_seen = {(r['file'], r['line']) for r in scr}
    scored = []
    for k, r in enumerate(store):
        if r['type'] == 'run':
            sc = 2
        else:
            infile = r['file'] in edited
            sym = bool(r['symbol']) and r['symbol'] in words
            sc = 4 * (infile and sym) + 2 * sym + 1 * infile
            if r['type'] == 'layout' and infile and not r['symbol']:
                sc += 3
                if (r['file'], r['line']) in dup_seen:
                    continue
            if r['type'] == 'convention' and (sym or infile):
                sc += 1
            if r['type'] == 'pin' and sc >= 2 and any(r['text'].startswith(t + ':') for t in tfiles):
                sc += 2
        if sc >= 2:
            r = keep(r)
            if r is None:
                continue
            scored.append((-sc, {'run': 3, 'layout': 0, 'convention': 1, 'pin': 2}[r['type']], k, r))
    per = collections.Counter()
    for _, _, _, r in sorted(scored, key=lambda x: x[:3]):
        if per[r['type']] < k2.CAPS[r['type']] and len(out) < 80:
            per[r['type']] += 1; out.append(r)
    return out, s, dropped


_LEADS = {}


def leads_of(src, t, s, p):
    """the list of look-ups for a point, or None: 'opus' = Opus 5.5 lists of docs 8.52 (first/calls.jsonl) and of docs 8.55
    (leads_opus_*.jsonl); 'terra' = gpt-5.6-terra lists (leads_terra_*.jsonl)"""
    if src not in _LEADS:
        D = _LEADS[src] = {}
        for f in ([FIRST] if src == 'opus' else []) + sorted(glob.glob(f'{OUT}/leads_{src}_*.jsonl')):
            for l in open(f):
                d = json.loads(l)
                if d.get('answer') and not d['meta'].get('error'):
                    D[(d['task'], d['seed'], d['step'])] = d['answer'].get('check') or []
    return _LEADS[src].get((t, s, p))


def first_packet(t, s, p):
    """the packet of kb2_first.py (what the agent saw and did; no repository), stored once so that both planners get the same text"""
    import kb2_first as kf
    f = f'{OUT}/first_pkt/{t}__s{s}__step{p}.md'
    if not os.path.exists(f):
        old = f'{kf.OUT}/pkt/{t}__s{s}__step{p}.md'
        os.makedirs(os.path.dirname(f), exist_ok=True)
        open(f, 'w').write(open(old).read() if os.path.exists(old) else kf.packet(t, s, p))
    return open(f).read()


def ask_terra(pkt, attempts=3):
    """the prompt of kb2_first.py sent to gpt-5.6-terra with the agent's settings, no tools -> (answer, meta)"""
    import kb2_first as kf
    meta = dict(secs=0.0, inp=0, cached=0, out=0, cost=0.0, error=None)
    t0, out = time.time(), None
    for _ in range(attempts):
        try:
            r = kt.post(dict(model='gpt-5.6-terra', instructions=kf.SYSTEM, input=[dict(role='user', content=pkt)],
                             reasoning=dict(effort='high', summary='auto'), store=False))
            u = r.get('usage') or {}
            c = (u.get('input_tokens_details') or {}).get('cached_tokens') or 0
            meta['inp'] += (u.get('input_tokens') or 0) - c; meta['cached'] += c; meta['out'] += u.get('output_tokens') or 0
            out = kf.parse('\n'.join(x.get('text', '') for o in (r.get('output') or []) if o.get('type') == 'message'
                                     for x in (o.get('content') or []) if isinstance(x, dict)))
            meta['error'] = None
            break
        except Exception as e:
            meta['error'] = type(e).__name__
    meta['secs'] = round(time.time() - t0, 1)
    meta['cost'] = round((meta['inp'] * kt.PRICE['inp'] + meta['cached'] * kt.PRICE['cached'] + meta['out'] * kt.PRICE['out']) / 1e6, 4)
    return out, meta


def leads(src, name):
    """lists for the points of a sample that have none from this planner yet: 'opus' = kb2_first.ask (Opus 5.5, no tools),
    'terra' = ask_terra. KB2_LIMIT=n for a trial; its rows count like any other."""
    import kb2_first as kf
    pts = k3.calls_of(k3.items_of(name))
    todo = [k for k in pts if leads_of(src, *k) is None]
    print(f'{src} {name}: points {len(pts)}, with a list already {len(pts) - len(todo)}, to do {len(todo)}', flush=True)
    todo = todo[:int(os.environ.get('KB2_LIMIT', 0)) or None]
    for k in todo:
        first_packet(*k)

    def one(k):
        pkt = first_packet(*k)
        a, m = kf.ask(pkt) if src == 'opus' else ask_terra(pkt)
        return dict(task=k[0], seed=k[1], step=k[2], sample=name, planner=src, pkt_chars=len(pkt), answer=a, meta=m)
    with ThreadPoolExecutor(3) as ex, open(f'{OUT}/leads_{src}_{name}.jsonl', 'a') as fh:
        for d in ex.map(one, todo):
            fh.write(json.dumps(d) + '\n'); fh.flush()
            a = d['answer'] or {}
            print(f'  {d["task"][:30]:30s} s{d["seed"]} step {d["step"]:2d} -> {a.get("need")} items {len(a.get("check") or [])} {d["meta"]["secs"]}s {d["meta"]["error"] or ""}', flush=True)
    leads_summary(src, name)


def leads_summary(src, name):
    _LEADS.pop(src, None)
    pts = k3.calls_of(k3.items_of(name))
    L = [leads_of(src, *k) for k in pts]
    f = f'{OUT}/leads_{src}_{name}.jsonl'
    R = [json.loads(l) for l in open(f)] if os.path.exists(f) else []
    got = [x for x in L if x is not None]
    print(f'{src} {name}: points {len(pts)} | with a list {len(got)} | answered "no" (empty list) {sum(1 for x in got if not x)} | items per point mean {statistics.mean(map(len, got)) if got else 0:.1f} | '
          f'new calls {len(R)}, failed {sum(1 for d in R if not d.get("answer") or d["meta"].get("error"))} | ' +
          (f'tokens {sum(d["meta"].get("tokens", 0) for d in R)}, ${sum(d["meta"]["cost"] for d in R):.2f} on the Claude account' if src == 'opus' else f'terra ${sum(d["meta"]["cost"] for d in R):.2f}') +
          (f' | secs per call median {statistics.median(d["meta"]["secs"] for d in R):.0f}' if R else ''))


def packet(arm, t, s, p):
    """built once per arm and point, then read from disk"""
    f = f'{OUT}/pkt_{arm}_{t}__s{s}__step{p}.md'
    if os.path.exists(f):
        return open(f).read()
    import hold_judge as hj
    tr, fu, V = hj.view(t, s)
    i = p - 1
    seen = Seen(t, V, i)
    recs, st0, dropped = index_unseen(t, fu, V, i, seen)
    base = k3.packet(t, s, p)                       # the A0 packet as the writers of A0 got it; only its index is replaced
    assert base.count('\n## INDEX: places related to this command') == 1
    head = base.split('\n## INDEX: places related to this command')[0].rstrip()
    L = [head, '', '## Code the agent has already displayed (from its command outputs before this step; lines of the base commit)']
    rg = seen.ranges()
    L += [f'- {x}' for x in rg] or ['- (nothing matched)']
    if ARMS[arm]['leads']:
        ld = leads_of(ARMS[arm]['leads'], t, s, p)
        if ld is None:
            raise RuntimeError(f'no leads for {t} s{s} step {p}')
        L += ['', '## Leads (from a planner that did not see the repository)']
        L += [f'- look at: {td.clean(c["look_at"])} | question: {td.clean(c["question"])}' for c in ld] or ['- (none)']
    L += ['', f'## INDEX: places related to this command that the agent has not displayed ({len(recs)}; {dropped} displayed places were left out)']
    for r in recs:
        lim = 700 if r['type'] in ('called', 'tests', 'inside') or r.get('script') else 300
        L.append(f'- ({r["type"]}; {r["file"] or "repository"}{":" + str(r["line"]) if r["line"] else ""}{"; " + r["symbol"] if r["symbol"] else ""}) {td.clean(r["text"])[:lim]}')
    if not recs:
        L.append('- (nothing linked)')
    pkt = '\n'.join(L)
    os.makedirs(OUT, exist_ok=True)
    open(f, 'w').write(pkt)
    return pkt


def system(arm, role):
    base = k3.system(role, ARMS[arm]['cap'])
    add = UNSEEN_DOC + ('\n\n' + LEADS_DOC if ARMS[arm]['leads'] else '')
    assert base.count('\n\nYour job:') == 1
    return base.replace('\n\nYour job:', '\n\n' + add + '\n\nYour job:')


def rows(arm, name):
    if arm in ('A0', 'A1'):
        return k3.rows(arm, name)
    D = {}
    f = f'{OUT}/notes_{arm}_{name}.jsonl'
    if os.path.exists(f):
        for l in open(f):
            d = json.loads(l)
            if not all(m['error'] for m in d['writers'].values()):
                D[(d['task'], d['seed'], d['step'])] = d
    return D


def write(arm, name):
    os.makedirs(OUT, exist_ok=True)
    cap = ARMS[arm]['cap']
    kt.MAX_VIEWS = cap
    calls = k3.calls_of(k3.items_of(name))
    todo = [c for c in calls if c not in rows(arm, name)][:int(os.environ.get('KB2_LIMIT', 0)) or None]
    print(f'{arm} {name}: calls {len(calls)}, to do {len(todo)}, views {cap}', flush=True)
    for t, s, p in todo:
        packet(arm, t, s, p)

    def one(c):
        t, s, p = c
        pkt = packet(arm, t, s, p)
        with ThreadPoolExecutor(len(ROLES)) as ex:
            res = list(ex.map(lambda role: (role,) + kt.write(t, pkt, system(arm, role)), ROLES))
        return dict(task=t, seed=s, step=p, arm=arm, cap=cap, notes=[dict(n, role=role) for role, ns, _ in res for n in ns], writers={role: m for role, _, m in res})
    with ThreadPoolExecutor(3) as ex, open(f'{OUT}/notes_{arm}_{name}.jsonl', 'a') as fh:
        for d in ex.map(one, todo):
            fh.write(json.dumps(d) + '\n'); fh.flush()
            w = d['writers']
            print(f'  {d["task"][:30]:30s} s{d["seed"]} step {d["step"]:2d} notes {len(d["notes"])} views {[m["views"] for m in w.values()]} {max(m["secs"] for m in w.values())}s '
                  f'${sum(m["cost"] for m in w.values()):.3f} err {[m["error"] for m in w.values() if m["error"]]}', flush=True)
    summary(arm, name)


def summary(arm, name):
    D = rows(arm, name)
    w = [m for d in D.values() for m in d['writers'].values()]
    if not w:
        print(arm, name, 'no rows'); return
    cap = ARMS[arm]['cap'] if arm in ARMS else k3.ARMS[arm]['cap']
    print(f'{arm} {name}: points {len(D)} | writer calls {len(w)} | notes {sum(len(d["notes"]) for d in D.values())} | views per call mean {statistics.mean(m["views"] for m in w):.1f}, '
          f'at the limit {sum(1 for m in w if m["views"] >= cap)} | wait per point median {statistics.median(max(m["secs"] for m in d["writers"].values()) for d in D.values()):.0f} s, '
          f'max {max(max(m["secs"] for m in d["writers"].values()) for d in D.values()):.0f} s | terra ${sum(m["cost"] for m in w):.2f} (${statistics.mean(m["cost"] for m in w):.3f} per call) | errors {sum(1 for m in w if m["error"])}')


# ------------------------------------------------------------------------------------------------ no model: the index and the classes of the facts
def fact_class(name):
    """{fact id: 'seen' | 'partly' | 'not seen' | 'no cited line found'} by the lines the fact cites; cached"""
    f = f'{OUT}/fact_class_{name}.json'
    if os.path.exists(f):
        return json.load(open(f))
    import hold_judge as hj
    out = {}
    for it in k3.items_of(name):
        if it['kind'] != 'need':
            continue
        tr, fu, V = hj.view(it['task'], it['seed'])
        seen = Seen(it['task'], V, max(it['points']) - 1)
        hit = tot = 0
        for m in re.finditer(rf'({PATH}):(\d+)(?:\s*-\s*(\d+))?', it['where'] or ''):
            ls = seen.lines(m.group(1))
            if ls is None:
                continue
            a, b = int(m.group(2)), int(m.group(3) or m.group(2))
            inf = [x for x in ls[max(0, a - 1):min(len(ls), b, a + 199)] if len(x) >= 15]
            hit += sum(1 for x in inf if x in seen.text); tot += len(inf)
        out[it['id']] = 'no cited line found' if not tot else 'seen' if hit / tot >= .6 else 'partly' if hit / tot >= .2 else 'not seen'
    os.makedirs(OUT, exist_ok=True)
    json.dump(out, open(f, 'w'))
    return out


def index_level(recs, it):
    """2 if an index record cites the lines of the fact (within 15 lines), 1 if it names the fact's file only, else 0"""
    sp = [(m.group(1), int(m.group(2)), int(m.group(3) or m.group(2))) for m in re.finditer(rf'({PATH}):(\d+)(?:-(\d+))?', it['where'] or '')]
    best = 0
    for r in recs:
        t_ = f'{r["file"]}:{r["line"]} ' + r['text']
        for f, a, b in sp:
            basef = os.path.basename(f)
            nums = [int(n) for n in re.findall(re.escape(basef) + r':(\d+)', t_)] + ([r['line']] if (r['file'] or '').endswith(f) and r['line'] else [])
            nums += [int(n) for n in re.findall(r'line (\d+)', r['text'])] if (r['file'] or '').endswith(f) else []
            if any(a - 15 <= n <= b + 15 for n in nums):
                best = 2
            elif best < 1 and ((r['file'] or '').endswith(f) or basef in r['text']):
                best = 1
    return best


def index(name):
    """no model: how the index changes, and whether it cites the lines of each lacking fact (within 15 lines) before and after"""
    import hold_judge as hj
    items = [i for i in k3.items_of(name) if i['kind'] == 'need']
    cl = fact_class(name)
    print(name, 'facts by class:', dict(collections.Counter(cl.values())))
    n0, n1, dr, rg = [], [], [], []
    for t, s, p in k3.calls_of(k3.items_of(name)):
        tr, fu, V = hj.view(t, s)
        seen = Seen(t, V, p - 1)
        a, _ = k2.index2(t, fu, V, p - 1)
        b, _, d = index_unseen(t, fu, V, p - 1, seen)
        n0.append(len(a)); n1.append(len(b)); dr.append(d); rg.append(len(seen.ranges()))
    print(f'points {len(n0)}: index entries before {statistics.mean(n0):.1f}, after {statistics.mean(n1):.1f}; displayed places left out per point {statistics.mean(dr):.1f}; '
          f'files listed as displayed per point {statistics.mean(rg):.1f}')

    level = index_level
    tab = collections.Counter()
    for it in items:
        tr, fu, V = hj.view(it['task'], it['seed'])
        l0 = l1 = 0
        for p in it['points']:
            seen = Seen(it['task'], V, p - 1)
            l0 = max(l0, level(k2.index2(it['task'], fu, V, p - 1)[0], it)); l1 = max(l1, level(index_unseen(it['task'], fu, V, p - 1, seen)[0], it))
        tab[cl[it['id']], 'before', l0] += 1; tab[cl[it['id']], 'after', l1] += 1; tab[cl[it['id']], 'n'] += 1
    for c in ('not seen', 'partly', 'seen', 'no cited line found'):
        if tab[c, 'n']:
            print(f'  facts in code the agent had {c:20s} ({tab[c, "n"]:2d}): index cites the lines before {tab[c, "before", 2]}, after {tab[c, "after", 2]}; the file only before {tab[c, "before", 1]}, after {tab[c, "after", 1]}')


# ------------------------------------------------------------------------------------------------ blinded judge and score
def judge_input(name, parts=3):
    items = k3.items_of(name); V = k2._verdicts()
    arms = [a for a in ('A0', 'U8', 'UL8', 'ULT8') if rows(a, name)]
    rng = random.Random(1207 + sum(map(ord, name)))
    runs = sorted({(i['task'], i['seed']) for i in items if i['kind'] == 'need'})
    key = dict(items={}, needs={}, arms=arms, parts=parts)
    texts = [[] for _ in range(parts)]; load = [0] * parts
    R = {a: rows(a, name) for a in arms}
    for k, (t, s) in enumerate(runs, 1):
        rid = f'r{k:02d}'
        L = [f'## RUN {rid}  task {t}', 'LACKING FACTS of this run:']
        needs = V[(t, s)].get('needs') or []
        for j, n in enumerate(needs, 1):
            key['needs'][f'{t}|{s}|{n["what"]}'] = f'{rid}-N{j}'
            L.append(f'[{rid}-N{j}] {td.clean(n["what"])} (where: {td.clean(str(n.get("where")))})')
        cand = [(p, a, j, n) for p in sorted({p for i in items if (i['task'], i['seed']) == (t, s) for p in i['points']}) for a in arms
                for j, n in enumerate((R[a].get((t, s, p)) or dict(notes=[]))['notes'], 1)]
        rng.shuffle(cand)
        L.append('CANDIDATES:')
        for j, (p, a, idx, n) in enumerate(cand, 1):
            xid = f'{rid}-X{j}'
            key['items'][xid] = dict(task=t, seed=s, step=p, arm=a, idx=idx, role=n['role'])
            L.append(f'- [{xid}] (step {p}) {td.clean(n["fact"])} ({td.clean(n["where"])}) In the command: {td.clean(n["conflict"])}')
        if not cand:
            L.append('- (no candidate was written)')
        L.append('')
        part = load.index(min(load)); load[part] += len(cand) + len(needs)
        texts[part] += L
    for k in range(parts):
        open(f'{OUT}/judge_{name}_input_{k + 1}.md', 'w').write('\n'.join(texts[k]))
    json.dump(key, open(f'{OUT}/judge_{name}_key.json', 'w'))
    print(f'{name}: runs {len(runs)} | candidates {len(key["items"])} by arm {dict(collections.Counter(v["arm"] for v in key["items"].values()))} | parts: ' +
          ', '.join(f'{len(chr(10).join(texts[k]))} chars' for k in range(parts)))


def score(name):
    import glob
    items = k3.items_of(name); need = [i for i in items if i['kind'] == 'need']
    key = json.load(open(f'{OUT}/judge_{name}_key.json'))
    V = {v['id']: v for f in sorted(glob.glob(f'{OUT}/judge_{name}_verdict_*.json')) for v in json.load(open(f))}
    print(f'{name}: candidates {len(key["items"])}, judged {sum(1 for x in key["items"] if x in V)}')
    cl = fact_class(name)
    nid = lambda i: key['needs'].get(f'{i["task"]}|{i["seed"]}|{i["what"]}')
    best = collections.defaultdict(collections.Counter); cnt = collections.defaultdict(collections.Counter)
    for xid, k in key['items'].items():
        v = V.get(xid) or {}
        lab = k3.RANK.get(str(v.get('verdict', 'no')).lower(), 0) if v.get('need') else 0
        cnt[k['arm']]['written'] += 1; cnt[k['arm']]['stated'] += lab == 2; cnt[k['arm']]['near'] += lab == 1
        if v.get('need'):
            best[k['arm']][v['need']] = max(best[k['arm']][v['need']], lab)
    arms = key['arms']
    grp = lambda i: 'not displayed' if cl[i['id']] == 'not seen' else 'other'
    print(f'{"arm":4s} facts stated: all ({len(need)})  not displayed ({sum(1 for i in need if grp(i) == "not displayed")})  other ({sum(1 for i in need if grp(i) == "other")})  decisive ({sum(bool(i["decisive"]) for i in need)})   near (all)   candidates   stating a lacking fact')
    for a in arms:
        st = [i for i in need if best[a][nid(i)] == 2]
        print(f'{a:4s}               {len(st):3d}        {sum(1 for i in st if grp(i) == "not displayed"):3d}                 {sum(1 for i in st if grp(i) == "other"):3d}          {sum(1 for i in st if i["decisive"]):3d}'
              f'            {sum(1 for i in need if best[a][nid(i)] == 1):3d}         {cnt[a]["written"]:4d}       {cnt[a]["stated"]:3d} ({100 * cnt[a]["stated"] / max(1, cnt[a]["written"]):.0f}%)')
    for a in arms[1:]:
        print(f'stated by {a} and not by A0: {[i["id"] for i in need if best[a][nid(i)] == 2 and best["A0"][nid(i)] < 2]} | by A0 and not by {a}: {[i["id"] for i in need if best["A0"][nid(i)] == 2 and best[a][nid(i)] < 2]}')
    if 'UL8' in arms and 'ULT8' in arms:
        print(f'stated by ULT8 and not by UL8: {[i["id"] for i in need if best["ULT8"][nid(i)] == 2 and best["UL8"][nid(i)] < 2]} | by UL8 and not by ULT8: {[i["id"] for i in need if best["UL8"][nid(i)] == 2 and best["ULT8"][nid(i)] < 2]}')
    if name == 'S2':
        old = set(json.load(open(k3.OUT + '/s2_seen_in_s1.json')))
        fr = [i for i in need if i['id'] not in old]
        print(f'the {len(fr)} facts that cite no place of an earlier sample ({sum(1 for i in fr if grp(i) == "not displayed")} of them not displayed), stated (of which not displayed): ' +
              ', '.join(f'{a} {sum(1 for i in fr if best[a][nid(i)] == 2)} ({sum(1 for i in fr if best[a][nid(i)] == 2 and grp(i) == "not displayed")})' for a in arms))
    print()
    for i in need:
        print(f'  {i["id"]} {"D" if i["decisive"] else "-"} {i["type"]} {cl[i["id"]][:9]:9s} {i["task"][:24]:24s} ' + ' '.join(f'{a} {k3.NAME[best[a][nid(i)]]:7s}' for a in arms))
    for a in arms:
        if a in ARMS:
            summary(a, name)


def packets(arm, name):
    """no model: build the packets of an arm and print their sizes"""
    n = []
    for t, s, p in k3.calls_of(k3.items_of(name)):
        n.append((len(packet(arm, t, s, p)), len(k3.packet(t, s, p))))
    print(f'{arm} {name}: packets {len(n)}; chars mean {statistics.mean(a for a, _ in n):.0f} (A0 {statistics.mean(b for _, b in n):.0f}), max {max(a for a, _ in n)}')



# ------------------------------------------------------------------------------------------------ no model: where the writers read
def reading(name):
    """share of the lines the writers read (`src` views, first `cap` per writer) that the agent had displayed before the step,
    and per lacking fact whether a writer opened its cited lines (within 15 lines), by arm"""
    import hold_judge as hj
    arms = [a for a in ('A0', 'U8', 'UL8', 'ULT8') if rows(a, name)]
    cl = fact_class(name)
    runs = {}
    for a in arms:
        tot = hit = 0; nviews = 0; new = 0
        for (t, s, p), d in rows(a, name).items():
            if (t, s) not in runs:
                runs[(t, s)] = hj.view(t, s)
            tr, fu, V = runs[(t, s)]
            seen = Seen(t, V, p - 1)
            for m in d['writers'].values():
                cap = m.get('cap') or (ARMS[a]['cap'] if a in ARMS else 8)
                for v in (m.get('viewed') or [])[:cap]:
                    mm = re.match(r'^src (\S+) (\d+)-(\d+)$', v)
                    if not mm:
                        continue
                    ls = seen.lines(mm.group(1))
                    if ls is None:
                        continue
                    inf = [x for x in ls[int(mm.group(2)) - 1:int(mm.group(3))] if len(x) >= 15]
                    h = sum(1 for x in inf if seen.has(x))
                    tot += len(inf); hit += h; nviews += 1; new += bool(inf) and h / len(inf) < 0.1
        print(f'{a:4s} src views {nviews}: lines read {tot}, displayed by the agent before {100 * hit / max(1, tot):.0f}%; views of mostly new code (<10% displayed) {new} = {100 * new / max(1, nviews):.0f}%')
    items = [i for i in k3.items_of(name) if i['kind'] == 'need']
    print('\ncited lines opened by a writer (within 15 lines), by class of the fact:')
    for c in ('not seen', 'partly', 'seen', 'no cited line found'):
        grp = [i for i in items if cl[i['id']] == c]
        if not grp:
            continue
        line = []
        for a in arms:
            D = rows(a, name)
            k = 0
            for it in grp:
                vw = [v for p in it['points'] for m in (D.get((it['task'], it['seed'], p)) or dict(writers={}))['writers'].values()
                      for v in (m.get('viewed') or [])[:(m.get('cap') or 8)]]
                k += k3.view_level(vw, k3.spans(it['where'])) == 2
            line.append(f'{a} {k}')
        print(f'  {c:20s} ({len(grp):2d}): ' + ', '.join(line))


if __name__ == '__main__':
    cmd = ARGV[0] if ARGV else ''
    if cmd == 'index':
        index(ARGV[1])
    elif cmd == 'packets':
        packets(ARGV[1], ARGV[2])
    elif cmd == 'reading':
        reading(ARGV[1])
    elif cmd == 'write':
        write(ARGV[1], ARGV[2])
    elif cmd == 'leads':
        leads(ARGV[1], ARGV[2])
    elif cmd == 'leads-summary':
        leads_summary(ARGV[1], ARGV[2])
    elif cmd == 'judge-input':
        judge_input(ARGV[1], int(ARGV[2]) if len(ARGV) > 2 else 3)
    elif cmd == 'score':
        score(ARGV[1])
    else:
        print(__doc__)