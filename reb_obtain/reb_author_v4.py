#!/usr/bin/env python3
"""Page author v4 (2026-10-24): L1 by content, L2 by four class-specific questions with deterministic inputs.
L1  statement identifiers -> `git grep -l -w` over code at base -> hit files + one hop of import neighbours
    (plus the lexical top families as a secondary list).
L2  for the candidate files, scripts extract: (a) docstring examples / golden refs / enum asserts that pin their
    output; (b) hub lines registering their siblings; (c) consumers of their public symbols (git grep -w);
    (d) probe causes (first error lines per failing command, tools present). One model call answers four
    questions over that material; every answer carries file:line. Facts only, no instructions.
Usage: reb_author_v4.py deepswe|pro TASK [TASK ...]  -> out/reb_pages_v4/<task>.md|.json
Model/effort/backend as reb_author.py (REB_AUTHOR_MODEL, REB_AUTHOR_EFFORT, REB_AUTHOR_BASE)."""
import json, os, re, sys, glob, collections
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import ROOT, OUT as ST, all_tasks, git, ls_tree, show, is_code, is_test, is_doc, skip  # noqa
from families import stem  # noqa
import closeloop, select_taskpage as sel  # noqa
from reb_author import call, task_text, EFFORT, MODEL, dyn_summary, member_summary  # noqa
CANDS = os.environ.get("REB_V4_CANDS", "")      # "" = script selection; llm|decision = out/sel_<x>/<task>.json (reb_select.py)
EXTRA = os.environ.get("REB_V4_EXTRA", "") == "1"   # 1 = also feed the L0 constraints table and the static run card (v4c, 2026-10-28)
PAGES = f"{ROOT}/out/reb_pages_v4" + ("c" if EXTRA else "") + (f"_{CANDS}" if CANDS else ""); MAX_PAGE = 7000

GENERIC = set("the a an and or of to in for with on by is are be this that it as from at not no new add adds support when must should can will all any each file files test tests code value values string strings number list map set true false none null error errors type types data default option options use used using return returns".split())

def statement_terms(text):
    terms = collections.Counter()
    for m in re.findall(r"`([^`\n]{2,60})`", text): terms[m.strip()] += 3          # backticked names
    for m in re.findall(r"\b[A-Z][a-z]+(?:[A-Z][a-z0-9]+)+\b", text): terms[m] += 2  # CamelCase
    for m in re.findall(r"\b[a-z][a-z0-9]*(?:_[a-z0-9]+)+\b", text): terms[m] += 2  # snake_case
    for m in re.findall(r"\b[\w.-]+/[\w./-]+\b", text): terms[m.rsplit("/", 1)[-1]] += 2  # paths -> basename
    for m in re.findall(r"\b[a-zA-Z][a-zA-Z0-9]{3,}\b", text):
        if m.lower() not in GENERIC: terms[m] += 1
    out = []
    for t, n in terms.most_common(80):
        t = t.strip("()[]{}.,:;\"'")
        if len(t) >= 3 and t.lower() not in GENERIC and t not in out: out.append(t)
    return out[:40]

def grep_files(repo, base, terms, files, cap=25):
    """git grep each term over the whole tree at base, then keep only paths in `files` (2026-11-06: the old `-- files[:3000]`
    pathspec silently dropped everything past the first 3000 code files, which emptied the pool for ansible, openlibrary, qutebrowser)."""
    hits = collections.Counter(); why = collections.defaultdict(set); fs = set(files)
    for term in terms[:cap]:
        rc, out = git(repo, "grep", "-l", "-w", "-I", "-F", "-e", term, base, timeout=120)
        for line in out.splitlines():
            p = line.split(":", 1)[1] if ":" in line else line
            if p in fs: hits[p] += 1; why[p].add(term)
    return hits, why

IMPORT_LINE = re.compile(r"^\s*(?:from\s+([\w.]+)\s+import|import\s+([\w.,\s]+)|use\s+([\w:]+)|(?:const|let|var)?\s*.*?require\(['\"]([^'\"]+)['\"]\)|import\s+.*?from\s+['\"]([^'\"]+)['\"]|^\s*\"([\w./-]+)\"\s*$)", re.M)

def import_stems(txt):
    out = set()
    for m in IMPORT_LINE.finditer(txt[:60000]):
        for g in m.groups():
            if g:
                for part in re.split(r"[,\s]+", g):
                    part = part.strip().rstrip(";")
                    if part: out.add(stem(part.replace("::", "/").replace(".", "/")))
    return {s for s in out if len(s) >= 3}

