#!/usr/bin/env python3
"""Run card, container half: pull each task image, run reb_probe.sh inside it (network off), keep the
outputs under out/runcard_dyn/<task>/, remove the image. One task at a time, resumable, disk-guarded.
Usage: runcard_container.py deepswe [TASK ...]      (Pro images are not available locally yet)
"""
import json, os, sys, subprocess, shutil, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import ROOT, all_tasks, OUT as STATIC
HERE = os.path.dirname(os.path.abspath(__file__))
DYN = f"{ROOT}/out/runcard_dyn"
MIN_FREE_GB = int(os.environ.get("REB_MIN_FREE_GB", "60"))   # per-batch override (2026-10-20)

def free_gb(path="/home"):
    s = os.statvfs(path); return s.f_bavail * s.f_frsize / 1e9

def sh(cmd, timeout=None):
    r = subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=timeout, errors="ignore")
    return r.returncode, r.stdout + r.stderr

def run_task(t, keep_image=False):
    task, img = t["task"], t["image"]
    d = f"{DYN}/{task}"; os.makedirs(d, exist_ok=True)
    if os.path.exists(f"{d}/meta.txt") and "done=" in open(f"{d}/meta.txt").read(): return "skip"
    if free_gb() < MIN_FREE_GB and not wait_for_space(): return f"STOP free {free_gb():.0f}G"
    card_src = f"{STATIC}/runcard.{task}.jsonl"
    card = json.loads(open(card_src).readline())["content"] if os.path.exists(card_src) else {"ecosystems": []}
    json.dump(card, open(f"{d}/card.json", "w"))
    t0 = time.time()
    rc, out = sh(f"docker pull -q {img}", timeout=1800)
    if rc != 0: open(f"{d}/pull_error.txt", "w").write(out); return f"pull failed rc={rc}"
    pull_s = time.time() - t0
    cmd = (f"docker run --rm --network none --cpus 2 --memory 8g --entrypoint bash --name reb_{task[:40]} "
           f"-v {d}:/reb_out -v {HERE}/reb_probe.sh:/reb_probe.sh:ro -v {d}/card.json:/reb_card.json:ro {img} /reb_probe.sh")
    t1 = time.time()
    try: rc, out = sh(cmd, timeout=5400)
    except subprocess.TimeoutExpired:
        sh(f"docker rm -f reb_{task[:40]}"); out = "HOST TIMEOUT 5400s"; rc = 124
    open(f"{d}/docker_run.txt", "w").write(f"rc={rc} pull_s={pull_s:.0f} run_s={time.time()-t1:.0f}\n{out[-20000:]}")
    if not keep_image:
        # vfs makes `docker rmi` take minutes; run it detached so the next pull overlaps with it. Never `docker system prune`
        # (it would remove other sessions' stopped containers).
        subprocess.Popen(["docker", "rmi", "-f", img], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return f"rc={rc} pull={pull_s:.0f}s run={time.time()-t1:.0f}s free={free_gb():.0f}G"

def wait_for_space():
    for _ in range(120):
        if free_gb() >= MIN_FREE_GB: return True
        time.sleep(30)
    return False

if __name__ == "__main__":
    bench = sys.argv[1]; only = set(a for a in sys.argv[2:] if not a.startswith("--")); keep = "--keep" in sys.argv
    tasks = [t for t in all_tasks(bench) if t.get("image") and (not only or t["task"] in only)]
    os.makedirs(DYN, exist_ok=True)
    for t in tasks:
        r = run_task(t, keep_image=keep)
        print(f"{time.strftime('%H:%M:%S')}\t{t['task']}\t{r}", flush=True)
        if r.startswith("STOP"): break
