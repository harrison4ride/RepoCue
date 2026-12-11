#!/usr/bin/env python3
"""Shared helpers for the offline REB obtainers (family table, constraint table, run card).

Every obtainer works on a bare clone at a base commit through git plumbing (ls-tree, grep, show, log);
nothing is checked out. Entries follow DESIGN.md §3: class, content (command output excerpt), anchor
(command + output hash + output file), producing_command, zero token cost.
"""
import json, os, re, subprocess, hashlib, time, glob, sys
import rc_paths
sys.path.insert(0, rc_paths.CODE + "/analysis/demand")
from gold_hunks import TEST_RE, DOC_RE  # noqa: E402

ROOT = rc_paths.DATA
OUT = f"{ROOT}/out/reb_static"
EVIDENCE = f"{OUT}/evidence"
CODE_EXT = {"py", "go", "ts", "tsx", "js", "jsx", "mjs", "cjs", "rs", "java", "rb", "kt", "cs", "c", "cc", "cpp", "h", "hpp", "swift", "php", "ex", "exs", "scala", "ne"}
SKIP_DIR = re.compile(r"(^|/)(node_modules|vendor|third_party|dist|build|out|target|\.git|__pycache__|\.venv|venv|site-packages|generated|fixtures?|testdata|__snapshots__|examples?|samples?|benchmarks?|bench|scripts?/dev)(/|$)")
HUB_NAMES = {"index", "mod", "__init__", "lib", "main", "all", "registry", "register", "plugins", "modules", "types"}
GENERIC_STEMS = {"index", "utils", "util", "types", "base", "common", "core", "main", "lib", "mod", "test", "tests", "helpers", "helper", "config", "const", "constants", "errors", "error", "models", "model", "schema", "api", "app", "server", "client", "handler", "handlers", "service", "services", "data", "io", "fs", "http", "net", "cli", "cmd", "run", "init", "setup", "version", "logger", "log", "cache", "store", "state", "context", "events", "event", "message", "messages", "parser", "lexer", "token", "tokens", "ast", "node", "nodes", "value", "values", "string", "number", "array", "object", "map", "set", "list", "item", "items", "key", "keys", "name", "names", "path", "paths", "file", "files", "dir", "env", "format", "render", "view", "views", "page", "pages", "route", "routes", "router", "default", "defaults", "options", "option", "args", "params", "result", "results", "status", "stats", "meta", "info", "doc", "docs", "readme", "generate", "builder", "build", "runner", "loader", "writer", "reader", "stream", "filter", "filters", "sort", "query", "queries", "command", "commands", "plugin", "driver", "engine", "manager", "controller", "provider", "providers", "resolver", "validator", "validate", "check", "checks", "rule", "rules", "job", "jobs", "task", "tasks", "worker", "pool", "proxy", "wrapper", "adapter", "adapters", "transport", "table", "column", "row", "field", "fields", "form", "input", "output", "request", "response", "session", "user", "users", "auth", "token", "id", "ids", "date", "time", "timer", "clock", "math", "random", "crypto", "hash", "json", "yaml", "xml", "html", "css", "markdown", "text", "color", "colors", "style", "styles", "theme", "layout", "widget", "widgets", "component", "components", "element", "elements", "dom", "window", "document", "screen", "image", "images", "icon", "icons", "font", "fonts", "audio", "video", "media", "sql", "db", "database", "migration", "migrations", "seed", "fixture", "mock", "mocks", "stub", "spy", "snapshot"}

def sha(s): return hashlib.sha256(s.encode("utf-8", "ignore")).hexdigest()

def git(repo, *args, timeout=300):
    r = subprocess.run(["git", "-C", repo, *args], capture_output=True, text=True, timeout=timeout, errors="ignore")
    return r.returncode, r.stdout

def ls_tree(repo, base):
    rc, out = git(repo, "ls-tree", "-r", "--name-only", base)
    return out.splitlines()

def show(repo, base, path, maxbytes=400_000):
    rc, out = git(repo, "show", f"{base}:{path}")
    return out[:maxbytes] if rc == 0 else None

def is_code(path):
    ext = path.rsplit(".", 1)[-1] if "." in path.rsplit("/", 1)[-1] else ""
    return ext in CODE_EXT