def select_files(t, files):
    code = [f for f in files if is_code(f) and not is_test(f) and not is_doc(f) and not skip(f)]
    terms = statement_terms(task_text(t))
    hits, why = grep_files(t["repo"], t["base"], terms, code)
    ranked = [p for p, _ in hits.most_common(12)]
    by_stem = collections.defaultdict(list)
    for f in code: by_stem[stem(f)].append(f)
    neigh = collections.Counter()
    for p in ranked[:8]:
        txt = show(t["repo"], t["base"], p, maxbytes=120_000) or ""
        for s in import_stems(txt):
            for f in by_stem.get(s, []):
                if f not in ranked: neigh[f] += 1
        rc, out = git(t["repo"], "grep", "-l", "-w", "-I", "-E", "-e", f"(import|from|require|use)\\b.*\\b{re.escape(stem(p))}\\b", t["base"], timeout=120)
        codeset = set(code)
        for line in out.splitlines():
            f = line.split(":", 1)[1] if ":" in line else line
            if f in codeset and f not in ranked and f != p: neigh[f] += 1
    cands = [{"path": p, "hits": hits[p], "terms": sorted(why[p])[:6], "how": "statement terms"} for p in ranked]
    cands += [{"path": p, "hits": n, "terms": [], "how": "import neighbour"} for p, n in neigh.most_common(6)]
    return cands[:14], terms

SYM_RE = re.compile(r"^\s*(?:export\s+(?:default\s+)?(?:async\s+)?(?:function|class|const|let|var|interface|type|enum)\s+|(?:pub(?:\([^)]*\))?\s+)?(?:fn|struct|enum|trait|type)\s+|def\s+|class\s+|func\s+(?:\([^)]*\)\s*)?)([A-Za-z_]\w*)", re.M)

def extract(t, cands, files, caps=True):
    code = [f for f in files if is_code(f) and not is_doc(f) and not skip(f)]
    tests = [f for f in files if is_test(f) and is_code(f)]
    cov = {}; 
    for r in closeloop.load("covering", t["task"]): cov = r["content"]["map"]
    fams = closeloop.load("families", t["task"])
    A, B, C = [], [], []
    for c in cands[:10]:
        p = c["path"]; txt = show(t["repo"], t["base"], p, maxbytes=200_000) or ""
        lines = txt.splitlines()
        ex = [f"{p}:{i+1}: {l.strip()[:140]}" for i, l in enumerate(lines) if ">>>" in l][:40]
        if ex: A.append(f"[docstring examples in {p}]\n" + "\n".join(ex))
        for tf in cov.get(p, [])[:3]:
            ttxt = show(t["repo"], t["base"], tf, maxbytes=120_000) or ""
            refs = sorted(set(re.findall(r"['\"]([\w./-]+(?:snapshot|golden|expected|fixture|\.snap|\.json|\.sql|\.txt)[\w./-]*)['\"]", ttxt)))[:8]
            enum = [f"{tf}:{i+1}: {l.strip()[:140]}" for i, l in enumerate(ttxt.splitlines()) if re.search(r"__all__|EXPECTED|sorted\(|assert .*==\s*\[", l)][:6]
            if refs or enum: A.append(f"[test {tf} covering {p}] golden/fixture refs: {refs}\n" + "\n".join(enum))
        for f in fams:
            fc = f["content"]
            if fc["dir"] and (p.startswith(fc["dir"] + "/") or p == fc["dir"]):
                for h in fc.get("hubs", [])[:2]:
                    B.append(f"[hub {h['path']} registers members of {fc['dir']}]\n" + "\n".join(str(l)[:160] for l in h.get("lines", [])[:8]))
        syms = []
        for m in SYM_RE.finditer(txt[:150_000]):
            s = m.group(1)
            if len(s) > 2 and not s.startswith("_") and s not in syms: syms.append(s)
        syms = syms[:25]
        if syms:
            rc, out = git(t["repo"], "grep", "-l", "-w", "-I", "-E", "-e", "(" + "|".join(re.escape(s) for s in syms) + ")", t["base"], timeout=120)
            users = sorted(({(ln.split(":", 1)[1] if ":" in ln else ln) for ln in out.splitlines()} & set(code)) - {p})[:15]
            C.append(f"[consumers of symbols in {p} ({', '.join(syms[:8])}...)] " + ", ".join(users))
    A, B, C = "\n".join(A), "\n".join(dict.fromkeys(B)), "\n".join(C)
    return (A[:14000], B[:5000], C[:5000]) if caps else (A, B, C)

