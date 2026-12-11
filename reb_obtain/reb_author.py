#!/usr/bin/env python3
"""Author the task page: the model reads the obtainer evidence for one task and writes anchored,
procedural entries (run card paragraph, one line per selected family with its change-set recipe, one
line per constraint, the hooks); the page itself is rendered deterministically from the model's JSON
so every line keeps its anchor id. The model never sees the hidden tests, the gold patch or any
trajectory; it sees the task text and the repository at base, as the agent would.

Backend: gpt-5.6-luna through a local OpenAI-compatible proxy (not included), effort = the consumer's (DeepSWE high / Pro medium); env overrides below.
Usage: reb_author.py deepswe|pro TASK [TASK ...]   -> out/reb_pages/<task>.md, out/reb_pages/<task>.json
"""
import json, os, re, sys, time, urllib.request
import rc_paths
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import ROOT, OUT as ST, all_tasks  # noqa
import closeloop, select_taskpage as sel  # noqa

PAGES = f"{ROOT}/out/reb_pages"
# Backend (2026-10-21): the SAME model and reasoning effort as the consumer agent:
# gpt-5.6-luna, effort high for DeepSWE pages and medium for Pro pages (what each consumer runs
# with), via a local OpenAI-compatible proxy on 127.0.0.1:8787 (not included). REB_AUTHOR_BASE / REB_AUTHOR_MODEL / REB_AUTHOR_EFFORT /
# REB_AUTHOR_KEY override (Azure: base https://<resource>.services.ai.azure.com/openai/v1 + the luna.yaml key).
API = os.environ.get("REB_AUTHOR_BASE", "http://127.0.0.1:8787/v1")
MODEL = os.environ.get("REB_AUTHOR_MODEL", "gpt-5.6-luna")
EFFORT = {"deepswe": "high", "pro": "medium"}   # consumer effort per benchmark (DeepSWE luna high, Pro luna medium)

def _api_key():
    k = os.environ.get("REB_AUTHOR_KEY")
    if k: return k
    if "127.0.0.1" in API or "172.17.0.1" in API: return "local-proxy"   # the local proxy ignores the bearer
    for line in open(rc_paths.CONFIGS + "/luna.yaml"):
        if line.strip().startswith("api_key:"): return line.split(":", 1)[1].strip()
    return "x"
MAX_PAGE = 6500
PAGE_VERSION = "v3"   # v1 pages (hooks) in out/reb_pages_v1/, v2 (facts only) in out/reb_pages_v2/

def _log_cost(u):
    """Append one line per call to runs/reb_pilot/author_cost.log: litellm-style price for gpt-5.6-terra/luna
    ($2/M input, $0.2/M cached input, $12/M output); the local proxy is logged with cost 0."""
    try:
        inp = int(u.get("input_tokens") or 0); out = int(u.get("output_tokens") or 0)
        cached = int(((u.get("input_tokens_details") or {}).get("cached_tokens")) or 0)
        cost = 0.0 if ("127.0.0.1" in API or "172.17.0.1" in API) else ((inp - cached) * 2e-6 + cached * 0.2e-6 + out * 12e-6)
        with open(rc_paths.RUNS + "/author_cost.log", "a") as f:
            f.write(json.dumps({"ts": time.strftime("%Y-%m-%d %H:%M:%S"), "model": MODEL, "api": API.split("/")[2], "input": inp, "cached": cached, "output": out, "cost": round(cost, 4)}) + "\n")
    except Exception:
        pass

def call(prompt, effort="medium", max_retry=3):
    body = {"model": MODEL, "input": [{"role": "user", "content": prompt}], "reasoning": {"effort": os.environ.get("REB_AUTHOR_EFFORT", effort)}}
    for i in range(max_retry):
        try:
            req = urllib.request.Request(f"{API}/responses", data=json.dumps(body).encode(), headers={"Content-Type": "application/json", "Authorization": "Bearer " + _api_key()})
            r = json.load(urllib.request.urlopen(req, timeout=600))
            txt = "".join(c.get("text", "") for o in r.get("output", []) for c in (o.get("content") or []) if isinstance(c, dict))
            u = r.get("usage") or {}
            _log_cost(u)   # Azure spend of page authoring, read by a cost guard
            return txt, u
        except Exception as e:
            if i == max_retry - 1: raise
            time.sleep(20 * (i + 1))

