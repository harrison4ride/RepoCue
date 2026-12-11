#!/usr/bin/env python3
"""Run card, static half (class operational): candidate test / lint / build commands and environment hints
read from the repository's own configuration at base. The container half (runcard_container.py) executes
the candidates and records what actually happens.

Sources: package.json scripts and packageManager, workspaces (pnpm-workspace.yaml, lerna, turbo),
Makefile / justfile / Taskfile targets, pyproject [tool.pytest.ini_options] / setup.cfg / pytest.ini / tox.ini,
go.mod / go.work, Cargo.toml workspace, rust-toolchain, .rustfmt.toml, CI workflow `run:` steps and `env:`.
Usage: runcard_static.py deepswe|pro [TASK ...]
"""
import re, sys, os, json
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import *  # noqa

def pkg_json(txt):
    try: j = json.loads(txt)
    except Exception: return {}
    return {"scripts": {k: v for k, v in (j.get("scripts") or {}).items() if re.search(r"test|lint|check|type|build|format|prettier|e2e|coverage|typings", k)},
            "packageManager": j.get("packageManager"), "workspaces": j.get("workspaces"), "engines": j.get("engines"), "type": j.get("type")}

def ini_sections(txt, heads):
    out = {}
    cur = None
    for line in txt.splitlines():
        m = re.match(r"^\s*\[([^\]]+)\]\s*$", line)
        if m: cur = m.group(1); continue
        if cur and any(cur.startswith(h) for h in heads) and line.strip() and not line.strip().startswith("#"):
            out.setdefault(cur, []).append(line.rstrip()[:200])
    return out

