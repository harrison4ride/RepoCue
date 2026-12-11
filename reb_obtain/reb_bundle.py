#!/usr/bin/env python3
"""Export one task's REB as a greppable folder (delivery channels D1/D2):
  out/reb_bundle/<task>/REB.md          the task page (whatever is in out/reb_pages/<task>.md)
  out/reb_bundle/<task>/families.md     every family: dir, kind, members, hubs (path:line), last member-adding commit + its files, tests referencing
  out/reb_bundle/<task>/tests.md        covering map: source file -> test files
  out/reb_bundle/<task>/constraints.md  constraint entries (slot, files, lines/heads)
  out/reb_bundle/<task>/runcard.md      static run card + container probe (meta, per-command head/tail)
  out/reb_bundle/<task>/evidence/       raw command outputs the entries were drawn from (capped)
  out/reb_bundle/<task>/bin/reb         CLI: reb show | reb grep <regex> | reb tests <file> | reb family <dir-or-file> | reb run
Usage: reb_bundle.py deepswe|pro TASK [TASK ...]   (REB_PRO_IDS for pro)"""
import json, os, sys, shutil, glob
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import ROOT, OUT as ST, all_tasks  # noqa
import closeloop  # noqa
B = f"{ROOT}/out/reb_bundle"
EVIDENCE_CAP = 3_000_000

REB_CLI = r'''#!/usr/bin/env bash
# reb: query the repository evidence base mounted for this task (read-only).
R=${REB_DIR:-REB_ROOT_PLACEHOLDER}
case "${1:-show}" in
  show)    cat "$R/REB.md" ;;
  grep)    shift; grep -rniE --include='*.md' --include='*.txt' -- "$@" "$R" | cut -c1-300 | head -200 ;;
  tests)   shift; grep -niE -- "^- .*$(printf '%s' "$1" | sed 's/[.[\*^$]/\\&/g')" "$R/tests.md" | head -40 ;;
  family)  shift; awk -v q="$1" 'BEGIN{p=0} /^## /{p=index($0,q)>0} p' "$R/families.md" | head -80 ;;
  run)     cat "$R/runcard.md" | head -200 ;;
  files)   ls -R "$R" | head -100 ;;
  *) echo "usage: reb show | reb grep <regex> | reb tests <file> | reb family <dir> | reb run | reb files" ;;
esac
'''

def md_families(rows):
    out = ["# Families (sibling files or directories an extension point enumerates)", ""]
    for r in rows:
        c = r["content"]; tm = c.get("template_commit") or {}
        out.append(f"## {c['dir']}  ({c.get('kind','file')} family, {len(c['members'])} members)")
        out.append("members: " + ", ".join(c["members"]))
        for h in c.get("hubs", [])[:4]:
            out.append(f"hub: {h['path']}" + (f"  lines: " + "; ".join(str(l)[:120] for l in h.get("lines", [])[:6]) if h.get("lines") else ""))
        if tm: out.append(f"last member added by commit {tm.get('commit','')[:10]} \"{(tm.get('subject') or '')[:80]}\" touching: " + ", ".join(tm.get("files", [])[:30]))
        if c.get("tests_referencing"): out.append("tests referencing members: " + ", ".join(c["tests_referencing"][:10]))
        out.append(f"evidence: evidence/{os.path.basename(r['anchor']['output_path'])}"); out.append("")
    return "\n".join(out)

def md_tests(rows):
    out = ["# Covering tests (source file -> tests that import it or follow its naming)", ""]
    for r in rows:
        for src, tests in sorted(r["content"]["map"].items()): out.append(f"- {src}: {', '.join(tests)}")
    return "\n".join(out)

def md_constraints(rows):
    out = ["# Constraints pinned by tests, test configuration or CI", ""]
    for r in rows:
        c = r["content"]; out.append(f"## {r['slot']}")
        files = c.get("files")
        if isinstance(files, dict):
            for p, lines in list(files.items())[:20]: out.append(f"- {p}: " + "; ".join(str(l)[:140] for l in lines[:4]))
        elif isinstance(files, list): out.append("- " + ", ".join(files[:30]))
        for k in ("ci_lines", "generated_files", "lines"):
            if c.get(k): out.append(f"{k}: " + "; ".join(str(x)[:140] for x in c[k][:12]))
        if c.get("heads"):
            for p, h in list(c["heads"].items())[:4]: out.append(f"--- {p} (head)\n{h[:1200]}")
        out.append("")
    return "\n".join(out)

def md_runcard(task, rows):
    out = ["# Run card", "", "## Static (from the repository's own config files)"]
    for r in rows: out.append(json.dumps(r["content"], ensure_ascii=False, indent=1)[:12000])
    d = f"{ROOT}/out/runcard_dyn/{task}"
    if os.path.exists(f"{d}/meta.txt"):
        out += ["", "## Container probe (commands actually run at the current commit, network off)", open(f"{d}/meta.txt").read()]
        for p in sorted(glob.glob(f"{d}/cmd-*.log")):
            t = open(p, errors="ignore").read(); lines = t.splitlines()
            out.append(f"### {os.path.basename(p)}\n" + "\n".join(lines[:40]) + ("\n...\n" + "\n".join(lines[-40:]) if len(lines) > 80 else ""))
    return "\n".join(out)

def build(t):
    task = t["task"]; d = f"{B}/{task}"; shutil.rmtree(d, ignore_errors=True); os.makedirs(f"{d}/bin"); os.makedirs(f"{d}/evidence")
    page = f"{ROOT}/out/reb_pages/{task}.md"
    open(f"{d}/REB.md", "w").write(open(page).read() if os.path.exists(page) else "(no page)")
    open(f"{d}/families.md", "w").write(md_families(closeloop.load("families", task)))
    open(f"{d}/tests.md", "w").write(md_tests(closeloop.load("covering", task)))
    open(f"{d}/constraints.md", "w").write(md_constraints(closeloop.load("constraints", task)))
    open(f"{d}/runcard.md", "w").write(md_runcard(task, closeloop.load("runcard", task)))
    total = 0
    for p in sorted(glob.glob(f"{ST}/evidence/{task}/*.txt"), key=os.path.getsize):
        sz = os.path.getsize(p)
        if total + sz > EVIDENCE_CAP: continue
        shutil.copy(p, f"{d}/evidence/"); total += sz
    open(f"{d}/bin/reb", "w").write(REB_CLI); os.chmod(f"{d}/bin/reb", 0o755)
    return sum(os.path.getsize(os.path.join(r, f)) for r, _, fs in os.walk(d) for f in fs)

if __name__ == "__main__":
    bench = sys.argv[1]; only = set(sys.argv[2:])
    for t in [t for t in all_tasks(bench) if not only or t["task"] in only]:
        print(f"{t['task'][:48]:48s} {build(t)//1000} kB")