_PRO_V2 = {}
def task_text(t):
    if t["bench"] == "deepswe": return sel.task_text(t)
    if t["bench"] == "pro_v2":   # instruction.md of the V2 Harbor task (PR description + requirements + interfaces)
        if not _PRO_V2:
            for line in open(f"{ROOT}/pro_v2_tasks.jsonl"):
                g = json.loads(line); _PRO_V2[g["instance_id"]] = g["problem_statement"]
        return _PRO_V2.get(t["task"], "")
    return ""   # v1 Pro (pro_gold.jsonl) was deleted on 2026-11-05

def dyn_summary(task):
    d = f"{ROOT}/out/runcard_dyn/{task}"
    if not os.path.exists(f"{d}/meta.txt"): return None
    meta = open(f"{d}/meta.txt").read()
    present = [l.split("=", 1)[1] for l in meta.splitlines() if l.startswith("tool_present=")]
    missing = [l.split("=", 1)[1] for l in meta.splitlines() if l.startswith("tool_missing=")]
    parts = ["[probe meta]\n" + "\n".join(l for l in meta.splitlines() if not l.startswith(("tool_present", "tool_missing")))
             + f"\ntools present in the container: {', '.join(present)}\ntools missing: {', '.join(missing)}"]
    for p in sorted(os.listdir(d)):
        if p.startswith("cmd-") and p.endswith(".log"):
            txt = open(f"{d}/{p}", errors="ignore").read()
            lines = txt.splitlines()
            keep = [l for l in lines if re.search(r"FAIL|ERROR|Error|error\[|passed|failed|panic|timed out|timeout|Timeout|Exceeded|ECONNREFUSED|EAI_AGAIN|refused|not running|ENOENT|not found|No module|ModuleNotFound|ImportError|cannot|\[reb\]|^\+ ", l)]
            parts.append(f"[{p}] first lines:\n" + "\n".join(lines[:12]) + "\n... matching lines:\n" + "\n".join(keep[:60]) + "\n... tail:\n" + "\n".join(lines[-15:]))
    return "\n\n".join(parts)[:9000]

def evidence_bundle(t):
    task = t["task"]
    fams = closeloop.load("families", task); cons = closeloop.load("constraints", task); cov = closeloop.load("covering", task); rc = closeloop.load("runcard", task)
    qt = sel.tokens(task_text(t))
    rf = sorted(fams, key=lambda f: -sel.score(qt, sel.family_tokens(f)))[:12]
    cmap = cov[0]["content"]["map"] if cov else {}
    rfiles = [f for f in sorted(cmap, key=lambda f: -sel.score(qt, sel.tokens(f.rsplit("/", 1)[-1]))) if sel.score(qt, sel.tokens(f.rsplit("/", 1)[-1])) > 0][:10]
    fam_txt = []
    for f in rf:
        c = f["content"]; tm = c.get("template_commit") or {}
        fam_txt.append({"id": f["id"], "dir": c["dir"], "kind": c["kind"], "members": c["members"][:20], "hubs": [{"path": h["path"], "lines": h["lines"][:6]} for h in c["hubs"][:2]],
                        "last_member_added": {"commit": tm.get("commit", "")[:10], "subject": tm.get("subject"), "files": tm.get("files", [])[:25], "n_files": tm.get("n_files", len(tm.get("files", [])))} if tm else None,
                        "tests_referencing": c["tests_referencing"][:5]})
    def trim_files(v):
        if isinstance(v, dict): return {p: l[:4] for p, l in list(v.items())[:10]}
        return list(v)[:12]
    con_txt = [{"id": r["id"], "slot": r["slot"], "content": {k: (v if k != "files" else trim_files(v)) for k, v in r["content"].items() if k in ("files", "ci_lines", "generated_files", "lines", "heads")}} for r in cons]
    for c in con_txt:
        if "heads" in c["content"]: c["content"]["heads"] = {k: v[:600] for k, v in list(c["content"]["heads"].items())[:4]}
        if "lines" in c["content"]: c["content"]["lines"] = c["content"]["lines"][:40]
    card = rc[0]["content"] if rc else {}
    card_small = {k: card[k] for k in card if k in ("ecosystems", "candidates", "env_hints", "notes", "pytest_config", "make_targets", "ci_runs", "package_json", "cargo_workspace_members")}
    if "ci_runs" in card_small: card_small["ci_runs"] = card_small["ci_runs"][:20]
    if "candidates" in card_small: card_small["candidates"] = card_small["candidates"][:20]
    return {"families": fam_txt, "constraints": con_txt, "covering": {f: cmap[f][:4] for f in rfiles}, "runcard_static": card_small, "runcard_probe": dyn_summary(task)}

