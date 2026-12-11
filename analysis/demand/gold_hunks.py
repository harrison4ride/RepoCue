#!/usr/bin/env python3
"""Patch-text measures for the 'need' question, computed from gold patches alone (no repo checkout).

Per gold patch: files modified / added / deleted; test vs non-test files; whether the hunks touch an
enumeration site (list/dict literal entry, __all__, doc table row, type union, switch/case/match arm,
register call, config schema key); whether the issue text carries a literal example (code block,
traceback, command line, expected/actual). Emits one JSON per instance and prints aggregates.
"""
import json, re, sys, collections

TEST_RE = re.compile(r"(^|/)(tests?|testing|__tests__|specs?|e2e|cypress)/|(^|/)test_[^/]*\.py$|_test\.(py|go|rb|ts|js|tsx)$|\.(test|spec)\.(js|jsx|ts|tsx|mjs|cjs)$|(^|/)conftest\.py$")
DOC_RE = re.compile(r"\.(md|rst|txt|adoc)$|(^|/)(docs?|doc)/", re.I)
ENUM_PATTERNS = {
    "all_export": re.compile(r"__all__"),
    "doc_table": re.compile(r"^\+\s*\|.*\|\s*$"),
    "type_union": re.compile(r"(\bUnion\[|\btype\s+\w+\s*=.*\|)|^\+\s*\|\s*['\"\w]"),
    "switch_case": re.compile(r"^\+\s*(case\s+[^:]+:|match\s+.*:|=>\s*\{|\bcase\s+\w+\s*=>)"),
    "register_call": re.compile(r"\b(register|add_command|add_parser|add_argument|subparsers\.add|app\.(get|post|put|delete|command)|router\.(get|post|put|delete)|Command\(|@click\.command|@app\.|entry_points)\b"),
    "literal_entry": re.compile(r"^\+\s*['\"][\w./-]+['\"]\s*[,:]\s*(?:['\"\w(]|$)|^\+\s*[\w.]+\s*[,]\s*$|^\+\s*\w+\s*:\s*[\w.'\"(\[{]+,\s*$"),
    "config_schema": re.compile(r"(schema|settings|config|\.ya?ml$|\.toml$|\.json$)", re.I),
}
EXAMPLE_PATTERNS = {
    "code_block": re.compile(r"```"),
    "traceback": re.compile(r"Traceback \(most recent call last\)|panic:|Error:|Exception|TypeError|ValueError|at \w+ \(.*:\d+:\d+\)"),
    "command_line": re.compile(r"(^|\n)\s*(\$|>>>|>)\s*\S"),
    "expected_actual": re.compile(r"\b(expected|actual|should|instead)\b", re.I),
}

def parse_patch(patch):
    files = []
    cur = None; hunk = None
    for line in patch.splitlines():
        if line.startswith("diff --git"):
            m = re.match(r"diff --git a/(\S+) b/(\S+)", line)
            cur = {"path": m.group(2) if m else line, "new": False, "deleted": False, "added": [], "removed": [], "hunks": []}
            files.append(cur); hunk = None
        elif cur is None: continue
        elif line.startswith("new file mode"): cur["new"] = True
        elif line.startswith("deleted file mode"): cur["deleted"] = True
        elif line.startswith("@@"):
            hunk = {"lines": []}; cur["hunks"].append(hunk)
        elif line.startswith("+++") or line.startswith("---"): continue
        elif hunk is not None and line[:1] in "+- ":
            hunk["lines"].append(line)
            if line.startswith("+"): cur["added"].append(line)
            elif line.startswith("-"): cur["removed"].append(line)
    return files

SHAPES = {
    "literal_entry": re.compile(r"^\s*['\"][\w./:-]+['\"]\s*[,:]"),          # 'name', or 'name': value,
    "bare_entry": re.compile(r"^\s*[A-Za-z_][\w.]*\s*,\s*(#.*)?$"),            # NAME,
    "kv_entry": re.compile(r"^\s*[A-Za-z_][\w.-]*\s*[:=]\s*[^,]+,\s*$"),     # key: value,  key = value,
    "doc_table": re.compile(r"^\s*\|.*\|\s*$"),
    "type_union": re.compile(r"^\s*\|\s*['\"\w]"),
    "switch_case": re.compile(r"^\s*(case\s+[^:]+:|case\s+.*=>|\w+\s*=>\s*\{?$)"),
    "register_call": re.compile(r"\b(register\w*|add_command|add_parser|add_argument|addCommand|subparsers?\.add|\w+\.(get|post|put|delete|command)\(|Command\(|@click\.command|@app\.\w+\(|entry_points|HandleFunc|Handle\(|\.route\()"),
    "all_export": re.compile(r"^\s*['\"][\w.]+['\"]\s*,?\s*$"),               # inside __all__ or an export list
    "import_line": re.compile(r"^\s*(import |from \S+ import |export \{|require\()"),
}
def shape_of(text):
    for k, pat in SHAPES.items():
        if pat.search(text): return k
    return None