def is_test(path): return bool(TEST_RE.search(path))
def is_doc(path): return bool(DOC_RE.search(path))
def skip(path): return bool(SKIP_DIR.search(path))

def deepswe_tasks():
    return json.load(open(f"{ROOT}/out/deepswe_tasks_base.json"))

def pro_tasks(only_selected=True):
    sel = {json.loads(l)["trial"] for l in open(f"{ROOT}/out/read500_selection.jsonl") if '"pro"' in l}
    if os.environ.get("REB_PRO_IDS"):  # explicit instance list (one id per line, or a json list)
        txt = open(os.environ["REB_PRO_IDS"]).read().strip()
        sel = set(json.loads(txt)) if txt.startswith("[") else {l.strip() for l in txt.splitlines() if l.strip()}
    images = json.load(open(f"{ROOT}/out/pro_images.json")) if os.path.exists(f"{ROOT}/out/pro_images.json") else {}
    rows = []
    for line in open(f"{ROOT}/pro_gold.jsonl"):
        g = json.loads(line)
        if only_selected and g["instance_id"] not in sel: continue
        name = g["repo"].split("/")[-1]
        rows.append({"task": g["instance_id"], "repo_dir": name, "base": g["base_commit"], "lang": g["repo_language"], "bench": "pro", "image": images.get(g["instance_id"])})
    return rows

def pro_v2_tasks():
    """SWE-bench Pro V2 (2026-11-05): rows written by the v2 selection from the HF parquet + the Harbor task dirs
    (data/demand_audit/pro_v2_tasks.jsonl). The statement is the task's instruction.md, i.e. exactly what the agent sees
    (PR description + requirements + interfaces). REB_PRO_IDS (one id per line or a json list) narrows the set."""
    sel = None
    if os.environ.get("REB_PRO_IDS"):
        txt = open(os.environ["REB_PRO_IDS"]).read().strip()
        sel = set(json.loads(txt)) if txt.startswith("[") else {l.strip() for l in txt.splitlines() if l.strip()}
    rows = []
    for line in open(f"{ROOT}/pro_v2_tasks.jsonl"):
        g = json.loads(line)
        if sel is not None and g["instance_id"] not in sel: continue
        rows.append({"task": g["instance_id"], "repo_dir": g["repo_dir"], "base": g["base_commit"], "lang": g["repo_language"], "bench": "pro_v2", "image": g["docker_image"]})
    return rows

def all_tasks(bench):
    if bench == "deepswe":
        rows = deepswe_tasks()
        for r in rows: r["bench"] = "deepswe"; r["repo"] = f"{ROOT}/repos/deepswe/{r['repo_dir']}"
        return rows
    if bench == "pro_v2":
        rows = pro_v2_tasks()
        for r in rows: r["repo"] = f"{ROOT}/repos/pro_v2/{r['repo_dir']}"
        return rows
    rows = pro_tasks()
    for r in rows: r["repo"] = f"{ROOT}/repos/pro/{r['repo_dir']}"
    return rows

class Entries:
    """Collects entries for one task and writes evidence files."""
    def __init__(self, task, base, kind):
        self.task, self.base, self.kind = task, base, kind
        self.rows = []
        os.makedirs(f"{EVIDENCE}/{task}", exist_ok=True)
    def add(self, cls, slot, content, cmd, output, extra=None):
        i = len(self.rows)
        ev = f"{EVIDENCE}/{self.task}/{self.kind}-{i:03d}.txt"
        open(ev, "w").write(output or "")
        row = {"id": f"{self.kind}-{self.task}-{i:03d}", "class": cls, "slot": slot, "content": content,
               "anchor": {"kind": "command", "cmd": cmd, "cwd": "/app", "rc": 0, "output_sha256": sha(output or ""), "output_path": os.path.relpath(ev, OUT)},
               "producing_command": f"reb_obtain/{self.kind}.py", "token_cost": {"input": 0, "output": 0},
               "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "task_id": self.task, "commit": self.base, "step": None}
        if extra: row.update(extra)
        self.rows.append(row)
        return row
    def write(self):
        os.makedirs(OUT, exist_ok=True)
        with open(f"{OUT}/{self.kind}.{self.task}.jsonl", "w") as f:
            for r in self.rows: f.write(json.dumps(r, ensure_ascii=False) + "\n")
        return len(self.rows)
