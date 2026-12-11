"""step_reread.py -- how many steps of a run go back to lines the agent already asked for, and why (docs 8.50, 2026-12-02).
The agent (mini-swe-agent 2.4.2) is shown at most 10,000 characters of a command's output: the first and the last 5,000, with the rest cut.
Two measures over the None, v4 and hold-only runs of the half task set:
  ranges   a read step asks for line ranges of which at least half were asked for before; split by whether the earlier output was cut, the agent edited
           the file since, or neither.
  content  of the lines a read or search step shows, how many had been shown before; how much of the text these steps produced was cut; how many steps
           return to the files of a cut step within two steps.
Usage: python3 reb_obtain/step_reread.py
"""
import os, sys, json, re, collections, statistics as st
sys.argv = ['x']
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import rc_paths
import heldout_tally as ht
import traj_dump as td
import hold_notes as hn
import hold_notes2 as h2
R = rc_paths.RUNS
HO = json.load(open(R + '/half_heldout10_tasks.json')); DEV = json.load(open(R + '/half_dev13_tasks.json'))
ARMS = [('None', [('tho_deepswe_none_seed', HO, (1, 2)), ('t_deepswe_none_seed', DEV, (1, 2))]),
        ('v4 page', [('thov4_deepswe_reb_seed', HO, (1, 2)), ('v4_deepswe_reb_seed', DEV, (1, 2))]),
        ('hold only', [('pl_deepswe_reb_seed', HO, (1, 2)), ('pl_deepswe_reb_seed', DEV, (1, 2, 3))])]
HEREDOC = re.compile(r"<<-?\s*['\"]?(\w+)['\"]?.*?\n\1\b", re.S)
SED = re.compile(r"sed\s+-n\s+['\"]?(\d+),(\d+)p['\"]?\s+([^\s;|&)'\"]+)")
NLSED = re.compile(r"nl\s+-ba\s+([^\s;|&)'\"]+)\s*\|\s*sed\s+-n\s+['\"]?(\d+),(\d+)p")
CAT = re.compile(r"(?:^|[;&|(\s])cat\s+(?!<<|>)([^\s;|&<>)'\"]+)")
HEAD = re.compile(r"\bhead\s+-(?:n\s*)?(\d+)\s+([^\s;|&)'\"]+)")
TEST = re.compile(r"\b(pytest|go\s+(?:test|build|vet)|cargo\s+(?:test|build|check|clippy)|(?:npm|pnpm|yarn|bun)\s+(?:run\s+)?(?:test|build|lint|typecheck|tsc)|vitest|jest|mocha|tsc\b|deno\s+test|make\s+\w+|tox\b|ruff|mypy|"
                  r"python3?\s+-m\s+(?:pytest|unittest)|node\s+--test|gofmt|golangci)")
SEARCH = re.compile(r"\b(grep|rg|git\s+grep|find|ls|git\s+(?:log|show|status|ls-files)|go\s+doc|go\s+list|wc)\b")
GITDIFF = re.compile(r"\bgit\s+(?:diff|status)\b")


def reads(cmd):
    c = HEREDOC.sub(' ', cmd)
    out = []
    for m in NLSED.finditer(c): out.append((m.group(1), int(m.group(2)), int(m.group(3))))
    c2 = NLSED.sub(' ', c)
    for m in SED.finditer(c2): out.append((m.group(3), int(m.group(1)), int(m.group(2))))
    for m in CAT.finditer(c2):
        if '/' in m.group(1) or '.' in m.group(1): out.append((m.group(1), 1, 400))
    for m in HEAD.finditer(c2): out.append((m.group(2), 1, int(m.group(1))))
    return [(f.lstrip('./'), a, b) for f, a, b in out if not f.startswith(('/tmp', '$', '-')) and b >= a]


def overlap(a, b, spans):
    cov = set()
    for x, y in spans:
        lo, hi = max(a, x), min(b, y)
        if lo <= hi: cov.update(range(lo, hi + 1))
    return len(cov)