PROMPT = """You are writing a short "repository knowledge page" for a coding agent that is about to work on one task in this repository, at the current commit, inside an offline container. You can only use the evidence below (command outputs collected at the current commit). Do not invent facts; every statement must be traceable to an evidence id or to a quoted line.

TASK (what the agent will be asked to do):
<<<
{task}
>>>

EVIDENCE
1. Run card, static (from the repository's own config files):
{runcard_static}

2. Run card, probe (what actually happened when the test commands ran at the current commit, network off; "rc" is the exit code; red tests here are red BEFORE any change):
{runcard_probe}

3. Candidate families (sibling files or directories an extension point enumerates; "hubs" register the members; "last_member_added" is the commit that last added a member and the files it touched; "tests_referencing" are tests that name the members):
{families}

4. Constraints pinned by tests, test configuration or CI (enum_test = tests that enumerate a public surface; golden = golden/snapshot files and how to regenerate them; doctest = doctests run by the test runner; generated = files that must be regenerated; ci_test_cmd = commands CI runs; doc_pointer = documents the repository ships for contributors):
{constraints}

5. Source files whose names match the task text, with the test files that name them:
{covering}

Write JSON with exactly these keys:
- "run": 3 to 8 short lines, each a measured FACT about running tests here, never an instruction: which test commands exist and what the probe measured for each (exit code, seconds, number of tests), which tests already fail at the current commit and why (environment, missing package, network), which commands hang or exceed 30 seconds (the agent's per-command limit; state the measured time and the failing packages so it can scope narrower), and which tools are missing. Prefer the probe over the static config when they disagree. Do not write "run X before submitting", "verify with", "make sure", or any other directive; the agent decides what to run.
- "families": list of up to 6 objects {{"id", "why": one sentence on how this task relates to it, "recipe": one sentence stating which files changed together when the last member was added (name them, from last_member_added and hubs)}}. Pick only families this task plausibly touches; empty list if none.
- "constraints": list of up to 5 objects {{"id", "rule": one sentence stating the invariant and the file that enforces it}}.
- "files": list of up to 6 objects {{"path", "tests": [up to 3 test files]}} for source files this task will likely edit, from section 5.
Every line states a fact about the repository or the container; none tells the agent what to do.
Keep the whole JSON under 3500 characters. Output only JSON."""

from common import show  # noqa

IMPORT_RE = re.compile(r"^\s*(import|from|use|require|#include|extern crate|package)\b|^\s*\"[\w./-]+\"\s*$|^\s*\}?\)?\s*$|^\s*#!?\[|^\s*[\w:]+,\s*$|^\s*\};?\s*$")   # also Rust attributes and the tail lines of multi-line `use {}` blocks
DEF_RE = re.compile(r"^\s*(pub(\(crate\))?\s+)?(def|class|fn|struct|enum|impl|trait|type|interface|export|func|const|let|var|mod)\b|^\s*(//[/!]|///|#|\*|/\*\*|\"\"\"|''\'|@)")

def member_summary(txt, n=16):
    """Doc comments and definition lines from the first 80 lines of a member file; imports dropped. Enough to say
    what the member does (job docs, class docstrings), which the raw file head (all imports) is not."""
    out = []
    for l in txt.splitlines()[:80]:
        if not l.strip() or IMPORT_RE.match(l): continue
        if DEF_RE.match(l) or len(out) < 3: out.append(l.rstrip())
        if len(out) >= n: break
    return out

