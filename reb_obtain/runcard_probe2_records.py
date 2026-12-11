#!/usr/bin/env python3
"""runcard_probe2_records.py -- turn the second probe's measurements into run-card records by a fixed template (2026-11-21, docs 8.17).

No model writes anything here. Input: out/runcard_dyn2/<task>/meta2.txt (runcard_probe2.py) and, for the whole-suite line,
out/runcard_dyn/<task>/meta.txt (the first probe). Output: out/runcard_probe2_records.json, four records per task with the
same kinds as the hand-written oracle set (cold / warm / whole / harness), so the replay can swap one for the other.

TEMPLATE, fixed before the measurements were read.
  cold     every `cold` measurement, slowest first: "`cmd` took N seconds"; then which of them are at or over the 30-second
           command limit. Go adds one definitional sentence about `go test -run '^$'`.
  warm     per group, the repeat, the run after a one-line edit and the package's own tests, with the edited file named;
           then which are at or over the limit.
  whole    the first probe's whole-suite commands with their seconds.
  harness  one text for every task, about the agent's command runner. Its four statements were checked on 2026-11-21 with
           the runner function of mini-swe-agent 2.4.2 (scaled limit): `( ... ) &` waits the full limit and the job dies;
           setsid or nohup with all three streams redirected returns at once and the job survives; a `timeout N` wrapper
           is not cut at the limit; a sleep equal to the limit times out.
A measurement is dropped when its exit code is 126 or 127 (command missing). LIMIT counts from 28 seconds, since a command
that takes 28 seconds alone leaves no room for anything else in the same step.
Usage: python3 reb_obtain/runcard_probe2_records.py
"""
import os, re, json, glob, sys
import rc_paths

V2 = '--v2' in sys.argv   # template v2, frozen 2026-11-21 before the 53 unread tasks were probed: exit codes shown, a cargo sentence,
                         # and a two-record set (whole, harness) for tasks the probe has no rule for. Output: runcard_probe2_records_v2.json

ROOT = rc_paths.DATA + '/out'
NEAR = 28
HARNESS = ("The 30-second per-command limit is fixed; a `timeout N` prefix cannot extend it. A command that needs longer must be detached: "
           "`setsid sh -c '<command> > LOG 2>&1; echo $? > STATUS' </dev/null >/dev/null 2>&1 &`, then read STATUS in later steps, sleeping at most 25 seconds per step. "
           "`( <command> > LOG 2>&1 ) &` does not work: the step still waits the full 30 seconds and the job is killed with it.")
LINE = re.compile(r'm group=(\S+) label=(\S+) rc=(-?\d+) seconds=(\d+) timed_out=(\d) cwd=(\S+) cmd=(.*)')


def secs(m):
    s = f'did not finish in {m["seconds"]} seconds' if m['to'] else f'took {m["seconds"]} seconds'
    return s + (f' (exit code {m["rc"]})' if V2 and m['rc'] != 0 and not m['to'] else '')


def where(m):
    return f' (run in `{m["cwd"]}/`)' if m['cwd'] != '.' else ''


