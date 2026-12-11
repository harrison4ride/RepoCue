#!/usr/bin/env python3
"""Family table (class structural-nonlocal): sibling files or sibling directories that an extension point
enumerates, the hub file that registers them, the last commit that added a member (the change-set template),
and the tests that reference the family. Git plumbing only, no checkout, no model.

A file family: a directory holding >= 3 code files of one extension (hub-named files excluded).
A directory family: >= 3 sibling subdirectories sharing a name token (pg-core / mysql-core / gel-core).
Hub: a file outside the members that references >= max(3, 60%) of the member stems (git grep, one call per family).
Template: newest commit before base that added 1-3 files to the family directory; its full file list.
Usage: families.py deepswe|pro [TASK ...]
"""
import re, sys, math, collections, os, json
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import *  # noqa

MAX_MEMBERS = 60

def stem(path):
    b = path.rsplit("/", 1)[-1]
    return re.sub(r"\.(test|spec|d)$", "", b.rsplit(".", 1)[0]) if "." in b else b

def name_tokens(name):
    return [t for t in re.split(r"[-_.]", name) if t]

def file_families(files):
    groups = collections.defaultdict(list)
    for p in files:
        if not is_code(p) or is_test(p) or is_doc(p) or skip(p): continue
        d, b = (p.rsplit("/", 1) + [""])[:2] if "/" in p else ("", p)
        ext = b.rsplit(".", 1)[-1]
        if stem(b).lower() in HUB_NAMES: continue
        groups[(d, ext)].append(p)
    return {k: sorted(v) for k, v in groups.items() if 3 <= len(v) <= MAX_MEMBERS}

def dir_families(files):
    """Sibling subdirectories under one parent that share a token (prefix or suffix) and each hold code."""
    children = collections.defaultdict(set)
    for p in files:
        if not is_code(p) or skip(p) or is_test(p): continue
        parts = p.split("/")
        for i in range(1, len(parts) - 1):
            children["/".join(parts[:i])].add(parts[i])
    fams = {}
    for parent, subs in children.items():
        if len(subs) < 3: continue
        bytok = collections.defaultdict(set)
        for s in subs:
            toks = name_tokens(s)
            if len(toks) >= 2:
                bytok[("suffix", toks[-1])].add(s); bytok[("prefix", toks[0])].add(s)
        for (kind, tok), members in bytok.items():
            if len(members) >= 3 and len(tok) >= 2:
                fams[(parent, f"dir:{kind}:{tok}")] = sorted(members)
    return fams

INDEX_RE = re.compile(r"(?:from\s+['\"]\./([A-Za-z0-9_-]+)(?:/index(?:\.[tj]s)?|/|\.[tj]s)?['\"]|require\(['\"]\./([A-Za-z0-9_-]+)['\"]\)|^\s*(?:pub\s+)?mod\s+([A-Za-z0-9_]+)\s*;|^\s*from\s+\.([A-Za-z0-9_]+)\s+import|^\s*from\s+\.\s+import\s+([A-Za-z0-9_, ]+))", re.M)

def index_families(repo, base, files):
    """Subdirectories that an index/mod/__init__ file registers one by one (valibot methods/index.ts, Rust mod lists)."""
    fileset = set(files); fams = {}
    for p in files:
        b = p.rsplit("/", 1)[-1]
        if stem(b).lower() not in {"index", "mod", "__init__", "lib"} or not is_code(p) or skip(p) or is_test(p): continue
        d = p.rsplit("/", 1)[0] if "/" in p else ""
        txt = show(repo, base, p, 60_000) or ""
        names = set()
        for m in INDEX_RE.finditer(txt):
            for g in m.groups():
                if g:
                    for n in re.split(r"\s*,\s*", g):
                        n = n.strip()
                        if n and any(f.startswith(f"{d}/{n}/") for f in fileset) if d else any(f.startswith(f"{n}/") for f in fileset): names.add(n)
        if len(names) >= 3: fams[(d, f"index:{b}")] = (sorted(names), p)
    return fams

GREP_LINE = re.compile(r"^[0-9a-f]{40}:(.+?):(\d+):(.*)$")

def dir_template(repo, base, dirpath, members):
    """For a directory family: the commit that created the newest member directory, with its file list."""
    best = None
    for m in members:
        rc, out = git(repo, "log", "--diff-filter=A", "--format=%H%x09%ct%x09%s", "--reverse", base, "--", f"{dirpath}/{m}/" if dirpath else f"{m}/")
        first = out.strip().split("\n")[0] if out.strip() else ""
        if not first: continue
        h, ts, subj = first.split("\t", 2)
        if best is None or int(ts) > best[0]: best = (int(ts), h, subj, m)
    if not best: return None
    rc, files = git(repo, "show", "--name-only", "--format=", best[1])
    fl = [f for f in files.splitlines() if f.strip()]
    return {"commit": best[1], "subject": best[2][:120], "added": [best[3]], "files": fl[:60], "n_files": len(fl), "log_output": f"newest member dir {best[3]} created by {best[1]}\n" + files}