def file_excerpts(t, j, bundle, budget=60_000):
    """What the second call reads, from the bare clone at the base commit: (1) for every member of up to 3 chosen file
    families (cap 40 members each) the first 12 non-empty lines, so the model can say which members have the property
    the task needs (job docs, class docstrings, module headers); (2) the likely files and the families' hubs in full
    heads (120 lines) plus their doctest examples."""
    fam_by = {f["id"]: f for f in bundle["families"]}
    heads, fulls = [], [f.get("path") for f in j.get("files", [])[:6] if f.get("path")]
    for f in j.get("families", [])[:3]:
        b = fam_by.get(f.get("id"))
        if not b or b.get("kind") not in (None, "file"): continue
        for m in b["members"][:40]:
            p = b["dir"] + "/" + m
            try: txt = show(t["repo"], t["base"], p, maxbytes=60_000) or ""
            except Exception: txt = ""
            ne = member_summary(txt)
            if ne: heads.append(f"--- {p}\n" + "\n".join(x[:160] for x in ne))
        fulls += [h["path"] for h in b["hubs"][:1]]
    out = []
    if heads: out.append("## Member headers (first 12 non-empty lines of each family member)\n" + "\n".join(heads))
    budget -= len(out[0]) if out else 0
    full_blocks = []
    for p in dict.fromkeys(fulls):
        try: txt = show(t["repo"], t["base"], p, maxbytes=200_000) or ""
        except Exception: txt = ""
        if not txt.strip(): continue
        lines = txt.splitlines(); head = "\n".join(lines[:120])[:6000]
        ex = []
        for i, l in enumerate(lines):
            if ">>>" in l: ex += [f"{i+1}: {x}" for x in lines[i:i+4]]
        block = f"### {p} ({len(lines)} lines)\n{head}\n" + (f"[docstring examples]\n" + "\n".join(ex[:60]) + "\n" if ex else "")
        if budget - len(block) < 0: break
        full_blocks.append(block); budget -= len(block)
    if full_blocks: out.append("## Likely files and hubs (first 120 lines; docstring examples with line numbers)\n" + "\n".join(full_blocks))
    return "\n\n".join(out)

PROMPT2 = """You are adding task-specific facts to a repository knowledge page for a coding agent. You see the task and the first lines of the files the page already points at (read at the current commit). Only use what is in the excerpts; cite file and line for every fact.

TASK:
<<<
{task}
>>>

FILE EXCERPTS:
{excerpts}

First decide what operation or data the task is about (e.g. moving or deleting elements, a new column kind, a new keyword, a linked field). Then write JSON {{"facts": [{{"file": "...", "line": N, "fact": "..."}}]}} with up to 6 facts, each ONE sentence stating something in these files that the task's change touches or must keep consistent. The FIRST fact must name, from the member headers, which sibling files perform that operation or consume that data (list them by file name) and state that the others do not, when the headers show it;
(a) which of the listed sibling files actually have the property the task needs (e.g. which passes move or delete elements, which consumers read the same data, which members implement the variant the task extends), and which do not;
(b) printed examples in docstrings or tests whose output changes if the task adds a value, kind, field or variant;
(c) enumerations, tables, registrations or exports the new element must appear in;
(d) other consumers of the data the task changes.
State facts only; never tell the agent what to do. If nothing in the excerpts qualifies, return {{"facts": []}}. Output only JSON."""

def specialize(t, j, bundle):
    ex = file_excerpts(t, j, bundle)
    if not ex.strip(): return [], {}
    txt, usage = call(PROMPT2.format(task=task_text(t)[:6000], excerpts=ex), effort=EFFORT.get(t["bench"], "medium"))
    m = re.search(r"\{.*\}", txt, re.S)
    try: facts = (json.loads(m.group(0)) if m else {}).get("facts", [])
    except Exception: facts = []
    return facts[:6], usage

