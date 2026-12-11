#!/bin/bash
# Held-out confirmation (2026-11-18; 63 tasks, terra, two seeds, three arms): DeepSWE tasks never run on the REB line,
# terra + mini-swe-agent 2.4.2, two seeds, three arms. Plan and reading rule: docs 8.7.
#   none  no page                                  jobs runs/reb_pilot/tho_deepswe_none_seed{1,2}
#   v4    the full v4 page (out/reb_pages_v4)       jobs runs/reb_pilot/thov4_deepswe_reb_seed{1,2}
#   core  v4 page with only the run-card and where blocks (out/reb_pages_core, reb_obtain/make_core_pages.py)
#                                                  jobs runs/reb_pilot/thocore_deepswe_reb_seed{1,2}
# Same harness settings as the 11-17 terra runs (orc_*). Each seed gets a second pass that re-runs only tasks without a valid trial.
# Usage: bash reb_obtain/run_heldout63.sh none|v4|core TASKS.json
# Locations: override with environment variables (reb_obtain/rc_paths.py and README.md describe them).
RC_CODE=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
export REPOCUE_HOME=${REPOCUE_HOME:-$RC_CODE}
export REPOCUE_DATA=${REPOCUE_DATA:-$REPOCUE_HOME/data}
export DEEPSWE_HOME=${DEEPSWE_HOME:-$HOME/baselines/deep-swe}
cd "$RC_CODE"
AZ=${REPOCUE_AZURE_BASE:?set REPOCUE_AZURE_BASE to the model endpoint, ending in /openai/v1}; PK='["mcp","litellm==1.83.8","openai==2.24.0"]'
O=$REPOCUE_DATA/out; R=$REPOCUE_HOME/runs/reb_pilot
case "$1" in
  none) TAG=tho_; ARM=none; PG=$O/reb_pages_v4;;
  v4) TAG=thov4_; ARM=reb; PG=$O/reb_pages_v4;;
  core) TAG=thocore_; ARM=reb; PG=$O/reb_pages_core;;
  *) echo "none|v4|core TASKS.json"; exit 2;;
esac
T=$2; [ -s "$T" ] || { echo "no task file $T"; exit 2; }
L=$R/tho_$1.log
for S in 1 2; do
  for pass in 1 2; do
    echo "=== heldout $1 seed $S pass $pass tasks $(basename $T) start $(date -u +%T)" >> $L
    while [ -f $R/PAUSE ]; do echo "$(date -u +%T) PAUSE (daily guard)" >> $L; sleep 300; done
    env PILOT_TAG=$TAG PILOT_TASKS=$T PILOT_PAGES_DIR=$PG PILOT_MODEL=openai/gpt-5.6-terra PILOT_API_BASE=$AZ PILOT_EXTRA_PKGS="$PK" \
      bash reb_obtain/run_pilot_deepswe.sh $ARM $S 4 >> $L 2>&1
  done
done
echo "=== heldout $1 $(basename $T) all done $(date -u +%T)" >> $L
