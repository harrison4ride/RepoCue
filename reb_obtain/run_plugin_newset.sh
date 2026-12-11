#!/bin/bash
# New set (2026-11-22): 20 development tasks (runs/reb_pilot/newset_dev20_tasks.json = openq_deepswe20) and the 11 tasks of
# the October pilots that have no v4-era terra runs (newset_pilot11_tasks.json). terra + mini-swe-agent 2.4.2, every arm
# through tools/reb_plugin_gateway.py so that all arms share the day, the machine and the route. docs 8.22.
#   none    no page                 mode pass     jobs runs/reb_pilot/pn_deepswe_none_seed{1,2}
#   v4      v4 page at the start    mode pass     jobs runs/reb_pilot/pv_deepswe_reb_seed{1,2}
#   v4d     v4d page (= base)       mode pass     jobs runs/reb_pilot/pvd_deepswe_reb_seed{1,2}
#   after   v4d page + plug-in      mode after    jobs runs/reb_pilot/pad_deepswe_reb_seed{1,2}
#   before  v4d page + plug-in      mode before   jobs runs/reb_pilot/pbd_deepswe_reb_seed{1,2}
# Both seeds one after the other, two passes each. Honours runs/reb_pilot/PAUSE.plugin.
# Usage: PILOT_N=k bash reb_obtain/run_plugin_newset.sh none|v4|v4d|after|before TASKS.json
# Locations: override with environment variables (reb_obtain/rc_paths.py and README.md describe them).
RC_CODE=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
export REPOCUE_HOME=${REPOCUE_HOME:-$RC_CODE}
export REPOCUE_DATA=${REPOCUE_DATA:-$REPOCUE_HOME/data}
export DEEPSWE_HOME=${DEEPSWE_HOME:-$HOME/baselines/deep-swe}
cd "$RC_CODE"
O=$REPOCUE_DATA/out; R=$REPOCUE_HOME/runs/reb_pilot
A=$1; T=$2
case "$A" in
  none)   MODE=pass;   ARM=none; TAG=pn_;  PG=$O/reb_pages_v4;;
  v4)     MODE=pass;   ARM=reb;  TAG=pv_;  PG=$O/reb_pages_v4;;
  v4d)    MODE=pass;   ARM=reb;  TAG=pvd_; PG=$O/reb_pages_v4_decision;;
  after)  MODE=after;  ARM=reb;  TAG=pad_; PG=$O/reb_pages_v4_decision;;
  before) MODE=before; ARM=reb;  TAG=pbd_; PG=$O/reb_pages_v4_decision;;
  *) echo "none|v4|v4d|after|before TASKS.json"; exit 2;;
esac
L=$R/newset_${A}_$(basename $T .json).log
for S in 1 2; do
  for pass in 1 2; do
    echo "=== newset $A seed $S pass $pass tasks $(basename $T) start $(date -u +%T)" >> $L
    env PLUGIN_MODE=$MODE PILOT_N=${PILOT_N:-2} PILOT_TAG=$TAG PILOT_TASKS=$T PILOT_PAGES_DIR=$PG PILOT_MODEL=openai/gpt-5.6-terra \
      PILOT_EXTRA_PKGS='["mcp","litellm==1.83.8","openai==2.24.0"]' bash reb_obtain/run_plugin_deepswe.sh $ARM $S >> $L 2>&1
  done
done
echo "=== newset $A $(basename $T) all done $(date -u +%T)" >> $L
