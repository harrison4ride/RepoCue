#!/usr/bin/env python3
"""Task page selector, lexical first stage (no model): rank the repository-level entries (families,
constraints) by token overlap with the task text and keep the top-k; the run card is always included.
Reports, for the closed-loop candidates whose fact is a family/hub/testref/constraint entry, whether the
selected top-k still contains it, and the rendered page size in characters (10k observation window; the
earlier runs showed index pages must stay under ~7k).
Usage: select_taskpage.py deepswe [K_FAMILIES] [K_CONSTRAINTS]
"""
import json, re, os, sys, glob, math
import rc_paths
from collections import Counter
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import ROOT, OUT as ST, all_tasks  # noqa
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import closeloop

STOP = {"the", "and", "for", "with", "that", "this", "when", "should", "must", "from", "into", "than", "then", "they", "them", "their", "will", "can", "not", "are", "was", "were", "has", "have", "had", "all", "any", "each", "also", "only", "new", "add", "adds", "added", "support", "supports", "use", "used", "using", "via", "per", "its", "may", "such", "like", "e.g", "i.e", "etc", "one", "two", "more", "less", "same", "other", "both", "between", "within", "without", "after", "before", "during", "while", "where", "which", "what", "how", "why", "does", "did", "done", "being", "been", "over", "under", "out", "off", "on", "in", "to", "of", "a", "an", "is", "it", "as", "at", "by", "or", "if", "so", "no", "be", "do", "we", "you", "your", "our", "but", "however", "expected", "behavior", "current", "currently", "feature", "request", "description", "issue", "problem", "fix", "bug", "error", "errors", "return", "returns", "returned", "value", "values", "option", "options", "config", "configuration", "file", "files", "test", "tests", "function", "functions", "method", "methods", "type", "types", "string", "number", "object", "list", "set", "map", "key", "keys", "name", "names", "data", "default", "defaults", "api", "code", "module", "package", "command", "commands", "output", "input", "result", "results", "case", "cases", "example", "examples"}

def tokens(text):
    out = Counter()
    for w in re.findall(r"[A-Za-z_][A-Za-z0-9_./-]*", text):
        for part in re.split(r"[./-]", w):
            for sub in re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", part).replace("_", " ").split():
                s = sub.lower()
                if len(s) >= 3 and s not in STOP: out[s] += 1
    return out

def task_text(t):
    d = f"{rc_paths.DEEPSWE}/tasks/{t['task']}"
    txt = open(f"{d}/instruction.md", errors="ignore").read() if os.path.exists(f"{d}/instruction.md") else ""
    toml = open(f"{d}/task.toml", errors="ignore").read() if os.path.exists(f"{d}/task.toml") else ""
    return txt + "\n" + " ".join(re.findall(r'display_(?:title|description)\s*=\s*"([^"]*)"', toml))

def family_tokens(f):
    c = f["content"]; toks = Counter()
    for part in c["dir"].split("/")[-2:]: toks.update({k: 1.5 for k in tokens(part)})
    for m in c["members"]: toks.update({k: 2.0 for k in tokens(m)})
    for h in c["hubs"][:2]: toks.update({k: 1.0 for k in tokens(h["path"].rsplit("/", 1)[-1])})
    return toks

def constraint_tokens(r):
    c = r["content"]; toks = Counter({r["slot"].replace("_", " "): 1.0})
    for p in (c.get("files") or {}): toks.update({k: 1.5 for k in tokens(p)})
    return toks

def score(qt, et):
    return sum(min(qt[k], 3) * w for k, w in et.items() if k in qt)

def render(fam):
    c = fam["content"]; tm = c.get("template_commit") or {}
    s = f"- 族 {c['dir']}（{c['kind']}）: {', '.join(c['members'][:14])}{' …' if len(c['members']) > 14 else ''}"
    if c["hubs"]: s += f"；登记在 {c['hubs'][0]['path']}（引用 {c['hubs'][0]['stems_referenced']}/{c['hubs'][0]['of']} 个成员）"
    if tm: s += f"；上次新增成员的提交 {tm['commit'][:8]} 改了 {len(tm['files'])} 个文件: {', '.join(tm['files'][:8])}"
    if c["tests_referencing"]: s += f"；覆盖测试 {', '.join(c['tests_referencing'][:3])}"
    return s

