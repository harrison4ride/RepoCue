#!/usr/bin/env python3
"""runcard_probe2.py -- second container probe: cost of the narrow commands an agent runs, cold and warm (2026-11-21, docs 8.17).

The first probe (reb_probe.sh) times only the whole-suite commands, one after another in one container, so a later command
inherits the caches of an earlier one. This probe times narrow commands, each group in a FRESH container (the cache state
the agent has at step 0), with the task's own limits (2 CPUs, 8 GB), network off. No model call. Nothing here reads a
trajectory: the commands come from fixed rules per ecosystem, the task's page ("Where this task lands" file names, which
exist before the run) and the repository at the base commit.

Usage: python3 reb_obtain/runcard_probe2.py TASK [TASK ...] [--keep-image] [--jobs N]
Output: out/runcard_dyn2/<task>/meta2.txt   lines  m group=<g> label=<cold|warm|edit|suite> rc=<rc> seconds=<s> timed_out=<0|1> cwd=<dir> cmd=<cmd>
        out/runcard_dyn2/<task>/g<k>.sh, g<k>-<label>.log

RULES (v1: go and node at the repository root, used for the first ten tasks; v2 below in groups_for adds python, rust and sub-directory projects).
  where-files  paths at the head of the bullets under "Where this task lands" in out/reb_pages_v4/<task>.md that exist at base
  go     P = package directories of the non-test .go where-files, page order, at most 3 ("." when there are none)
         group build     cold `go build ./...`; warm: the same again
         group pkg<i>    cold `go test -run '^$' -count=1 <P_i>` (compiles the package's tests and vets, runs no test);
                         warm: again; edit: append one comment line to the where-file of P_i, again; suite: `go test -count=1 <P_i>`
         group vet       cold `go vet <P_1>`
         group race      cold `go test -race -run '^$' -count=1 <P_1>`; warm: again
  node   W = nearest directory above the first where-file that holds a package.json; PM = packageManager of the root package.json
         group typecheck  the first script present among typecheck, type-check, test-type, lint:tsc, check-types, tsc
                          (else `npx tsc --noEmit` when W has a tsconfig.json): cold, warm, edit (comment line appended to the first where-file)
         group lint       script lint (else lint:eslint): cold, warm
         group format     the first script present among test-format, format:check, lint:prettier, prettier:check, check-format: cold
         group onetest    runner by dependency or script text (vitest, ava, jest, mocha) on one test file: a test the covering
                          record maps to a where-file, else the first test file under W: cold, warm
  caps   cold 900 s, others 300 s. Each group starts from a fresh container of the task image.
"""
import sys, os, re, json, time, subprocess, shlex
from concurrent.futures import ThreadPoolExecutor
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import ROOT, all_tasks, ls_tree, show, is_test  # noqa

OUT = f'{ROOT}/out/runcard_dyn2'
PAGES = f'{ROOT}/out/reb_pages_v4'
ARGS = sys.argv[1:]
KEEP = '--keep-image' in ARGS
JOBS = int(ARGS[ARGS.index('--jobs') + 1]) if '--jobs' in ARGS else 3
ONLY = [a for i, a in enumerate(ARGS) if not a.startswith('--') and (i == 0 or ARGS[i - 1] != '--jobs')]
FLOOR_GB = 150


def free_gb(path='/home'):
    s = os.statvfs(path)
    return s.f_bavail * s.f_frsize / 1e9


def sh(cmd, timeout=None):
    r = subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=timeout, errors='ignore')
    return r.returncode, (r.stdout + r.stderr)


def where_files(task, files):
    p = f'{PAGES}/{task}.md'
    if not os.path.exists(p):
        return []
    out, on = [], False
    for line in open(p):
        s = line.strip()
        if s and not s.startswith('- ') and s.endswith(':'):
            on = s.startswith('Where this task lands')
        elif on and s.startswith('- '):
            m = re.match(r'- ([\w@+./-]+?)(?::\d+(?:-\d+)?)?: ', s)
            if m and m.group(1) in files and m.group(1) not in out:
                out.append(m.group(1))
    return out


def q(s):
    return shlex.quote(s)


def nearest(files, f, markers):
    """nearest directory above file f that holds one of the marker files; '' = repository root; None = not found"""
    d = os.path.dirname(f)
    while True:
        if any(((d + '/' if d else '') + m) in files for m in markers):
            return d
        if not d:
            return None
        d = os.path.dirname(d)


