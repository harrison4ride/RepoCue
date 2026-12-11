#!/usr/bin/env python3
"""Step-2 selection by a model instead of the script (2026-10-28): which files does this task land in?
Three selectors produce the same candidate format the v4 author consumes ({path, hits, terms, how}):
  script   the v4 rule (identifier grep top 12 + 6 import neighbours)            -> out/reb_pages_v4/<task>.json (already there)
  llm      one terra call over a pool of ~100 files with path, matched terms and a header excerpt; it ranks up to 14
  decision gpt-6-luna decisions API: per pool file one score question (Not involved / Read / Edit); rank by P(Edit)
Pool (same for llm and decision): identifier-grep top 60 + import neighbours of the top 8 + members of the lexical
top-6 families (10 each), deduped, cap 110. The pool is wider than the script's cut-off so the model can overrule the ranking.
Usage: reb_select.py llm|decision deepswe|pro [TASK ...]   -> out/sel_<name>/<task>.json
       reb_select.py report [deepswe|pro]                   -> gold recall@14/@6 of script vs llm vs decision"""
import json, os, re, sys, time, collections
import rc_paths
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import ROOT, all_tasks, ls_tree, is_code, is_test, is_doc, skip  # noqa
from families import stem  # noqa
import closeloop, select_taskpage as sel  # noqa
import reb_author_v4 as v4  # noqa
from reb_author import call, task_text, member_summary, show  # noqa
from page_coverage import gold_files  # noqa
OUT = f"{ROOT}/out"
DEC_PRICE_IN = 0.10 / 1e6     # gpt-6-luna list price, third-party pricing pages 2026-10-28; decisions return 0 output tokens

def pool(t):
    files = ls_tree(t["repo"], t["base"])
    code = [f for f in files if is_code(f) and not is_test(f) and not is_doc(f) and not skip(f)]
    terms = v4.statement_terms(task_text(t))
    hits, why = v4.grep_files(t["repo"], t["base"], terms, code)
    ranked = [p for p, _ in hits.most_common(60)]
    by_stem = collections.defaultdict(list)
    for f in code: by_stem[stem(f)].append(f)
    neigh = collections.Counter()
    for p in ranked[:8]:
        txt = show(t["repo"], t["base"], p, maxbytes=120_000) or ""
        for s in v4.import_stems(txt):
            for f in by_stem.get(s, []):
                if f not in ranked: neigh[f] += 1
    qt = sel.tokens(task_text(t)); fams = closeloop.load("families", t["task"])
    rf = sorted(fams, key=lambda f: -sel.score(qt, sel.family_tokens(f)))[:6]
    fam_members = []
    for f in rf:
        c = f["content"]
        if c.get("kind", "file") != "file": continue
        for m in c["members"][:10]:
            p = c["dir"] + "/" + m
            if p in code and p not in ranked: fam_members.append(p)
    order = ranked + [p for p, _ in neigh.most_common(12)] + fam_members
    seen = []; src = {}
    for p, how in [(p, "grep") for p in ranked] + [(p, "import neighbour") for p, _ in neigh.most_common(12)] + [(p, "family member") for p in fam_members]:
        if p not in seen: seen.append(p); src[p] = how
    seen = seen[:110]
    dossier = []
    for p in seen:
        txt = show(t["repo"], t["base"], p, maxbytes=60_000) or ""
        hd = member_summary(txt, n=6)
        dossier.append({"path": p, "how": src[p], "hits": hits.get(p, 0), "terms": sorted(why.get(p, set()))[:6], "lines": txt.count("\n"),
                        "head": " | ".join(x.strip()[:100] for x in hd)[:400]})
    tree = collections.Counter(f.rsplit("/", 1)[0] if "/" in f else "." for f in code)
    return dossier, terms, tree, code

def tree_text(tree, cap=120):
    rows = sorted(tree.items(), key=lambda kv: -kv[1])[:cap]
    return "\n".join(f"{d}/ ({n} source files)" for d, n in sorted(rows))

