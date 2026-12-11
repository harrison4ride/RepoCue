#!/usr/bin/env python3
"""Covering tests (class structural-nonlocal, slot covering_tests): for every source file, the test files that
name it, by naming convention (test_x.py, x_test.go, x.test.ts, x.spec.ts, x_test.rs, test/x.*) and by a word grep
of the file stem across the test tree (chunks of 150 stems per git grep). One entry per task: {source: [tests]}.
Usage: covering_tests.py deepswe|pro [TASK ...]
"""
import re, sys, os, json, collections
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import *  # noqa
from families import stem, GREP_LINE  # noqa

IMPORT_LINE = re.compile(r"^\s*(import|from)\s|\brequire\(|\bimport\(|^\s*use\s|^\s*#include|^\s*(mod|pub mod)\s|^\s*\"[\w./-]+\"\s*$")

def run_task(t):
    repo, base, task = t["repo"], t["base"], t["task"]
    E = Entries(task, base, "covering")
    files = ls_tree(repo, base)
    src = [f for f in files if is_code(f) and not is_test(f) and not is_doc(f) and not skip(f)]
    tests = [f for f in files if is_test(f) and is_code(f) and not skip(f)]
    if not src or not tests: return E.write()
    cover = collections.defaultdict(collections.Counter)
    by_stem = collections.defaultdict(list); all_by_stem = collections.defaultdict(list)
    for f in src:
        st = stem(f)
        if len(st) >= 3: all_by_stem[st].append(f)
        if len(st) >= 4 and st.lower() not in GENERIC_STEMS: by_stem[st].append(f)
    # naming convention (exact stem match, generic stems included: config.py <-> test_config.py)
    tstems = {}
    for tf in tests:
        b = tf.rsplit("/", 1)[-1]
        core = re.sub(r"^test_|_test$|\.(test|spec)$|^test", "", stem(b))
        tstems.setdefault(core, []).append(tf)
    for st, srcs in all_by_stem.items():
        for tf in tstems.get(st, []):
            for f in srcs: cover[f][tf] += 5
    # word grep in chunks
    raw = []
    stems = sorted(by_stem)
    for i in range(0, len(stems), 150):
        chunk = stems[i:i + 150]
        pat = r"\b(" + "|".join(re.escape(s) for s in chunk) + r")\b"
        rc, out = git(repo, "grep", "-n", "-I", "-w", "-E", "-e", pat, base, "--", *tests[:4000], timeout=600)
        raw.append(out[:300_000])
        for line in out.splitlines():
            m = GREP_LINE.match(line)
            if not m: continue
            path, text = m.group(1), m.group(3)
            # v2 (2026-10-23): a grep hit counts only on an import-like line. A test that merely enumerates module
            # names (skrub/tests/test_docstrings.py lists every module for numpydoc checks) is not a covering test;
            # the pilot page sent the agent to it instead of the module doctest.
            if not IMPORT_LINE.search(text): continue
            for s in chunk:
                if re.search(r"\b" + re.escape(s) + r"\b", text):
                    for f in by_stem[s]: cover[f][path] += 1
    content = {f: [p for p, _ in c.most_common(6)] for f, c in sorted(cover.items())}
    E.add("structural-nonlocal", "covering_tests", {"n_source": len(src), "n_tests": len(tests), "map": content},
          f"git grep -n -w -E -e '(<source stems>)' {base[:12]} -- <test files> ; naming convention test_x/x_test/x.test", "\n".join(raw))
    return E.write()

if __name__ == "__main__":
    bench = sys.argv[1]; only = set(sys.argv[2:])
    for t in [t for t in all_tasks(bench) if not only or t["task"] in only]:
        t0 = time.time()
        try: n = run_task(t)
        except Exception as e: n = f"ERROR {e}"
        print(f"{t['task']}\t{n}\t{time.time()-t0:.0f}s", flush=True)