def groups_for(t):
    """Rules v2 (2026-11-21, frozen before the 53 unread tasks were probed). v1 handled go and node at the repository root;
    v2 adds python and rust and takes the project directory from the nearest marker file above the where-files."""
    files = set(ls_tree(t['repo'], t['base']))
    wf = where_files(t['task'], files)
    G = []
    # ---- go: module directory = nearest go.mod above the .go where-files (repository root when there are none)
    gsrc = [f for f in wf if f.endswith('.go') and not f.endswith('_test.go')]
    gm = next((nearest(files, f, ['go.mod']) for f in gsrc if nearest(files, f, ['go.mod']) is not None), '' if 'go.mod' in files else None)
    if gm is not None:
        cwd = gm or '.'
        pk = []
        for f in gsrc:
            if nearest(files, f, ['go.mod']) != gm:
                continue
            d = os.path.relpath(os.path.dirname(f) or '.', cwd)
            pth = '.' if d == '.' else './' + d
            if pth not in [x[0] for x in pk]:
                pk.append((pth, os.path.relpath(f, cwd)))
        pk = pk[:3] or [('.', None)]
        G.append(('build', cwd, [('cold', 900, 'go build ./...', None), ('warm', 300, 'go build ./...', None)]))
        for i, (pth, f) in enumerate(pk, 1):
            c = f"go test -run '^$' -count=1 {pth}"
            steps = [('cold', 900, c, None), ('warm', 300, c, None)]
            if f:
                steps.append(('edit', 300, c, f"printf '\\n// probe edit\\n' >> {q(f)}"))
            steps.append(('suite', 300, f'go test -count=1 {pth}', None))
            G.append((f'pkg{i}', cwd, steps))
        G.append(('vet', cwd, [('cold', 900, f'go vet {pk[0][0]}', None)]))
        c = f"go test -race -run '^$' -count=1 {pk[0][0]}"
        G.append(('race', cwd, [('cold', 900, c, None), ('warm', 300, c, None)]))
    # ---- node: W = nearest package.json above the first js/ts where-file (repository root when there is none)
    nsrc = [f for f in wf if re.search(r'\.(ts|tsx|js|jsx|mjs|cjs|vue|svelte)$', f)]
    first = nsrc[0] if nsrc else None
    w = nearest(files, first, ['package.json']) if first else ('' if 'package.json' in files else None)
    if w is not None:
        root = json.loads(show(t['repo'], t['base'], 'package.json') or '{}') if 'package.json' in files else {}
        pm = (root.get('packageManager') or 'npm').split('@')[0] or 'npm'
        pj = json.loads(show(t['repo'], t['base'], (w + '/' if w else '') + 'package.json') or '{}')
        scripts = pj.get('scripts') or {}
        deps = ' '.join(list((pj.get('devDependencies') or {}).keys()) + list((pj.get('dependencies') or {}).keys())
                        + list((root.get('devDependencies') or {}).keys())) + ' ' + ' '.join(str(v) for v in scripts.values())
        cwd = w or '.'
        edit = f"printf '\\n// probe edit\\n' >> {q(os.path.relpath(first, cwd))}" if first and re.search(r'\.(ts|tsx|js|jsx|mjs|cjs)$', first) else None
        tc = next((x for x in ('typecheck', 'type-check', 'test-type', 'lint:tsc', 'check-types', 'tsc') if x in scripts), None)
        c = f'{pm} run {tc}' if tc else ('npx tsc --noEmit' if ((w + '/' if w else '') + 'tsconfig.json') in files else None)
        if c:
            G.append(('typecheck', cwd, [('cold', 900, c, None), ('warm', 300, c, None)] + ([('edit', 300, c, edit)] if edit else [])))
        ln = next((x for x in ('lint', 'lint:eslint') if x in scripts), None)
        if ln:
            G.append(('lint', cwd, [('cold', 900, f'{pm} run {ln}', None), ('warm', 300, f'{pm} run {ln}', None)]))
        fm = next((x for x in ('test-format', 'format:check', 'lint:prettier', 'prettier:check', 'check-format') if x in scripts), None)
        if fm:
            G.append(('format', cwd, [('cold', 900, f'{pm} run {fm}', None)]))
        runner = next((r for r in ('vitest', 'ava', 'jest', 'mocha') if re.search(r'\b' + r + r'\b', deps)), None)
        tf = covered(t, nsrc, files, w, r'\.(ts|tsx|js|jsx|mjs|cjs)$')
        if runner and tf:
            rel = os.path.relpath(tf[0], cwd)
            c = {'vitest': f'npx vitest run {q(rel)}', 'ava': f'npx ava {q(rel)}', 'jest': f'npx jest {q(rel)}', 'mocha': f'npx mocha {q(rel)}'}[runner]
            G.append(('onetest', cwd, [('cold', 900, c, None), ('warm', 300, c, None)]))
    # ---- python: project directory = nearest pyproject.toml / setup.py / setup.cfg above the .py where-files
    PYM = ['pyproject.toml', 'setup.py', 'setup.cfg']
    psrc = [f for f in wf if f.endswith('.py') and not is_test(f)]
    pr = next((nearest(files, f, PYM) for f in psrc if nearest(files, f, PYM) is not None), '' if any(m in files for m in PYM) else None)
    if pr is not None:
        cwd = pr or '.'
        tfs = covered(t, psrc, files, pr, r'\.py$', k=3)
        for i, tf in enumerate(tfs, 1):
            c = f'python -m pytest -q -p no:cacheprovider {q(os.path.relpath(tf, cwd))}'
            steps = [('cold', 900, c, None), ('warm', 300, c, None)]
            if psrc:
                steps.append(('edit', 300, c, f"printf '\\n# probe edit\\n' >> {q(os.path.relpath(psrc[0], cwd))}"))
            G.append((f'onetest{i}', cwd, steps))
        G.append(('collect', cwd, [('cold', 900, 'python -m pytest --collect-only -q -p no:cacheprovider', None)]))
    # ---- rust: crates = nearest Cargo.toml above the .rs where-files (workspace root when there are none)
    rsrc = [f for f in wf if f.endswith('.rs')]
    if 'Cargo.toml' in files or any(nearest(files, f, ['Cargo.toml']) is not None for f in rsrc):
        crates = []
        for f in rsrc:
            d = nearest(files, f, ['Cargo.toml'])
            if d is None:
                continue
            m = re.search(r'\[package\][^\[]*?\bname\s*=\s*"([^"]+)"', show(t['repo'], t['base'], (d + '/' if d else '') + 'Cargo.toml') or '', re.S)
            if m and m.group(1) not in [c[0] for c in crates]:
                crates.append((m.group(1), f))
        crates = crates[:3]
        G.append(('build', '.', [('cold', 900, 'cargo build', None), ('warm', 300, 'cargo build', None)]))
        for i, (name, f) in enumerate(crates, 1):
            c = f'cargo test -p {name} --no-run'
            G.append((f'crate{i}', '.', [('cold', 900, c, None), ('warm', 300, c, None),
                                        ('edit', 300, c, f"printf '\\n// probe edit\\n' >> {q(f)}"), ('suite', 300, f'cargo test -p {name}', None)]))
        if crates:
            G.append(('check', '.', [('cold', 900, f'cargo check -p {crates[0][0]}', None)]))
    return G