def run(bench, kf=6, kc=4):
    hits = []; sizes = []
    cands = [json.loads(l) for l in open(f"{ROOT}/out/read500_candidates.jsonl")]
    bytask = {}
    for c in cands: bytask.setdefault(c["task"], []).append(c)
    for t in all_tasks(bench):
        fams = closeloop.load("families", t["task"]); cons = closeloop.load("constraints", t["task"])
        if not fams and not cons: continue
        qt = tokens(task_text(t)) if bench == "deepswe" else Counter()
        rf = sorted(fams, key=lambda f: -score(qt, family_tokens(f)))[:kf]
        rc = [r for r in cons if r["slot"] in ("doc_pointer", "ci_test_cmd")] + sorted([r for r in cons if r["slot"] not in ("doc_pointer", "ci_test_cmd")], key=lambda r: -score(qt, constraint_tokens(r)))[:kc]
        cov = closeloop.load("covering", t["task"]); cmap = cov[0]["content"]["map"] if cov else {}
        scored_files = sorted(cmap, key=lambda f: -score(qt, Counter({k: 2.0 for k in tokens(f.rsplit("/", 1)[-1])}) + Counter({k: 1.0 for k in tokens(f.rsplit("/", 1)[0])})))
        rfiles = [f for f in scored_files if score(qt, Counter({k: 2.0 for k in tokens(f.rsplit("/", 1)[-1])})) > 0][:8]
        page = "\n".join(render(f) for f in rf) + "\n" + "\n".join(f"- 约束 {r['slot']}: {', '.join(list((r['content'].get('files') or {}))[:6])}" for r in rc) + "\n" + "\n".join(f"- {f} 的覆盖测试: {', '.join(cmap[f][:3])}" for f in rfiles)
        sizes.append((t["task"], len(page), len(fams)))
        for c in bytask.get(t["task"], []):
            for ch in c["checks"]:
                if ch["kind"] not in ("family", "hub", "testref", "constraint", "docs"): continue
                # evaluate the check against the selected subset only
                sel_f = {f["id"] for f in rf}; sel_c = {r["id"] for r in rc}
                full, _ = closeloop.run_check(c["task"], ch)
                if not full: hits.append((c["id"], ch["kind"], "not obtained")); continue
                found = False
                for f in fams:
                    if f["id"] not in sel_f: continue
                    fc = f["content"]
                    if ch["kind"] == "testref" and any(x.endswith(ch["path_suffix"]) for x in fc.get("tests_referencing", [])): found = True
                    if ch["kind"] in ("family", "hub") and fc["dir"].endswith(ch["dir_suffix"]):
                        members = [m.rsplit(".", 1)[0] if fc["kind"] == "file" and "." in m else m for m in fc["members"]]
                        if ch["kind"] == "family" and all(m in members for m in ch["members_include"]): found = True
                        if ch["kind"] == "hub" and any(h["path"].endswith(ch["hub_suffix"]) for h in fc["hubs"]): found = True
                if ch["kind"] == "testref" and any(any(x.endswith(ch["path_suffix"]) for x in cmap[f]) for f in rfiles): found = True
                for r in cons:
                    if r["id"] not in sel_c: continue
                    if ch["kind"] == "constraint" and r["slot"] == ch["slot"]: found = True
                    if ch["kind"] == "docs" and r["slot"] == "doc_pointer": found = True
                hits.append((c["id"], ch["kind"], "in top-k" if found else "obtained but not selected"))
    print(f"tasks {len(sizes)}, page chars median {sorted(s[1] for s in sizes)[len(sizes)//2]}, max {max(s[1] for s in sizes)}, families per task median {sorted(s[2] for s in sizes)[len(sizes)//2]}, max {max(s[2] for s in sizes)}")
    print("candidate checks:", Counter(h[2] for h in hits))
    for h in hits:
        if h[2] != "in top-k": print("  ", h)

if __name__ == "__main__":
    run(sys.argv[1], int(sys.argv[2]) if len(sys.argv) > 2 else 6, int(sys.argv[3]) if len(sys.argv) > 3 else 4)