LLM_PROMPT = """A coding agent is about to implement ONE task in this repository at the current commit. Decide which source files the task's change will have to edit. You see: the task, the directory layout (source files per directory), and a pool of candidate files with the task identifiers found in each (by whole-word grep), how the file entered the pool, and a header excerpt. Files outside the pool may be named if the layout and the task make them clearly necessary.

TASK:
<<<
{task}
>>>

DIRECTORY LAYOUT:
{tree}

CANDIDATE POOL (path | entered via | #identifiers matched: which | lines | header excerpt):
{pool}

Return JSON only: {{"files": [{{"path": "...", "why": "one sentence"}}, ...]}} with at most 14 files, most certainly edited first. Name only files that exist. Do not include test files."""

def select_llm(t, d, terms, tree, code):
    rows = [f"{x['path']} | {x['how']} | {x['hits']}: {', '.join(x['terms'])} | {x['lines']} lines | {x['head']}" for x in d]
    prompt = LLM_PROMPT.format(task=task_text(t)[:6000], tree=tree_text(tree), pool="\n".join(rows)[:48000])
    txt, usage = call(prompt, effort="medium")
    m = re.search(r"\{.*\}", txt, re.S)
    try: j = json.loads(m.group(0)) if m else {}
    except Exception: j = {}
    codeset = set(code); byp = {x["path"]: x for x in d}
    cands = []
    for f in j.get("files", [])[:14]:
        p = (f.get("path") or "").strip().lstrip("./")
        if p in codeset and p not in [c["path"] for c in cands]:
            x = byp.get(p, {}); cands.append({"path": p, "hits": x.get("hits", 0), "terms": x.get("terms", []), "how": "llm" + ("" if p in byp else " (outside pool)"), "why": f.get("why", "")})
    return cands, usage, len(prompt)

LEVELS = [{"label": "Not involved", "description": "Implementing the task neither edits nor needs this file."},
          {"label": "Read", "description": "The implementer must read or understand this file, but the change does not edit it."},
          {"label": "Edit", "description": "The change must edit this file (add, modify or remove code in it)."}]

def decide(inp, qs, max_retry=3):
    """POST /v1/decisions (the SDK's client.decisions.create; plain urllib so the pipeline's system python needs no new package)."""
    import urllib.request
    key = open(rc_paths.CONFIGS + "/openai_decision.txt").read().strip()
    body = json.dumps({"model": "gpt-6-luna", "input": inp, "questions": qs}).encode()
    for i in range(max_retry):
        try:
            req = urllib.request.Request("https://api.openai.com/v1/decisions", data=body, headers={"Content-Type": "application/json", "Authorization": "Bearer " + key})
            return json.load(urllib.request.urlopen(req, timeout=120))
        except Exception as e:
            if i == max_retry - 1: raise
            time.sleep(10 * (i + 1))

def select_decision(t, d, terms, tree, code, batch=12):
    task = task_text(t)[:6000]
    scored = []; usage = collections.Counter(); calls = 0
    for i in range(0, len(d), batch):
        chunk = d[i:i + batch]
        inp = "TASK:\n<<<\n" + task + "\n>>>\n\nDIRECTORY LAYOUT:\n" + tree_text(tree, cap=80) + "\n\nFILES:\n" + "\n".join(
            f"[F{k+1}] {x['path']} (entered via {x['how']}; matched task identifiers: {', '.join(x['terms']) or 'none'}; {x['lines']} lines)\n     header: {x['head']}" for k, x in enumerate(chunk))
        qs = [{"type": "score", "name": f"F{k+1}", "instructions": f"Consider file [F{k+1}] {x['path']}. Rate whether implementing the task described above requires editing this file.", "levels": LEVELS} for k, x in enumerate(chunk)]
        r = decide(inp, qs); calls += 1
        u = r.get("usage") or {}
        usage["input_tokens"] += u.get("input_tokens", 0); usage["output_tokens"] += u.get("output_tokens", 0)
        for a in r.get("answers", []):
            k = int(a["name"][1:]) - 1; x = chunk[k]
            pr = {p["label"]: p["probability"] for p in a.get("probabilities", [])}
            scored.append({"path": x["path"], "hits": x["hits"], "terms": x["terms"], "how": "decision", "p_edit": pr.get("Edit", 0.0), "p_read": pr.get("Read", 0.0), "score": a.get("score")})
    scored.sort(key=lambda s: (-s["p_edit"], -s["p_read"]))
    cost = usage["input_tokens"] * DEC_PRICE_IN
    return scored, dict(usage, calls=calls, cost=cost), scored[:14]