def covered(t, src, files, root, ext, k=1):
    """up to k test files: tests the covering record maps to the where-files, else the first test files under the project directory"""
    pre = root + '/' if root else ''
    out = []
    cov = f'{ROOT}/out/reb_static/covering.{t["task"]}.jsonl'
    if os.path.exists(cov):
        for l in open(cov):
            mp = (json.loads(l).get('content') or {}).get('map') or {}
            for f in src:
                for x in mp.get(f, []):
                    if x.startswith(pre) and x in files and re.search(ext, x) and x not in out and os.path.basename(x) not in ('__init__.py', 'conftest.py'):
                        out.append(x)
                        break
    if not out:
        out = [f for f in sorted(files) if f.startswith(pre) and is_test(f) and re.search(ext, f) and 'node_modules' not in f
               and os.path.basename(f) not in ('__init__.py', 'conftest.py')][:1]
    return out[:k]


def script(g, cwd, steps):
    L = ['#!/bin/bash', 'cd /app 2>/dev/null || cd /testbed || exit 9', f'cd {q(cwd)} || exit 8', 'M=/reb_out/meta2.txt']
    for label, to, cmd, pre in steps:
        if pre:
            L.append(pre + ' 2>/dev/null')
        L += [f'F=/reb_out/{g}-{label}.log; t0=$(date +%s.%N)',
              f'timeout -k 20 {to} bash -lc {q(cmd)} > "$F" 2>&1; rc=$?',
              "dt=$(python3 -c \"import sys;print(round(float(sys.argv[1])-float(sys.argv[2])))\" $(date +%s.%N) $t0 2>/dev/null || echo $(( $(date +%s) - ${t0%.*} )))",
              'if [ "$(wc -c < "$F")" -gt 60000 ]; then tail -c 40000 "$F" > "$F.t" && mv "$F.t" "$F"; fi',
              f'echo "m group={g} label={label} rc=$rc seconds=$dt timed_out=$([ $rc -eq 124 ] && echo 1 || echo 0) cwd={cwd} cmd={cmd}" >> "$M"']
    return '\n'.join(L) + '\n'