def build(task):
    p = f'{ROOT}/runcard_dyn2/{task}/meta2.txt'
    txt = open(p).read() if os.path.exists(p) else ''
    if 'done=' not in txt and not V2:
        return None
    ms = []
    for l in txt.split('\n'):
        m = LINE.match(l)
        if m and m.group(3) not in ('126', '127'):
            ms.append(dict(group=m.group(1), label=m.group(2), rc=int(m.group(3)), seconds=int(m.group(4)), to=m.group(5) == '1',
                           cwd=m.group(6), cmd=m.group(7).strip()))
    edits = {}
    for f in glob.glob(f'{ROOT}/runcard_dyn2/{task}/*.sh'):
        g = os.path.basename(f)[:-3]
        e = re.search(r">> '?([^'\s]+)'? 2>/dev/null", open(f).read())
        if e:
            edits[g] = e.group(1)
    is_go = any(m['cmd'].startswith('go ') for m in ms)
    cold = sorted([m for m in ms if m['label'] == 'cold'], key=lambda m: -m['seconds'])
    over = [m for m in cold if m['seconds'] >= NEAR or m['to']]
    c = 'Measured one command per fresh container at the state the task starts in (2 CPUs): ' + '; '.join(f'`{m["cmd"]}`{where(m)} {secs(m)}' for m in cold) + '. '
    c += ('At or over the 30-second command limit: ' + ', '.join(f'`{m["cmd"]}`' for m in over) + '.' if over
          else 'None of these reaches the 30-second command limit.')
    if is_go:
        c += " `go test -run '^$'` compiles and vets a package's tests without running any, so every `go test` of that package takes at least that long."
    if V2 and any(m['cmd'].startswith('cargo test') and '--no-run' in m['cmd'] for m in ms):
        c += " `cargo test --no-run` compiles a crate's tests without running any, so every `cargo test` of that crate takes at least that long."
    parts, over2 = [], []
    for g in dict.fromkeys(m['group'] for m in ms):
        gm = {m['label']: m for m in ms if m['group'] == g}
        if not any(k in gm for k in ('warm', 'edit', 'suite')):
            continue
        base = gm.get('warm') or gm.get('cold')
        s = f'`{base["cmd"]}`{where(base)}'
        if 'warm' in gm:
            s += f' {secs(gm["warm"])} when repeated'
            if gm['warm']['seconds'] >= NEAR or gm['warm']['to']:
                over2.append(f'`{base["cmd"]}` repeated')
        if 'edit' in gm:
            s += f', and {secs(gm["edit"])[5:] if not gm["edit"]["to"] else secs(gm["edit"])} after a one-line change to `{edits.get(g, "a source file")}`'
            if gm['edit']['seconds'] >= NEAR or gm['edit']['to']:
                over2.append(f'`{base["cmd"]}` after an edit')
        if 'suite' in gm:
            s += f'; the package\'s own tests `{gm["suite"]["cmd"]}` {secs(gm["suite"])}'
            if gm['suite']['seconds'] >= NEAR or gm['suite']['to']:
                over2.append(f'`{gm["suite"]["cmd"]}`')
        parts.append(s)
    w = 'After a first run has completed in the same container: ' + '; '.join(parts) + '. '
    w += ('At or over the 30-second command limit: ' + ', '.join(over2) + '.' if over2 else 'None of these reaches the 30-second command limit.')
    old = []
    op = f'{ROOT}/runcard_dyn/{task}/meta.txt'
    if os.path.exists(op):
        for l in open(op):
            m = re.match(r'cmd\d+ name=(\S+) rc=(\S+) seconds=(\d+) timed_out=(\d) cmd=(.*)', l)
            if m and m.group(1) != 'pytest-collect':
                cmd = re.split(r'\s+(?:2?>|\|)', m.group(5).strip())[0].strip()
                old.append(f'`{cmd}` took {m.group(3)} seconds' + (' and was stopped by the probe' if m.group(4) == '1' else ''))
    h = ('Whole-repository commands, measured one after the other in a single container: ' + '; '.join(old) + '.') if old else 'No whole-repository measurement.'
    if V2 and not ms:
        return [dict(kind='whole', text=h), dict(kind='harness', text=HARNESS)]
    return [dict(kind='cold', text=c), dict(kind='warm', text=w), dict(kind='whole', text=h), dict(kind='harness', text=HARNESS)]


if __name__ == '__main__':
    out = {}
    names = sorted(os.path.basename(d.rstrip('/')) for d in glob.glob(f'{ROOT}/runcard_dyn2/*/'))
    if V2:
        names = sorted(set(names) | set(json.load(open(rc_paths.RUNS + '/heldout63_tasks.json'))))
    for t in names:
        r = build(t)
        if r:
            out[t] = r
    json.dump(dict(note='Run-card records generated by template from runcard_probe2 measurements. No model wrote them.', records=out),
              open(f'{ROOT}/runcard_probe2_records' + ('_v2' if V2 else '') + '.json', 'w'), indent=1)
    print('tasks with records:', len(out))
    for t, rs in out.items():
        print('==', t)
        for r in rs[:3]:
            print(f'   [{r["kind"]}] {r["text"][:520]}')