def analyse(task, tr):
    fu, steps = td.load(tr)
    steps = [s for s in steps if s['calls']]
    seen = collections.defaultdict(list)        # file -> [(a, b, step, was_cut)]
    edited = {}                                  # file -> step of the last edit
    scripts = {}
    r = collections.Counter(steps=len(steps)); first_edit = None; rows = []
    for i, s in enumerate(steps, 1):
        cmd = '\n'.join(c['cmd'] for c in s['calls'])
        outs = [c.get('out') or '' for c in s['calls']]
        cut = any('"elided_chars"' in o for o in outs)
        el = sum(int(m.group(1)) for o in outs for m in re.finditer(r'"elided_chars":\s*(\d+)', o))
        to = any(c.get('to') for c in s['calls'])
        rc = max([c.get('rc') or 0 for c in s['calls']] + [0])
        if hn.HOLD_MARK in cmd:
            r['held'] += 1; continue
        o, n = h2.writes(task, cmd, scripts)
        src = [f for f in list(o) + list(n) if not f.startswith('/tmp')]
        rd = reads(cmd)
        kind = 'edit' if src else 'test' if TEST.search(HEREDOC.sub(' ', cmd)) else 'read' if rd else 'search' if SEARCH.search(cmd) or GITDIFF.search(cmd) else 'other'
        r[kind] += 1; r['cut'] += cut; r['elided'] += el; r['timeout'] += to
        if kind == 'edit':
            first_edit = first_edit or i
            r['edit failed'] += rc != 0
            for f in src: edited[f.lstrip('./')] = i
        if kind == 'read' or (rd and kind in ('test', 'search')):
            tot = ov = 0; why = collections.Counter()
            for f, a, b in rd:
                n_ = b - a + 1; tot += n_
                prev = seen.get(f) or []
                k = overlap(a, b, [(x, y) for x, y, _, _ in prev])
                if k:
                    ov += k
                    cut_before = any(c_ for x, y, st_, c_ in prev if max(a, x) <= min(b, y))
                    last_seen = max(st_ for x, y, st_, c_ in prev if max(a, x) <= min(b, y))
                    why['own edit' if edited.get(f, 0) > last_seen else 'cut' if cut_before else 'plain'] += k
            if kind == 'read' and tot and ov / tot >= 0.5:
                w = why.most_common(1)[0][0]
                r['reread'] += 1; r['reread ' + w] += 1; r['reread after first edit'] += bool(first_edit)
                r['reread lines'] += ov
            if kind == 'read' and GITDIFF.search(cmd): r['git diff'] += 1
        for f, a, b in rd: seen[f].append((a, b, i, cut))
        if kind == 'read':
            r['read lines asked'] += sum(b - a + 1 for f, a, b in rd)
            r['read before first edit'] += not first_edit
    r['first edit'] = first_edit or 0
    return r


if __name__ == '__main__':
    out = {}
    for name, parts in ARMS:
        rs = []
        for run, tasks, seeds in parts:
            for s in seeds:
                for t in tasks:
                    tr = ht.latest(f'{run}{s}', t)
                    if tr:
                        try: rs.append(analyse(t, tr))
                        except Exception as e: print('skip', run, s, t, type(e).__name__)
        out[name] = rs
        m = lambda k: st.mean(x[k] for x in rs)
        print(f'\n{name}: {len(rs)} runs, steps per run {m("steps"):.1f}')
        print(f'   by kind: read {m("read"):.1f}, search {m("search"):.1f}, edit {m("edit"):.1f}, test or build {m("test"):.1f}, other {m("other"):.1f}')
        print(f'   reads before the first edit {m("read before first edit"):.1f}; first edit at step {m("first edit"):.1f}')
        print(f'   reads that go back to lines already asked for: {m("reread"):.1f} per run ({100 * sum(x["reread"] for x in rs) / sum(x["steps"] for x in rs):.0f}% of all steps); '
              f'of these: earlier output was cut {m("reread cut"):.1f}, the agent had edited the file since {m("reread own edit"):.1f}, neither {m("reread plain"):.1f}; after the first edit {m("reread after first edit"):.1f}')
        print(f'   steps whose output was cut {m("cut"):.1f} per run ({100 * sum(x["cut"] for x in rs) / sum(x["steps"] for x in rs):.0f}% of steps), characters cut per run {m("elided"):.0f}; '
              f'timeouts {m("timeout"):.2f}; edits that failed {m("edit failed"):.2f}')