def run_task(t):
    task, img = t['task'], t['image']
    d = f'{OUT}/{task}'
    os.makedirs(d, exist_ok=True)
    if os.path.exists(f'{d}/meta2.txt') and 'done=' in open(f'{d}/meta2.txt').read():
        return f'{task}: already done'
    while free_gb() < FLOOR_GB:
        print(f'{task}: waiting, free disk below {FLOOR_GB}G', flush=True); time.sleep(120)
    try:
        G = groups_for(t)
    except Exception as e:
        return f'{task}: group rules failed: {type(e).__name__} {e}'
    if not G:
        return f'{task}: no go or node groups'
    open(f'{d}/meta2.txt', 'w').write(f'task={task}\nimage={img}\ngroups={",".join(g for g, _, _ in G)}\n')
    t0 = time.time()
    present_before = sh(f'docker image inspect {img} > /dev/null 2>&1')[0] == 0   # someone else may be using it: then never remove it
    rc, out = sh(f'docker pull -q {img}', timeout=2400)
    for wait in (60, 180, 300):          # the public registry rate-limits parallel pulls
        if rc == 0 or 'toomanyrequests' not in out:
            break
        time.sleep(wait)
        rc, out = sh(f'docker pull -q {img}', timeout=2400)
    if rc != 0:
        open(f'{d}/meta2.txt', 'a').write(f'pull_failed={out[-300:]!r}\n')
        return f'{task}: pull failed'
    pull_s = time.time() - t0
    for g, cwd, steps in G:
        open(f'{d}/{g}.sh', 'w').write(script(g, cwd, steps))
        name = f'reb2_{task[:36]}_{g}'
        cmd = (f'docker run --rm --network none --cpus 2 --memory 8g --entrypoint bash --name {name} '
               f'-v {d}:/reb_out {img} /reb_out/{g}.sh')
        try:
            rc, out = sh(cmd, timeout=sum(s[1] for s in steps) + 300)
        except subprocess.TimeoutExpired:
            sh(f'docker rm -f {name}'); rc = 124
        open(f'{d}/meta2.txt', 'a').write(f'group_done={g} rc={rc}\n')
    open(f'{d}/meta2.txt', 'a').write(f'image_present_before={int(present_before)}\npull_s={pull_s:.0f} total_s={time.time() - t0:.0f}\ndone={time.strftime("%FT%TZ", time.gmtime())}\n')
    if not KEEP and not present_before:
        # only an image this run pulled itself; no -f, so docker refuses when a container or child image of another run uses it
        subprocess.Popen(['docker', 'rmi', img], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return f'{task}: done in {time.time() - t0:.0f}s, groups {len(G)}'


if __name__ == '__main__':
    tasks = [t for t in all_tasks('deepswe') if t['task'] in ONLY and t.get('image')]
    print(f'tasks {len(tasks)}, parallel {JOBS}, free disk {free_gb():.0f}G', flush=True)
    if '--dry' in ARGS:
        for t in tasks:
            print('==', t['task'])
            for g, cwd, steps in groups_for(t):
                for label, to, cmd, pre in steps:
                    print(f'   {g:10s} {label:5s} cwd={cwd:22s} {cmd}' + (f'   [pre: {pre}]' if pre else ''))
        sys.exit(0)
    with ThreadPoolExecutor(JOBS) as ex:
        for r in ex.map(run_task, tasks):
            print(r, flush=True)
    print('ALL DONE', flush=True)
