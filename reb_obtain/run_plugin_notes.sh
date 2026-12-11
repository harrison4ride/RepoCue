#!/bin/bash
# Whole-repository notes, delivered per step by the fast model (2026-11-23; docs 8.27).
# terra + mini-swe-agent 2.4.2 through tools/reb_plugin_gateway.py. The start page is the v4 page, unchanged, in both arms.
#   note    mode note: at every step the fast model judges the notes of the files the command names
#           (store out/reb_file_notes, rules in reb_obtain/file_notes.py)            jobs runs/reb_pilot/pq_deepswe_reb_seed{1,2}
#   v4ctl   mode pass: nothing is added; same day, same route, same machine load     jobs runs/reb_pilot/pw_deepswe_reb_seed{1,2}
# One arm and one seed per invocation, two passes (the second re-runs trials that errored). Honours runs/reb_pilot/PAUSE.plugin.
# Usage: PILOT_N=k bash reb_obtain/run_plugin_notes.sh note|v4ctl SEED TASKS.json
# Locations: override with environment variables (reb_obtain/rc_paths.py and README.md describe them).
RC_CODE=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
export REPOCUE_HOME=${REPOCUE_HOME:-$RC_CODE}
export REPOCUE_DATA=${REPOCUE_DATA:-$REPOCUE_HOME/data}
export DEEPSWE_HOME=${DEEPSWE_HOME:-$HOME/baselines/deep-swe}
cd "$RC_CODE"
O=$REPOCUE_DATA/out; R=$REPOCUE_HOME/runs/reb_pilot
A=$1; S=$2; T=$3
case "$A" in
  note)   MODE=note;  TAG=pq_;;
  v4ctl)  MODE=pass;  TAG=pw_;;
  nread)  MODE=nread; TAG=pr_;;   # read variant (file_notes.py): the judge fires when the agent opens a file it will change; jobs pr_deepswe_reb_seed{1,2}
  v4ctl2) MODE=pass;  TAG=px_;;   # control run alongside nread; jobs px_deepswe_reb_seed{1,2}
  nhold)  MODE=nhold; TAG=ph_;;   # notes at the first edit, held back once (hold_notes.py, docs 8.30); jobs ph_deepswe_reb_seed{1,2}
  nholdsmoke) MODE=nhold; TAG=phs_;;   # smoke of nhold; jobs phs_deepswe_reb_seed*
  nhold2) MODE=nhold2; TAG=pj_;;  # corrected rules (hold_notes2.py), Opus 5.5 decides (opus_judge.py), docs 8.34; jobs pj_deepswe_reb_seed{1,2}
  nhold2smoke) MODE=nhold2; TAG=pjs_;;   # smoke of nhold2; jobs pjs_deepswe_reb_seed*
  nhold3) MODE=nhold3; TAG=pk_;;  # notes written at the decision point by three terra writers, Opus 5.5 chooses (kb2_ondemand2.py, docs 8.42); jobs pk_deepswe_reb_seed{1,2}
  nhold3smoke) MODE=nhold3; TAG=pks_;;   # smoke of nhold3; jobs pks_deepswe_reb_seed*
  nhold3h) MODE=nhold3h; TAG=pl_;;  # nhold3 with the hold only: notes at the first change to a source file, nothing appended later (docs 8.45); jobs pl_deepswe_reb_seed{1,2}
  nhold3hsmoke) MODE=nhold3h; TAG=pls_;;   # smoke of nhold3h; jobs pls_deepswe_reb_seed*
  oracle) MODE=nholdo; TAG=po_;;  # ceiling run: every known fact at the first change to a source file (oracle_notes.py, docs 8.60); jobs po_deepswe_reb_seed{1,2}
  oraclesmoke) MODE=nholdo; TAG=pos_;;   # smoke of nholdo; jobs pos_deepswe_reb_seed*
  v4ctl3) MODE=pass;  TAG=pc_;;   # v4 page, nothing delivered, same gateway: the control of 12-02 for the dev 13 tasks (docs 8.48); jobs pc_deepswe_reb_seed{1,2,3}
  *) echo "note|v4ctl|nread|v4ctl2|nhold|nholdsmoke|nhold2|nhold2smoke|nhold3|nhold3smoke|nhold3h|nhold3hsmoke|oracle|oraclesmoke|v4ctl3 SEED TASKS.json"; exit 2;;
esac
L=$R/notes_${A}_seed${S}_$(basename $T .json).log
for pass in 1 2; do
  echo "=== notes $A seed $S pass $pass tasks $(basename $T) start $(date -u +%T)" >> $L
  env PLUGIN_MODE=$MODE PILOT_N=${PILOT_N:-2} PILOT_TAG=$TAG PILOT_TASKS=$T PILOT_PAGES_DIR=$O/reb_pages_v4 PILOT_MODEL=openai/gpt-5.6-terra \
    PILOT_EXTRA_PKGS='["mcp","litellm==1.83.8","openai==2.24.0"]' bash reb_obtain/run_plugin_deepswe.sh reb $S >> $L 2>&1
done
echo "=== notes $A seed $S $(basename $T) all done $(date -u +%T)" >> $L
