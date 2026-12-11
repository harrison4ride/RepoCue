#!/usr/bin/env bash
# Plug-in variant of run_pilot_deepswe.sh (2026-11-21): same harness, model route through tools/reb_plugin_gateway.py.
# REB pilot on DeepSWE (2026-10-19): the OFFICIAL configuration path (Pier's built-in mini-swe-agent 2.4.2,
# mini.yaml, luna high through the Responses API, agent commits, task verifier grades), exactly as
# runs/deepswe-runs/deepswe_offcfg/run_offcfg.sh, with two differences:
#   - the model route is a local proxy on the docker bridge (Azure via PILOT_API_BASE/PILOT_API_KEY)
#   - the REB arm passes --ak config_file=<per-task yaml> whose agent.instance_template is the stock 2.4.2
#     template with the task page inserted after the task text (the None arm passes no config_file: stock prompt)
# Usage: PLUGIN_MODE=after|before|pass run_plugin_deepswe.sh reb SEED [N_PARALLEL]   (other PILOT_* variables as in run_pilot_deepswe.sh)
set -u
# Locations: override with environment variables (reb_obtain/rc_paths.py and README.md describe them).
RC_CODE=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
export REPOCUE_HOME=${REPOCUE_HOME:-$RC_CODE}
export REPOCUE_DATA=${REPOCUE_DATA:-$REPOCUE_HOME/data}
export DEEPSWE_HOME=${DEEPSWE_HOME:-$HOME/baselines/deep-swe}
ARM=$1; SEED=$2
# parallelism is read from runs/reb_pilot/PARALLEL at start (vfs: one Pier trial costs tens of GB while it builds),
# falling back to the 3rd argument; each worker also waits for FLOOR_GB free before starting a trial
FLOOR_GB=${FLOOR_GB:-35}
# N: runs/reb_pilot/PARALLEL if present, else 2 when >=120G free at start, else 1 (watch the disk)
if [ -s $REPOCUE_HOME/runs/reb_pilot/PARALLEL ]; then N=$(cat $REPOCUE_HOME/runs/reb_pilot/PARALLEL); elif [ "$(df -BG --output=avail /home | tail -1 | tr -dc '0-9')" -ge 120 ]; then N=2; else N=1; fi
N=${PILOT_N:-$N}   # per-run override of the parallelism (2026-11-22)
TAG=${PILOT_TAG:-}   # prefix of the jobs dir, e.g. r2_ or v2_
export PILOT_PAGES_DIR=${PILOT_PAGES_DIR:-$REPOCUE_DATA/out/reb_pages}   # page dir for the REB arm (oracle pages: reb_pages_oracle)
# Backend (2026-10-21: the same model as the page author): a local OpenAI-compatible
# proxy bound to the docker bridge on port 80 (not included; Pier's squid
# egress allows only ports 80/443 to the API host, and containers cannot reach 127.0.0.1). Set
# PILOT_API_BASE=https://<resource>.services.ai.azure.com/openai/v1 PILOT_API_KEY=<luna.yaml key> to use Azure
# instead (the 10-19/10-20 runs after 20:40 did). The key is never echoed.
# Plug-in runs (2026-11-21, docs 8.19): the model route is the host gateway tools/reb_plugin_gateway.py on the docker bridge,
# port 443 (Pier's squid allows ports 80 and 443; port 80 is taken by another gateway). MODE = after | before | pass.
# The container gets the gateway token only; the gateway holds the model key. Neither is echoed.
MODE=${PLUGIN_MODE:?PLUGIN_MODE=after|before|pass}
GW=$REPOCUE_HOME/runs/reb_pilot/plugin_gateway
API_BASE=http://172.17.0.1:443/$MODE
API_KEY=$(cat $GW/token.txt)
curl -sf -m 5 http://172.17.0.1:443/health >/dev/null || { echo "FATAL: plug-in gateway not reachable (start tools/reb_plugin_gateway.py first)"; exit 2; }
[ -n "$API_KEY" ] || { echo "FATAL: no gateway token"; exit 2; }
# litellm 1.106.0 (PyPI 2026-10-18) imports `mcp` in its Responses path; the agent container installs the newest
# litellm at trial time (mini-swe-agent 2.4.2 pins only >=1.75.5), so the package is added at install time.
EXTRA_PKGS=${PILOT_EXTRA_PKGS:-'["mcp"]'}
P=$REPOCUE_HOME; R=$REPOCUE_DATA
JOBS=$P/runs/reb_pilot/${TAG}deepswe_${ARM}_seed${SEED}; mkdir -p "$JOBS" "$P/runs/reb_pilot/cfg"
TASKS_FILE=${PILOT_TASKS:-$R/out/pilot_deepswe_tasks.json}
TASKS=$(python3 -c "import json;print(' '.join(json.load(open('$TASKS_FILE'))))")
cd $DEEPSWE_HOME
echo "=== PILOT DEEPSWE arm=$ARM seed=$SEED start $(date -u +%T) tasks=$(echo $TASKS | wc -w) N=$N model=${PILOT_MODEL:-openai/gpt-5.6-luna} api=$API_BASE jobs=$JOBS"
run_one() {
  t=$1
  # finished = a trial with a verifier reward AND no exception.txt (Pier still grades an errored agent run).
  # DeepSWE tasks write verifier/reward.json; SWE-bench Pro V2 (Harbor) tasks write verifier/reward.txt (seen 2026-11-05).
  for tr in "$JOBS/$t"/*/*__*/; do { [ -f "$tr/verifier/reward.json" ] || [ -f "$tr/verifier/reward.txt" ]; } && [ ! -f "$tr/exception.txt" ] && { echo "skip $t"; return; }; done
  CFG=()
  if [ "$ARM" = "reb" ]; then
    y=$P/runs/reb_pilot/cfg/${TAG}${t}.yaml
    python3 - "$t" "$y" <<'PY'
import sys, re, os
task, out = sys.argv[1], sys.argv[2]
base = open(os.environ["REPOCUE_DATA"] + "/out/mini_2.4.2.yaml").read()
page = open(os.path.join(os.environ.get("PILOT_PAGES_DIR", os.environ["REPOCUE_DATA"] + "/out/reb_pages"), f"{task}.md")).read().strip()
m = re.search(r"^  instance_template: \|\n((?:    .*\n|\n)+?)(?=^  [a-z_]+:)", base, re.M)
tpl = m.group(1)
block = "\n    {% raw %}\n" + "\n".join("    " + l for l in page.splitlines()) + "\n    {% endraw %}\n\n"
tpl2 = tpl.replace("    Please solve this issue: {{task}}\n", "    Please solve this issue: {{task}}\n" + block, 1)
assert tpl2 != tpl
open(out, "w").write("agent:\n  instance_template: |\n" + tpl2)
PY
    CFG=(--ak "config_file=$y")
  fi
  mkdir -p "$JOBS/$t"
  # This line has its own daily spending limit, kept by reb_obtain/plugin_budget_guard.py through PAUSE.plugin.
  # The shared PAUSE file of the other guard is not touched and not read here.
  while [ -f "$P/runs/reb_pilot/PAUSE.plugin" ]; do echo "$(date -u +%T) $t waiting: PAUSE.plugin (plug-in daily limit)"; sleep 300; done
  while [ "$(df -BG --output=avail /home | tail -1 | tr -dc '0-9')" -lt "$FLOOR_GB" ]; do echo "$(date -u +%T) $t waiting: disk < ${FLOOR_GB}G"; sleep 120; done
  echo "start $t $(date -u +%T) free=$(df -BG --output=avail /home | tail -1 | tr -d ' ')"
  .venv-pier/bin/pier run -p "${PILOT_TASKS_ROOT:-$DEEPSWE_HOME/tasks}" -i "$t" --agent mini-swe-agent \
    --model "${PILOT_MODEL:-openai/gpt-5.6-luna}" --ak version=2.4.2 --ak model_class=litellm_response \
    --ak 'model_kwargs={"reasoning": {"effort": "high", "summary": "auto"}, "store": false, "include": ["reasoning.encrypted_content"]}' \
    --ak "extra_python_packages=$EXTRA_PKGS" "${CFG[@]}" --ae OPENAI_API_KEY=$API_KEY --ae OPENAI_API_BASE=$API_BASE/t/$t/v1 \
    --jobs-dir "$JOBS/$t" --n-concurrent 1 --no-delete > "$JOBS/$t/pier.log" 2>&1
  echo "done $t rc=$? $(date -u +%T) free=$(df -BG --output=avail /home | tail -1 | tr -d ' ')"
}
export -f run_one; export ARM JOBS P R API_BASE API_KEY EXTRA_PKGS FLOOR_GB TAG PILOT_PAGES_DIR PILOT_MODEL PILOT_TASKS_ROOT
printf '%s\n' $TASKS | xargs -P "$N" -I{} bash -c 'run_one {}'
echo "=== PILOT DEEPSWE arm=$ARM seed=$SEED done $(date -u +%T)"
