#!/bin/bash
# author v4 pages (content-grep selection + four class questions) for the 30 matrix tasks with terra; waits for
# the new tasks' families/run cards (MATRIX_READY) so the Pro bundles exist, then raises V4_READY.
# Locations: override with environment variables (reb_obtain/rc_paths.py and README.md describe them).
RC_CODE=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
export REPOCUE_HOME=${REPOCUE_HOME:-$RC_CODE}
export REPOCUE_DATA=${REPOCUE_DATA:-$REPOCUE_HOME/data}
export DEEPSWE_HOME=${DEEPSWE_HOME:-$HOME/baselines/deep-swe}
cd "$RC_CODE"/reb_obtain; O=$REPOCUE_DATA/out; R=$REPOCUE_HOME/runs/reb_pilot; L=$R/v4_pages.log
export REB_AUTHOR_MODEL=gpt-5.6-terra
DS=$(python3 -c "import json;print(' '.join(json.load(open('$O/ds15_tasks.json'))))"); PRO=$(python3 -c "import json;print(' '.join(json.load(open('$O/pro15_instances.json'))))")
echo "=== v4 pages start $(date -u +%T)" >> $L
/usr/bin/python3 reb_author_v4.py deepswe $DS >> $L 2>&1
REB_PRO_IDS=$O/pro15_instances.json /usr/bin/python3 reb_author_v4.py pro $PRO >> $L 2>&1
n=$(for t in $DS $PRO; do [ -s $O/reb_pages_v4/$t.md ] && echo x; done | wc -l); echo "=== v4 pages present: $n/30 $(date -u +%T)" >> $L
[ "$n" -ge 30 ] && touch $R/V4_READY && echo V4_READY >> $L