def run_task(t):
    repo, base, task = t["repo"], t["base"], t["task"]
    E = Entries(task, base, "runcard")
    files = set(ls_tree(repo, base))
    card = {"ecosystems": [], "candidates": [], "env_hints": [], "notes": []}
    raw = []
    def rd(p):
        if p in files:
            s = show(repo, base, p, 60_000) or ""; raw.append(f"=== {p} ===\n{s[:20_000]}"); return s
        return None
    # JavaScript / TypeScript
    pj = rd("package.json")
    if pj:
        info = pkg_json(pj); card["ecosystems"].append("node"); card["package_json"] = info
        pm = (info.get("packageManager") or "")
        runner = "pnpm" if pm.startswith("pnpm") or "pnpm-lock.yaml" in files or "pnpm-workspace.yaml" in files else "yarn" if pm.startswith("yarn") or "yarn.lock" in files else "bun" if "bun.lockb" in files or "bun.lock" in files else "npm"
        card["notes"].append(f"package manager: {runner}" + (f" ({pm})" if pm else ""))
        for k, v in (info.get("scripts") or {}).items():
            card["candidates"].append({"cmd": f"{runner} run {k}", "script": v[:200], "source": "package.json"})
        if "pnpm-workspace.yaml" in files or info.get("workspaces"):
            card["notes"].append("monorepo: run per package with pnpm --filter <pkg> / -C <dir> or yarn workspace")
            ws = rd("pnpm-workspace.yaml")
    # Python
    for p in ["pyproject.toml", "setup.cfg", "pytest.ini", "tox.ini", "noxfile.py"]:
        s = rd(p)
        if s is None: continue
        card["ecosystems"].append("python")
        if p == "pyproject.toml":
            sec = ini_sections(s, ["tool.pytest", "tool.ruff", "tool.mypy", "tool.black", "tool.coverage", "tool.poetry.scripts", "project.optional-dependencies", "tool.pdm.scripts", "tool.hatch.envs"])
            card["pytest_config"] = sec.get("tool.pytest.ini_options") or sec.get("tool.pytest") or []
            card["pyproject_sections"] = {k: v[:25] for k, v in sec.items()}
        elif p in ("setup.cfg", "pytest.ini", "tox.ini"):
            sec = ini_sections(s, ["tool:pytest", "pytest", "tox", "testenv", "flake8", "mypy"])
            card.setdefault("ini", {})[p] = {k: v[:25] for k, v in sec.items()}
            if p == "tox.ini":
                for k, v in sec.items():
                    if k.startswith("testenv"):
                        for l in v:
                            if re.match(r"\s*(commands|setenv|passenv)\s*=", l): card["candidates"].append({"cmd": l.strip()[:200], "source": "tox.ini " + k})
        card["candidates"].append({"cmd": "python -m pytest -q", "source": p})
    # Go
    gm = rd("go.mod")
    if gm:
        card["ecosystems"].append("go"); card["go_module"] = (re.search(r"^module\s+(\S+)", gm, re.M) or [None, ""])[1]
        if "go.work" in files: card["notes"].append("go.work present: `go test` may need GOWORK=off (and GOFLAGS=-mod=mod GOPROXY=off offline)"); rd("go.work")
        if "vendor/modules.txt" in files: card["notes"].append("vendored modules: build with -mod=vendor or default")
        card["candidates"].append({"cmd": "go build ./... && go test ./...", "source": "go.mod"})
    # Rust
    ct = rd("Cargo.toml")
    if ct:
        card["ecosystems"].append("rust")
        mem = re.search(r"\[workspace\][^\[]*members\s*=\s*\[([^\]]*)\]", ct, re.S)
        if mem: card["cargo_workspace_members"] = [m.strip().strip('"') for m in mem.group(1).split(",") if m.strip()][:40]; card["notes"].append("cargo workspace: prefer cargo test -p <crate>")
        for p in ["rust-toolchain", "rust-toolchain.toml", ".rustfmt.toml", "rustfmt.toml"]:
            s = rd(p)
            if s is not None: card["notes"].append(f"{p}: {s.strip()[:200]}")
        card["candidates"].append({"cmd": "cargo test", "source": "Cargo.toml"})
    # Make / just / Taskfile
    for p in ["Makefile", "justfile", "Taskfile.yml", "Taskfile.yaml"]:
        s = rd(p)
        if s is None: continue
        targets = re.findall(r"^([A-Za-z0-9_./-]+):(?:[^=\n]*)$", s, re.M) if p == "Makefile" else re.findall(r"^([A-Za-z0-9_-]+):", s, re.M)
        tt = [x for x in targets if re.search(r"test|check|lint|generate|build|fmt|format|verify|ci|golden|update", x, re.I)][:30]
        card.setdefault("make_targets", {})[p] = tt
        for x in tt[:12]:
            card["candidates"].append({"cmd": f"make {x}" if p == "Makefile" else f"{p.split('.')[0].lower()} {x}", "source": p})
    # CI workflows
    ci = sorted(f for f in files if re.match(r"^\.github/workflows/[^/]+\.ya?ml$|^\.gitlab-ci\.yml$|^\.circleci/config\.yml$", f))
    ci_runs, ci_env = [], {}
    for f in ci[:12]:
        s = rd(f) or ""
        for m in re.finditer(r"^\s*(?:-\s*)?run:\s*(\|?)\s*(.*)$", s, re.M):
            cmd = m.group(2).strip()
            if m.group(1) == "|":
                block = []
                for l in s[m.end():].splitlines()[1:]:
                    if l.strip() == "" or len(l) - len(l.lstrip()) > len(m.group(0)) - len(m.group(0).lstrip()): block.append(l.strip())
                    else: break
                cmd = " && ".join(block)[:300]
            if re.search(r"test|lint|check|build|tsc|mypy|ruff|pytest|cargo|go |vitest|jest|mocha|prettier|eslint|golangci|tox|nox|make", cmd): ci_runs.append({"file": f, "cmd": cmd[:300]})
        for m in re.finditer(r"^\s*([A-Z][A-Z0-9_]{2,})\s*:\s*['\"]?([^'\"\n#]{1,80})", s, re.M):
            k, v = m.group(1), m.group(2).strip()
            if k not in ("GITHUB_TOKEN",) and not k.startswith("INPUT_"): ci_env.setdefault(k, v)
    card["ci_runs"] = ci_runs[:60]; card["env_hints"] = [f"{k}={v}" for k, v in list(ci_env.items())[:40]]
    for p in ["AGENTS.md", "CLAUDE.md", "CONTRIBUTING.md", "CONTRIBUTING.rst", "HACKING.md", "DEVELOPMENT.md", "TESTING.md"]:
        if p in files: card["notes"].append(f"repository ships {p}")
    if not card["ecosystems"]: card["notes"].append("no recognised test configuration at root")
    E.add("operational", "runcard_static", card, f"git show {base[:12]}:package.json|pyproject.toml|Makefile|go.mod|Cargo.toml|.github/workflows/*", "\n\n".join(raw)[:400_000])
    return E.write()

if __name__ == "__main__":
    bench = sys.argv[1]; only = set(sys.argv[2:])
    for t in [t for t in all_tasks(bench) if not only or t["task"] in only]:
        t0 = time.time()
        try: n = run_task(t)
        except Exception as e: n = f"ERROR {e}"
        print(f"{t['task']}\t{n}\t{time.time()-t0:.0f}s", flush=True)