def render(t, j, bundle):
    fam_by = {f["id"]: f for f in bundle["families"]}; con_by = {c["id"]: c for c in bundle["constraints"]}
    out = ["## Repository knowledge available", "", "Running tests here (measured at the current commit):"]
    for l in j.get("run", [])[:8]: out.append(f"- {l}")
    if j.get("families"):
        out += ["", "Extension points this task may touch (members are files that must change together):"]
        for f in j["families"][:8]:
            b = fam_by.get(f.get("id"))
            if not b: continue
            hubs = ", ".join(h["path"] for h in b["hubs"]) or "no single registration file found"
            out.append(f"- {b['dir']}: members {', '.join(b['members'][:12])}{'…' if len(b['members']) > 12 else ''}; registered in {hubs}. {f.get('why','')} {f.get('recipe','')}".strip())
    if j.get("constraints"):
        out += ["", "Constraints the existing tests and CI enforce:"]
        for c in j["constraints"][:5]:
            if c.get("id") in con_by or True: out.append(f"- {c.get('rule','')}")
    if j.get("files"):
        out += ["", "Likely files and the tests that cover them:"]
        for f in j["files"][:6]: out.append(f"- {f.get('path')}: {', '.join(f.get('tests', [])[:3])}")
    if j.get("task_facts"):
        out += ["", "Task-specific facts read from these files (at the current commit):"]
        for f in j["task_facts"][:6]: out.append(f"- {f.get('file')}:{f.get('line')}: {f.get('fact','')}")
    page = "\n".join(out)   # v2 (2026-10-20): no "Before editing/submitting" lines; the page carries facts only; v3 (10-23): + task-specific facts
    if len(page) > MAX_PAGE: page = page[:MAX_PAGE].rsplit("\n", 1)[0] + "\n(truncated)"
    return page

def author(t):
    os.makedirs(PAGES, exist_ok=True)
    bundle = evidence_bundle(t)
    prompt = PROMPT.format(task=task_text(t)[:6000], runcard_static=json.dumps(bundle["runcard_static"], ensure_ascii=False)[:5000], runcard_probe=(bundle["runcard_probe"] or "(probe not run yet)")[:9000],
                           families=json.dumps(bundle["families"], ensure_ascii=False)[:9000], constraints=json.dumps(bundle["constraints"], ensure_ascii=False)[:6000], covering=json.dumps(bundle["covering"], ensure_ascii=False)[:2500])
    txt, usage = call(prompt, effort=EFFORT.get(t["bench"], "medium"))
    m = re.search(r"\{.*\}", txt, re.S)
    j = json.loads(m.group(0)) if m else {"run": [], "families": [], "constraints": [], "files": [], "hooks": {}}
    picked = [f.get("id") for f in j.get("families", []) if f.get("id")]
    for b in bundle["families"][:6]:   # v3b: the lexical top-6 always stay on the page (model selection misses dropped sql-formatter's keywords family, query's persister tests)
        if b["id"] not in picked and len(j.setdefault("families", [])) < 8:
            j["families"].append({"id": b["id"], "why": "", "recipe": ""})
    j["task_facts"], usage2 = specialize(t, j, bundle)   # v3: second call over the selected files' contents
    usage = {"stage1": usage, "stage2": usage2, "input_tokens": (usage.get("input_tokens") or 0) + (usage2.get("input_tokens") or 0), "output_tokens": (usage.get("output_tokens") or 0) + (usage2.get("output_tokens") or 0)}
    page = render(t, j, bundle)
    json.dump({"task": t["task"], "model": MODEL, "effort": os.environ.get("REB_AUTHOR_EFFORT", EFFORT.get(t["bench"], "medium")), "api": API, "usage": usage, "prompt_chars": len(prompt), "json": j, "evidence_ids": {"families": [f["id"] for f in bundle["families"]], "constraints": [c["id"] for c in bundle["constraints"]]}}, open(f"{PAGES}/{t['task']}.json", "w"), ensure_ascii=False, indent=1)
    open(f"{PAGES}/{t['task']}.md", "w").write(page)
    return len(page), usage

if __name__ == "__main__":
    bench = sys.argv[1]; only = set(sys.argv[2:])
    for t in [t for t in all_tasks(bench) if not only or t["task"] in only]:
        t0 = time.time()
        try: n, u = author(t); print(f"{t['task']}\tpage {n} chars\tin {u.get('input_tokens')} out {u.get('output_tokens')}\t{time.time()-t0:.0f}s", flush=True)
        except Exception as e: print(f"{t['task']}\tERROR {e}", flush=True)
