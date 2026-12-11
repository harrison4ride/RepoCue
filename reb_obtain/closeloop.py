#!/usr/bin/env python3
"""Closed-loop check of obtainability: for each of the 67 trajectories judged "obtainable" or "possibly obtainable" in the 500 reading,
does the offline obtainer output for that task contain the fact the agent lacked?
Checks (out/read500_candidates.jsonl) were written from the judgments before the obtainers ran.

Check kinds: family (dir suffix + members), hub (dir suffix + hub path suffix), testref (a family lists this
test file), constraint (slot + path suffix or regex over its evidence), docs (doc_pointer lists the file),
symbol (regex over every evidence file of the task: the weak, name-level check), runcard_dyn (regex over the
container run output; pending until out/runcard_dyn exists).
"""
import json, re, os, glob, sys
import rc_paths
from collections import Counter, defaultdict
ROOT = rc_paths.DATA + "/out"
ST = f"{ROOT}/reb_static"

def load(kind, task):
    p = f"{ST}/{kind}.{task}.jsonl"
    return [json.loads(l) for l in open(p)] if os.path.exists(p) else []

def evidence_text(task):
    out = []
    for p in sorted(glob.glob(f"{ST}/evidence/{task}/*.txt")):
        out.append(open(p, errors="ignore").read())
    for kind in ("families", "constraints", "runcard"):
        for r in load(kind, task): out.append(json.dumps(r["content"], ensure_ascii=False))
    return "\n".join(out)

def dyn_text(task):
    d = f"{ROOT}/runcard_dyn/{task}"
    if not os.path.isdir(d): return None
    return "\n".join(open(p, errors="ignore").read() for p in sorted(glob.glob(f"{d}/*")) if os.path.isfile(p))

def run_check(task, c):
    k = c["kind"]
    if k in ("family", "hub", "testref"):
        for r in load("families", task):
            f = r["content"]
            if k == "testref":
                if any(t.endswith(c["path_suffix"]) for t in f.get("tests_referencing", [])): return True, f["dir"]
                continue
            if not f["dir"].endswith(c["dir_suffix"]): continue
            members = [m.rsplit(".", 1)[0] if f["kind"] == "file" and "." in m else m for m in f["members"]]
            if k == "family" and all(m in members for m in c["members_include"]): return True, f"{f['dir']} {f['kind']} hubs={[h['path'] for h in f['hubs']]}"
            if k == "hub" and any(h["path"].endswith(c["hub_suffix"]) for h in f["hubs"]): return True, f["dir"]
        if k == "testref":
            for r in load("covering", task):
                for src, tests in r["content"]["map"].items():
                    if any(t.endswith(c["path_suffix"]) for t in tests): return True, f"covering:{src}"
        return False, None
    if k == "constraint":
        for r in load("constraints", task):
            if r["slot"] != c["slot"]: continue
            if "path_suffix" in c and any(p.endswith(c["path_suffix"]) for p in (r["content"].get("files") or {})): return True, r["slot"]
            if "pattern" in c:
                ev = open(f"{ST}/{r['anchor']['output_path']}", errors="ignore").read()
                if re.search(c["pattern"], ev + json.dumps(r["content"])): return True, r["slot"]
        return False, None
    if k == "docs":
        for r in load("constraints", task):
            if r["slot"] == "doc_pointer" and any(p.endswith(c["path_suffix"]) for p in r["content"]["files"]): return True, "doc_pointer"
        return False, None
    if k == "symbol":
        t = evidence_text(task)
        m = re.search(c["name"], t)
        return (True, "evidence") if m else (False, None)
    if k == "runcard_dyn":
        t = dyn_text(task)
        if t is None: return None, "pending"
        return (True, "dyn") if re.search(c["pattern"], t, re.I) else (False, None)
    raise ValueError(k)

if __name__ == "__main__":
    C = [json.loads(l) for l in open(f"{ROOT}/read500_candidates.jsonl")]
    rows = []; by_kind = Counter(); by_kind_pass = Counter(); by_class = Counter(); by_class_pass = Counter(); pending = 0
    for c in C:
        results = [run_check(c["task"], ch) for ch in c["checks"]]
        strong = [r for r, ch in zip(results, c["checks"]) if ch["kind"] != "symbol"]
        ok = any(r[0] for r in results if r[0] is not None)
        ok_strong = any(r[0] for r in strong if r[0] is not None)
        pend = all(r[0] is None for r in results)
        if pend: pending += 1
        rows.append((c["id"], c["task"][:42], c["class"], ",".join(ch["kind"] for ch in c["checks"]), "pending" if pend else ("yes" if ok else "no"), "yes" if ok_strong else ("-" if not strong else "no"), c["fact"][:70]))
        for ch, r in zip(c["checks"], results):
            if r[0] is None: continue
            by_kind[ch["kind"]] += 1; by_kind_pass[ch["kind"]] += bool(r[0])
        if not pend:
            by_class[c["class"]] += 1; by_class_pass[c["class"]] += bool(ok)
    print("| id | task | class | checks | found | found by a strong check | fact |"); print("|---|---|---|---|---|---|---|")
    for r in rows: print("| " + " | ".join(str(x) for x in r) + " |")
    print()
    print("by check kind (strong = everything except symbol):")
    for k in by_kind: print(f"  {k}: {by_kind_pass[k]}/{by_kind[k]}")
    print("by candidate class (any check):")
    for k in by_class: print(f"  {k}: {by_class_pass[k]}/{by_class[k]}")
    n = len(C) - pending
    print(f"\ncandidates {len(C)}, pending (container) {pending}, found {sum(r[4]=='yes' for r in rows)}/{n}, found by strong check {sum(r[5]=='yes' for r in rows)}/{sum(r[5]!='-' for r in rows)}")