def grep_family(repo, base, stems, pathspec_excl):
    pat = r"\b(" + "|".join(re.escape(s) for s in stems) + r")\b"
    rc, out = git(repo, "grep", "-n", "-I", "-E", "-e", pat, base, "--", ".", *pathspec_excl, timeout=600)
    hits = collections.defaultdict(lambda: collections.defaultdict(list))  # file -> stem -> lines
    for line in out.splitlines():
        m = GREP_LINE.match(line)
        if not m: continue
        path, ln, text = m.group(1), m.group(2), m.group(3)
        for s in stems:
            if re.search(r"\b" + re.escape(s) + r"\b", text): hits[path][s].append((int(ln), text.strip()[:140]))
    return hits, out

def template_commit(repo, base, dirpath, ext):
    rc, out = git(repo, "log", "--diff-filter=A", "--format=%H%x09%s", "--name-only", "-n", "12", base, "--", f"{dirpath}/" if dirpath else ".")
    blocks = re.split(r"\n(?=[0-9a-f]{40}\t)", out.strip())
    for b in blocks:
        if not b.strip(): continue
        head, *names = b.strip().split("\n")
        h, _, subj = head.partition("\t")
        added = [n for n in names if n.strip() and (not dirpath or n.startswith(dirpath + "/")) and (ext is None or n.endswith("." + ext))]
        if 1 <= len(added) <= 3:
            rc2, files = git(repo, "show", "--name-only", "--format=", h)
            fl = [f for f in files.splitlines() if f.strip()]
            if len(fl) <= 40:
                return {"commit": h, "subject": subj[:120], "added": added, "files": fl, "log_output": out}
    return None

def run_task(t):
    repo, base, task = t["repo"], t["base"], t["task"]
    E = Entries(task, base, "families")
    files = ls_tree(repo, base)
    excl = [":!**/node_modules/**", ":!**/vendor/**", ":!**/dist/**", ":!**/build/**", ":!**/*.min.js", ":!**/*.lock", ":!**/package-lock.json", ":!**/*.snap", ":!**/*.golden", ":!**/*.svg"]
    fams = {}
    for (d, ext), members in file_families(files).items(): fams[(d, ext)] = ("file", members)
    for (d, key), members in dir_families(files).items(): fams[(d, key)] = ("dir", members)
    index_hubs = {}
    for (d, key), (members, hubpath) in index_families(repo, base, files).items():
        if (d, key) not in fams: fams[(d, key)] = ("dir", members); index_hubs[(d, key)] = hubpath
    n_written = 0
    for (d, key), (kind, members) in sorted(fams.items()):
        if kind == "file":
            allst = sorted({stem(m) for m in members if len(stem(m)) >= 3})
            nongen = [x for x in allst if x.lower() not in GENERIC_STEMS]
            stems = nongen if len(nongen) >= 3 else allst
        else:
            stems = sorted({m for m in members if len(m) >= 3})
        if len(stems) < 3: continue
        member_paths = set(members) if kind == "file" else set()
        hits, raw = grep_family(repo, base, stems, excl)
        hub, testrefs = [], []
        need = max(3, math.ceil(0.6 * len(stems)))
        forced_hub = index_hubs.get((d, key))
        for path, per in hits.items():
            if kind == "file" and path in member_paths: continue
            if kind == "dir" and any(path.startswith(f"{d}/{m}/") for m in members): continue
            if is_doc(path): continue
            k = len(per)
            if is_test(path):
                if k >= 2: testrefs.append((k, path))
            elif k >= need or path == forced_hub:
                lines = sorted((ln, s, txt) for s, L in per.items() for ln, txt in L)[:40]
                hub.append((k, path, lines))
        hub.sort(key=lambda x: -x[0]); testrefs.sort(key=lambda x: -x[0])
        tmpl = template_commit(repo, base, d, key) if kind == "file" else dir_template(repo, base, d, members)
        if not hub and not tmpl and not testrefs: continue  # a bare directory listing is what `ls` gives; DESIGN forbids storing it
        content = {"dir": d, "kind": kind, "key": key, "members": members if kind == "dir" else [m.rsplit('/', 1)[-1] for m in members],
                   "hubs": [{"path": p, "stems_referenced": k, "of": len(stems), "lines": [f"{ln}:{txt}" for ln, s, txt in L]} for k, p, L in hub[:3]],
                   "tests_referencing": [p for k, p in testrefs[:6]],
                   "template_commit": {k2: v for k2, v in (tmpl or {}).items() if k2 != "log_output"}}
        cmd = f"git ls-tree --name-only {base[:12]} -- {d}/ ; git grep -n -w -E '({'|'.join(stems[:8])}{'|…' if len(stems) > 8 else ''})' {base[:12]}" + (f" ; git log --diff-filter=A -n 12 --name-only {base[:12]} -- {d}/" if tmpl else "")
        E.add("structural-nonlocal", "family", content, cmd, raw[:200_000] + ("\n\n=== git log --diff-filter=A ===\n" + tmpl["log_output"] if tmpl else ""))
        n_written += 1
    n = E.write()
    return n

if __name__ == "__main__":
    bench = sys.argv[1]; only = set(sys.argv[2:])
    tasks = [t for t in all_tasks(bench) if not only or t["task"] in only]
    for t in tasks:
        t0 = time.time()
        try: n = run_task(t)
        except Exception as e: n = f"ERROR {e}"
        print(f"{t['task']}\t{n}\t{time.time()-t0:.0f}s", flush=True)