def probe_causes(task, caps=True):
    d = f"{ROOT}/out/runcard_dyn/{task}"
    if not os.path.exists(f"{d}/meta.txt"): return "(no container probe)"
    meta = open(f"{d}/meta.txt").read()
    present = [l.split("=", 1)[1] for l in meta.splitlines() if l.startswith("tool_present=")]
    missing = [l.split("=", 1)[1] for l in meta.splitlines() if l.startswith("tool_missing=")]
    out = [f"tools present: {', '.join(present)}", f"tools missing: {', '.join(missing)}"]
    for p in sorted(glob.glob(f"{d}/cmd-*.log")):
        lines = open(p, errors="ignore").read().splitlines()
        head = [l for l in lines if l.startswith("[reb]")][:2]
        errs = [l for l in lines if re.search(r"Error|ERROR|error\[|FAIL|panic|timeout|Timeout|Exceeded|ECONNREFUSED|EAI_AGAIN|refused|not running|No module|ModuleNotFound|ImportError|cannot|not found", l)][:6]
        out.append(f"### {os.path.basename(p)}\n" + "\n".join(head + errs))
    return "\n".join(out)[:9000] if caps else "\n".join(out)

PROMPT = """You are writing a repository knowledge page for a coding agent that is about to work on ONE task in this repository at the current commit, offline, with a 30-second limit per shell command. Use only the evidence below; every statement must carry a file path and, where the evidence has one, a line number. State facts; never tell the agent what to do.

TASK:
<<<
{task}
>>>

1. FILES the task statement points at (statement identifiers found in them, and their import neighbours):
{cands}

2. EXAMPLES AND ASSERTIONS that pin current outputs of those files (docstring examples run as doctests when the test config enables them; golden/fixture files; enumerating asserts):
{pins}

3. REGISTRATION HUBS listing siblings of those files:
{hubs}

4. CONSUMERS of the public symbols defined in those files (other files that use them):
{consumers}

5. CONTAINER PROBE (commands run at the current commit; first error lines; tools present/missing):
{probe}

6. FAMILIES (sibling sets) near those files, with the files the last member addition touched:
{families}
{extra}
Write JSON with these keys:
- "where": up to 6 objects {{"file", "fact"}}: what in this file the task's change touches (one sentence each).
- "pins": up to 5 objects {{"file", "line", "fact"}}: an example, golden file or assertion whose output changes if the task adds or alters a value, kind, field, variant or name; say exactly which printed value changes.
- "registry": up to 4 objects {{"file", "line", "fact"}}: where a new element of the kind the task adds must appear (table, enum, export list, index), citing an existing member's line as the pattern.
- "consumers": up to 5 objects {{"file", "fact"}}: other files that read the data or symbols the task changes and therefore see the change.
- "ops": up to 6 strings: measured facts about running tests here: which command, exit code, seconds; which suites already fail and the first error line; which commands exceed the 30-second limit. When a database or service binary is listed as present and test hooks or connections time out, state in one sentence that the service is installed but no server is running while the tests execute, naming the binary. No directives.
{extra_keys}- "families": up to 4 objects {{"dir", "fact"}}: from the member headers (the "--" lines), name the members that perform the operation the task is about (e.g. move, remove, merge or flatten elements; consume a given field; encode a given type) and say the others do not; do not just list members.
Under {limit} characters. Output only JSON."""

EXTRA_SECTIONS = """
7. CONSTRAINTS pinned by tests, test configuration or CI (enum_test = tests that enumerate a public surface; golden = golden/snapshot files and how to regenerate them; doctest = doctests run by the test runner; generated = files that must be regenerated; ci_test_cmd = commands CI runs; doc_pointer = documents the repository ships for contributors):
{constraints}

8. RUN CARD, static (test commands, make targets, pytest/CI configuration declared in the repository's own files):
{runcard_static}
"""
EXTRA_KEYS = '- "constraints": up to 5 objects {"file", "line", "fact"}: a rule the existing tests, test configuration or CI enforce that the change must keep (which test enumerates a public surface, which golden file pins an output and how it is regenerated, whether doctests run, which generated file must be resynced, what CI runs, which contributor document applies); cite the enforcing file.\n'

def _op(o):
    """"ops" is asked for as strings; the model sometimes returns {"file", "fact"} objects instead (4 of 194 v4 pages by 2026-11-18),
    which used to be printed as a Python dict. Render those as "file: fact"."""
    if isinstance(o, dict):
        f, fact = o.get("file"), o.get("fact")
        return f"{f}: {fact}" if f and fact else " ".join(str(v) for v in o.values())
    return str(o)