def run(name, bench, only):
    os.makedirs(f"{OUT}/sel_{name}", exist_ok=True)
    for t in all_tasks(bench):
        if only and t["task"] not in only: continue
        if not gold_files(bench, t["task"]): continue
        if os.path.exists(f"{OUT}/sel_{name}/{t['task']}.json"): continue
        t0 = time.time()
        try:
            d, terms, tree, code = pool(t)
            if name == "llm":
                cands, usage, pc = select_llm(t, d, terms, tree, code); extra = {"prompt_chars": pc}
            else:
                scored, usage, cands = select_decision(t, d, terms, tree, code); extra = {"scored": scored}
            json.dump({"task": t["task"], "selector": name, "pool_size": len(d), "terms": terms, "candidates": cands, "usage": usage, **extra}, open(f"{OUT}/sel_{name}/{t['task']}.json", "w"), ensure_ascii=False, indent=1)
            print(f"{t['task']}\tpool {len(d)}\tcands {len(cands)}\tusage {usage}\t{time.time()-t0:.0f}s", flush=True)
        except Exception as e:
            import traceback; traceback.print_exc(); print(f"{t['task']}\tERROR {e}", flush=True)

def report(benches):
    for bench in benches:
        tot = collections.Counter(); n_tasks = 0; per = []
        for t in all_tasks(bench):
            gold = gold_files(bench, t["task"])
            if not gold: continue
            sets = {}
            p = f"{OUT}/reb_pages_v4/{t['task']}.json"
            if os.path.exists(p): sets["script"] = [c["path"] for c in json.load(open(p))["candidates"]]
            for name in ("llm", "decision"):
                p = f"{OUT}/sel_{name}/{t['task']}.json"
                if os.path.exists(p): sets[name] = [c["path"] for c in json.load(open(p))["candidates"]]
            if len(sets) < 2: continue
            n_tasks += 1; tot["gold"] += len(gold); row = {"task": t["task"], "gold": len(gold)}
            for name, lst in sets.items():
                r14 = sum(1 for g in gold if g in lst[:14]); r6 = sum(1 for g in gold if g in lst[:6])
                tot[name + "@14"] += r14; tot[name + "@6"] += r6; tot[name + "_any"] += (r14 > 0); tot[name + "_n"] += 1
                row[name] = (r14, r6)
            per.append(row)
        print(f"\n== {bench}: {n_tasks} tasks, {tot['gold']} gold source files")
        print(f"  {'selector':10s} {'tasks':>5s} {'gold@14':>8s} {'%':>6s} {'gold@6':>7s} {'%':>6s} {'tasks>=1':>9s}")
        for name in ("script", "llm", "decision"):
            if tot[name + "_n"]:
                print(f"  {name:10s} {tot[name+'_n']:5d} {tot[name+'@14']:8d} {100*tot[name+'@14']/tot['gold']:6.1f} {tot[name+'@6']:7d} {100*tot[name+'@6']/tot['gold']:6.1f} {tot[name+'_any']:9d}")
        for a, b in (("script", "llm"), ("script", "decision"), ("llm", "decision")):
            rows = [r for r in per if a in r and b in r]
            if rows:
                w = sum(1 for r in rows if r[b][0] > r[a][0]); l = sum(1 for r in rows if r[b][0] < r[a][0])
                print(f"  {b} vs {a} per task (gold@14): {b} better {w}, worse {l}, tie {len(rows)-w-l}")

if __name__ == "__main__":
    if sys.argv[1] == "report": report(sys.argv[2:] or ["deepswe", "pro"])
    else: run(sys.argv[1], sys.argv[2], set(sys.argv[3:]))
