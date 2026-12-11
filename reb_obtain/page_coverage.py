"""Gold-file coverage of a page's L1 'where it lands' lists (2026-10-25: measure authoring by whether the files the
gold patch changes are named on the page, not by pass rate).
gold files: DeepSWE tasks/<task>/solution/solution.patch; Pro pro_gold.jsonl `patch`. Source files only (tests, docs,
changelogs, fixtures, lockfiles dropped). Page files: every path-looking token on the page (contains '/' or ends with a
code extension) that exists in the gold-patch universe or looks like a repo path.
Usage: page_coverage.py BENCH(deepswe|pro) PAGES_DIR [PAGES_DIR2 ...] [--tasks FILE.json] -> table per task + totals"""
import re, sys, os, json, glob
import rc_paths
R = rc_paths.DATA; T = rc_paths.DEEPSWE + "/tasks"
NOISE = re.compile(r"(^|/)(tests?|testing|__tests__|spec|specs|docs?|doc|changelogs?|changeset|\.changeset|fixtures?|examples?|benches?|benchmarks?)(/|$)|\.(md|rst|txt|lock|json|yaml|yml|toml|cfg|ini|snap|svg|png|po)$|CHANGELOG|package-lock|pnpm-lock|yarn\.lock|_test\.(go|rs|py|ts|js)$|\.test\.(ts|js|tsx)$|\.spec\.(ts|js)$|test_[^/]*\.py$|_tests?\.(py|js|rb)$")
def gold_files(bench, task):
    if bench == "deepswe":
        p = f"{T}/{task}/solution/solution.patch"
        if not os.path.exists(p): return None
        txt = open(p, errors="ignore").read()
    else:   # pro_v2 (v1 Pro data was deleted on 2026-11-05)
        txt = None
        for l in open(f"{R}/pro_v2_tasks.jsonl"):
            g = json.loads(l)
            if g["instance_id"] == task: txt = g["patch"]; break
        if txt is None: return None
    files = re.findall(r"^\+\+\+ b/(\S+)", txt, re.M) or re.findall(r"^diff --git a/(\S+) b/", txt, re.M)
    return sorted(set(f for f in files if not NOISE.search(f)))
PATH = re.compile(r"[\w.-]+(?:/[\w.-]+)+")
def page_files(path):
    txt = open(path).read()
    return set(m.group(0).rstrip(".,:;)") for m in PATH.finditer(txt))
def main():
    bench = sys.argv[1]; args = sys.argv[2:]; dirs = []
    skip = False
    for i, a in enumerate(args):
        if skip: skip = False; continue
        if a in ("--tasks", "--json"): skip = True; continue
        if not a.startswith("--"): dirs.append(a)
    tasks = None
    if "--tasks" in sys.argv: tasks = json.load(open(sys.argv[sys.argv.index("--tasks") + 1]))
    if tasks is None:
        tasks = sorted(set(os.path.basename(f)[:-3] for d in dirs for f in glob.glob(f"{d}/*.md")))
    tot = {d: [0, 0, 0, 0] for d in dirs}   # covered files, gold files, tasks with >=1 hit, tasks scored
    rows = []
    for t in tasks:
        g = gold_files(bench, t)
        if not g: continue
        cells = []
        for d in dirs:
            p = f"{d}/{t}.md"
            if not os.path.exists(p): cells.append("·"); continue
            pf = page_files(p); hit = [f for f in g if f in pf or any(x.endswith("/" + f) or f.endswith("/" + x) for x in pf if len(x) > 8)]
            tot[d][0] += len(hit); tot[d][1] += len(g); tot[d][2] += bool(hit); tot[d][3] += 1
            cells.append(f"{len(hit)}/{len(g)}")
        rows.append((t, g, cells))
    print(f"task | gold src files | " + " | ".join(os.path.basename(d) for d in dirs))
    for t, g, cells in rows: print(f"{t[:44]:44s} | {len(g):2d} | " + " | ".join(f"{c:>5s}" for c in cells))
    for d in dirs:
        c, n, th, ts = tot[d]; print(f"TOTAL {os.path.basename(d)}: files {c}/{n} = {c/max(n,1):.0%}; tasks with >=1 gold file named {th}/{ts}")
    if "--json" in sys.argv:
        json.dump({t: {"gold": g, "cells": dict(zip([os.path.basename(d) for d in dirs], cells))} for t, g, cells in rows}, open(sys.argv[sys.argv.index("--json") + 1], "w"), indent=1)
if __name__ == "__main__": main()