def render(j, cands):
    out = ["## Repository knowledge available", "", "Running tests here (measured at the current commit):"] + [f"- {_op(o)}" for o in j.get("ops", [])[:6]]
    if j.get("constraints"): out += ["", "Constraints the existing tests and CI enforce:"] + [f"- {c.get('file')}" + (f":{c.get('line')}" if c.get("line") else "") + f": {c.get('fact','')}" for c in j["constraints"][:5]]
    if j.get("where"): out += ["", "Where this task lands:"] + [f"- {w.get('file')}: {w.get('fact','')}" for w in j["where"][:6]]
    if j.get("pins"): out += ["", "Examples and assertions that pin current behaviour:"] + [f"- {p.get('file')}:{p.get('line')}: {p.get('fact','')}" for p in j["pins"][:5]]
    if j.get("registry"): out += ["", "Where a new element must be registered:"] + [f"- {r.get('file')}:{r.get('line')}: {r.get('fact','')}" for r in j["registry"][:4]]
    if j.get("consumers"): out += ["", "Other consumers of what this task changes:"] + [f"- {c.get('file')}: {c.get('fact','')}" for c in j["consumers"][:5]]
    if j.get("families"): out += ["", "Sibling sets (which members do the operation this task is about):"] + [f"- {f.get('dir')}: {f.get('fact','')}" for f in j["families"][:4]]
    page = "\n".join(out)
    return page if len(page) <= MAX_PAGE else page[:MAX_PAGE].rsplit("\n", 1)[0] + "\n(truncated)"

def family_text(t, cands):
    """Section 6 of the prompt, untruncated: lexical top-6 families (those holding a candidate file first) with member headers for the first 3."""
    qt = sel.tokens(task_text(t)); fams = closeloop.load("families", t["task"])
    rf = sorted(fams, key=lambda f: -sel.score(qt, sel.family_tokens(f)))[:6]
    fam_txt = []
    cand_dirs = {c["path"].rsplit("/", 1)[0] for c in cands}
    rf = sorted(rf, key=lambda f: 0 if f["content"]["dir"] in cand_dirs else 1)   # families that contain candidate files first
    for k, f in enumerate(rf):
        c = f["content"]; tm = c.get("template_commit") or {}
        fam_txt.append(f"{c['dir']} ({c.get('kind','file')}): members {', '.join(c['members'][:15])}; hubs {[h['path'] for h in c['hubs'][:2]]}; last addition touched {tm.get('files', [])[:12]}")
        if k < 3 and c.get("kind", "file") == "file":   # member headers (doc + definition lines) so the model can say which members do the task's operation
            for m in c["members"][:40]:
                txt = show(t["repo"], t["base"], c["dir"] + "/" + m, maxbytes=60_000) or ""
                hd = member_summary(txt, n=8)
                if hd: fam_txt.append(f"   -- {c['dir']}/{m}: " + " | ".join(x.strip()[:110] for x in hd))
    return "\n".join(fam_txt)

def author(t):
    os.makedirs(PAGES, exist_ok=True)
    files = ls_tree(t["repo"], t["base"])
    if CANDS:
        sj = json.load(open(f"{ROOT}/out/sel_{CANDS}/{t['task']}.json")); cands, terms = sj["candidates"], sj["terms"]
    else: cands, terms = select_files(t, files)
    pins, hubs, cons = extract(t, cands, files)
    fam_txt = family_text(t, cands)
    extra = extra_keys = ""; limit = 3500
    if EXTRA:
        from reb_author import evidence_bundle
        b = evidence_bundle(t)
        extra = EXTRA_SECTIONS.format(constraints=json.dumps(b["constraints"], ensure_ascii=False)[:6000] or "(none)", runcard_static=json.dumps(b["runcard_static"], ensure_ascii=False)[:4000] or "(none)")
        extra_keys = EXTRA_KEYS; limit = 4200
    prompt = PROMPT.format(task=task_text(t)[:6000], cands=json.dumps(cands, ensure_ascii=False)[:4000], pins=pins or "(none found)", hubs=hubs or "(none)", consumers=cons or "(none)", probe=probe_causes(t["task"]), families=fam_txt[:14000], extra=extra, extra_keys=extra_keys, limit=limit)
    txt, usage = call(prompt, effort=EFFORT.get(t["bench"], "medium"))
    m = re.search(r"\{.*\}", txt, re.S)
    try: j = json.loads(m.group(0)) if m else {}
    except Exception: j = {}
    page = render(j, cands)
    json.dump({"task": t["task"], "model": MODEL, "version": "v4" + ("c" if EXTRA else "") + (f"_{CANDS}" if CANDS else ""), "terms": terms, "candidates": cands, "usage": usage, "prompt_chars": len(prompt), "json": j}, open(f"{PAGES}/{t['task']}.json", "w"), ensure_ascii=False, indent=1)
    open(f"{PAGES}/{t['task']}.md", "w").write(page)
    return len(page), usage, len(prompt)

if __name__ == "__main__":
    import time
    bench = sys.argv[1]; only = set(sys.argv[2:])
    for t in [t for t in all_tasks(bench) if not only or t["task"] in only]:
        t0 = time.time()
        try: n, u, pc = author(t); print(f"{t['task']}\tpage {n} chars\tprompt {pc}\tin {u.get('input_tokens')} out {u.get('output_tokens')}\t{time.time()-t0:.0f}s", flush=True)
        except Exception as e:
            import traceback; traceback.print_exc(); print(f"{t['task']}\tERROR {e}", flush=True)