def enum_hits(files):
    """An added line is an enumeration entry when at least two context lines of its hunk share its shape
    (the gold adds one more item to an existing list of similar items). import lines are excluded."""
    hits = collections.Counter()
    for f in files:
        if f["new"]: continue
        for h in f["hunks"]:
            ctx_shapes = collections.Counter(shape_of(l[1:]) for l in h["lines"] if l.startswith(" "))
            for l in h["lines"]:
                if not l.startswith("+"): continue
                sh = shape_of(l[1:])
                if sh and sh != "import_line" and ctx_shapes[sh] >= 2:
                    hits[sh] += 1
    return hits
def measures(patch, test_patch, issue):
    files = parse_patch(patch or "")
    src = [f for f in files if not TEST_RE.search(f["path"]) and not DOC_RE.search(f["path"])]
    tfiles = parse_patch(test_patch or "") if test_patch else [f for f in files if TEST_RE.search(f["path"])]
    hits = enum_hits(src)
    ex = {k: bool(p.search(issue or "")) for k, p in EXAMPLE_PATTERNS.items()}
    return {
        "n_files": len(files), "n_src_files": len(src), "n_src_modified": sum(1 for f in src if not f["new"]),
        "n_src_new": sum(1 for f in src if f["new"]), "src_added_lines": sum(len(f["added"]) for f in src),
        "src_removed_lines": sum(len(f["removed"]) for f in src),
        "multi_file": len(src) > 1, "multi_file_modified": sum(1 for f in src if not f["new"]) > 1,
        "enum_site": sum(hits.values()) > 0,
        "enum_kinds": {k: v for k, v in hits.items() if v},
        "n_test_files": len(tfiles), "test_existing": sum(1 for f in tfiles if not f["new"]), "test_new": sum(1 for f in tfiles if f["new"]),
        "issue_example": ex, "issue_any_example": any(ex[k] for k in ("code_block","traceback","command_line")),
    }

if __name__ == "__main__":
    src, out = sys.argv[1], sys.argv[2]
    rows = []
    if src.endswith(".jsonl"):
        for line in open(src):
            r = json.loads(line)
            m = measures(r["patch"], r.get("test_patch"), r.get("problem_statement"))
            m.update({"id": r["instance_id"], "repo": r["repo"], "language": r.get("repo_language"), "specificity": r.get("issue_specificity")})
            rows.append(m)
    else:  # DeepSWE tasks dir
        import glob, os
        for d in sorted(glob.glob(src + "/*/")):
            tid = os.path.basename(d.rstrip("/"))
            if not os.path.exists(d + "solution/solution.patch"): continue
            patch = open(d + "solution/solution.patch", errors="ignore").read()
            issue = open(d + "instruction.md", errors="ignore").read() if os.path.exists(d + "instruction.md") else ""
            toml = open(d + "task.toml", errors="ignore").read()
            lang = re.search(r'^language\s*=\s*"([^"]+)"', toml, re.M); cat = re.search(r'^category\s*=\s*"([^"]+)"', toml, re.M)
            m = measures(patch, None, issue)
            m.update({"id": tid, "repo": re.search(r'^repository_url\s*=\s*"([^"]+)"', toml, re.M).group(1), "language": lang.group(1) if lang else None, "specificity": cat.group(1) if cat else None})
            rows.append(m)
    with open(out, "w") as f:
        for m in rows: f.write(json.dumps(m) + "\n")
    n = len(rows)
    def frac(key): return sum(1 for m in rows if m[key]) / n
    print(f"n={n}")
    for key in ("multi_file","multi_file_modified","enum_site","issue_any_example"):
        print(f"  {key}: {frac(key):.2f}")
    print("  src files per patch (median):", sorted(m["n_src_files"] for m in rows)[n//2])
    print("  new src files share:", sum(m["n_src_new"] for m in rows) / max(1, sum(m["n_src_files"] for m in rows)))
    print("  test files existing/new:", sum(m["test_existing"] for m in rows), sum(m["test_new"] for m in rows))
    kinds = collections.Counter(k for m in rows for k in m["enum_kinds"])
    print("  enum kinds (patches with >=1 hit):", dict(kinds))
    ex = collections.Counter(k for m in rows for k, v in m["issue_example"].items() if v)
    print("  issue example kinds:", dict(ex))
