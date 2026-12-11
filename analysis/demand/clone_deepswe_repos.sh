#!/bin/bash
# Full clones of the DeepSWE task repositories (one per repository_url; base commits are checked with git show later).
set -u
# Locations: override with environment variables (reb_obtain/rc_paths.py and README.md describe them).
RC_CODE=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
export REPOCUE_HOME=${REPOCUE_HOME:-$RC_CODE}
export REPOCUE_DATA=${REPOCUE_DATA:-$REPOCUE_HOME/data}
export DEEPSWE_HOME=${DEEPSWE_HOME:-$HOME/baselines/deep-swe}
R=$REPOCUE_DATA/repos/deepswe
mkdir -p $R
grep -h '^repository_url' $DEEPSWE_HOME/tasks/*/task.toml | cut -d'"' -f2 | sort -u | while read url; do
  name=$(echo "$url" | sed -E 's#https://github.com/##; s#/#__#g; s#\.git$##')
  if [ -d "$R/$name/.git" ]; then echo "exists $name"; continue; fi
  echo "cloning $url -> $name"
  git clone -q "$url" "$R/$name" 2>&1 | tail -1 && echo "done $name" || echo "FAILED $name"
done
echo CLONES_DONE