def shown_text(o):
    try:
        d = json.loads(o)
    except Exception:
        return o, 0
    if 'output' in d:
        return str(d.get('output') or ''), 0
    return str(d.get('output_head') or '') + '\n' + str(d.get('output_tail') or ''), int(d.get('elided_chars') or 0)


def analyse2(task, tr):
    """content-based: of the lines a read step shows, how many had been shown before; and how much of what was asked for was never shown at all"""
    fu, steps = td.load(tr)
    steps = [s for s in steps if s['calls']]
    seen = set(); scripts = {}
    r = collections.Counter(steps=len(steps)); first_edit = None
    last_cut_step = -99
    for i, s in enumerate(steps, 1):
        cmd = '\n'.join(c['cmd'] for c in s['calls'])
        if hn.HOLD_MARK in cmd: continue
        txt = ''; el = 0
        for c in s['calls']:
            t_, e_ = shown_text(c.get('out') or ''); txt += t_ + '\n'; el += e_
        lines = {l.strip() for l in txt.split('\n') if len(l.strip()) >= 25}
        o, n = h2.writes(task, cmd, scripts)
        src = [f for f in list(o) + list(n) if not f.startswith('/tmp')]
        rd = reads(cmd)
        plain = HEREDOC.sub(' ', cmd)
        kind = 'edit' if src else 'test' if TEST.search(plain) else 'read' if rd else 'search' if SEARCH.search(cmd) or GITDIFF.search(cmd) else 'other'
        if kind == 'edit': first_edit = first_edit or i
        if kind in ('read', 'search'):
            r['look steps'] += 1; r['look chars shown'] += len(txt); r['look chars cut'] += el; r['look steps cut'] += el > 0
            if lines:
                f = len(lines & seen) / len(lines)
                if f >= 0.5:
                    r['mostly already shown'] += 1; r['mostly already shown, after first edit'] += bool(first_edit)
                elif f <= 0.1: r['all new'] += 1
                else: r['mixed'] += 1
            # a look step right after a cut step that asks for the same files again in smaller pieces
            if i - last_cut_step <= 2 and rd and any(f_ in last_cut_files for f_, _, _ in rd):
                r['follow-up of a cut look'] += 1
            if el > 0:
                last_cut_step = i; last_cut_files = {f_ for f_, _, _ in rd}
        seen |= lines
    return r


if __name__ == '__main__':
    print('\n\n==== content-based check ====')
    for name, parts in ARMS:
        rs = []
        for run, tasks, seeds in parts:
            for s in seeds:
                for t in tasks:
                    tr = ht.latest(f'{run}{s}', t)
                    if tr:
                        try: rs.append(analyse2(t, tr))
                        except Exception as e: print('skip', run, s, t, type(e).__name__, str(e)[:60])
        m = lambda k: st.mean(x[k] for x in rs)
        S = lambda k: sum(x[k] for x in rs)
        print(f'{name}: {len(rs)} runs | steps that read or search {m("look steps"):.1f} per run, of which output cut {m("look steps cut"):.1f} | of the text these steps produced, {100 * S("look chars cut") / max(1, S("look chars cut") + S("look chars shown")):.0f}% was cut and never reached the agent in that step')
        print(f'    look steps by what they showed: all new {m("all new"):.1f}, mixed {m("mixed"):.1f}, mostly lines already shown earlier {m("mostly already shown"):.1f} (after the first edit {m("mostly already shown, after first edit"):.1f}) | look steps that return to the files of a cut step within two steps {m("follow-up of a cut look"):.1f}')
