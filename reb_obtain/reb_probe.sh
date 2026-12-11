#!/bin/bash
# Runs inside the task image at the base commit, network off. Records the environment facts the run card
# needs and executes the candidate test commands from /reb_card.json. Output: /reb_out/<files>.
OUT=/reb_out; mkdir -p "$OUT"; cd /app 2>/dev/null || cd /testbed || exit 9   # SWE-bench Pro V2: a few images keep the repo at /testbed
M="$OUT/meta.txt"; : > "$M"
log() { echo "$*" >> "$M"; }
log "pwd=$(pwd)"; log "sh=$(ls -l /bin/sh 2>/dev/null | awk '{print $NF}')"; log "bash=$(bash --version 2>/dev/null | head -1)"
log "git_user=$(git config user.name 2>/dev/null || echo '<unset>')"; log "default_branch=$(git rev-parse --abbrev-ref HEAD 2>/dev/null)"
log "python=$(python --version 2>&1) python3=$(python3 --version 2>&1)"; log "node=$(node -v 2>&1) npm=$(npm -v 2>&1) pnpm=$(pnpm -v 2>&1 | tail -1) yarn=$(yarn -v 2>&1 | tail -1) bun=$(bun -v 2>&1 | tail -1)"
log "go=$(go version 2>&1) GOPATH=$(go env GOPATH 2>/dev/null) GOFLAGS=$(go env GOFLAGS 2>/dev/null) GOWORK=$(go env GOWORK 2>/dev/null)"; log "rust=$(rustc --version 2>&1) cargo=$(cargo --version 2>&1)"
log "network=$(timeout 5 curl -sI https://pypi.org 2>&1 | head -1 || echo none)"
TOOLS="ruff mypy black flake8 isort pre-commit pylint pytest tox nox coverage eslint prettier tsc tsx ts-node jest vitest mocha ava deno bun golangci-lint goimports gofmt staticcheck goyacc mockgen controller-gen cargo rustfmt cargo-clippy cargo-nextest cog cogapp make cmake just task mongod redis-server psql docker jq yq rg"
for t in $TOOLS; do if command -v "$t" >/dev/null 2>&1; then log "tool_present=$t"; else log "tool_missing=$t"; fi; done
python3 - <<'PY' >> "$M" 2>/dev/null
import json
try:
    card=json.load(open('/reb_card.json')); print("ecosystems="+",".join(card.get("ecosystems",[])))
except Exception as e: print("card_error="+str(e))
PY
# Candidate commands: by ecosystem, cheap collection/build probes first, then the suite. Each capped.
i=0
runcmd() {  # runcmd TIMEOUT NAME CMD...
  local to="$1" name="$2"; shift 2; i=$((i+1)); local f="$OUT/cmd-$(printf %02d $i)-$name.log"
  echo "+ $*" > "$f"; local t0=$(date +%s)
  timeout -k 20 "$to" bash -lc "$*" >> "$f" 2>&1; local rc=$?; local dt=$(( $(date +%s) - t0 ))
  echo "" >> "$f"; echo "[reb] rc=$rc seconds=$dt timeout=$to $( [ $rc -eq 124 ] && echo TIMED_OUT )" >> "$f"
  log "cmd$i name=$name rc=$rc seconds=$dt timed_out=$( [ $rc -eq 124 ] && echo 1 || echo 0 ) cmd=$*"
  # keep head and tail of big logs
  if [ "$(wc -c < "$f")" -gt 400000 ]; then { head -c 100000 "$f"; echo; echo "[reb] ... truncated ..."; tail -c 300000 "$f"; } > "$f.tmp" && mv "$f.tmp" "$f"; fi
}
ECO=$(grep '^ecosystems=' "$M" | cut -d= -f2)
case ",$ECO," in
  *,python,*)
    runcmd 600 pytest-collect "python -m pytest --collect-only -q -p no:cacheprovider 2>&1 | tail -n 60"
    runcmd 1500 pytest "python -m pytest -q -p no:cacheprovider --maxfail=500 -rfE"
    ;;
esac
case ",$ECO," in
  *,go,*)
    runcmd 1200 go-build "go build ./... "
    runcmd 1500 go-test "go test ./... -count=1 > /tmp/reb_gotest.log 2>&1; rc=\$?; grep -E '^(ok|FAIL|---|panic|\\?)' /tmp/reb_gotest.log | tail -n 300; echo '[reb] --- non-summary lines (first 150) ---'; grep -vE '^(ok|\\?|FAIL|---|=== RUN|=== PAUSE|=== CONT|PASS)' /tmp/reb_gotest.log | head -n 150; exit \$rc"
    ;;
esac
case ",$ECO," in
  *,rust,*)
    runcmd 1500 cargo-build-tests "cargo test --no-run 2>&1 | tail -n 80"
    runcmd 1500 cargo-test "cargo test 2>&1 | grep -E 'test result|FAILED|failures:|error(\[|:)|panicked|warning: unused' | tail -n 200"
    ;;
esac
case ",$ECO," in
  *,node,*)
    T=$(python3 -c "import json;s=json.load(open('/reb_card.json')).get('package_json',{}).get('scripts',{});print(s.get('test',''))" 2>/dev/null)
    PM=$(grep -o 'package manager: [a-z]*' /reb_card.json | head -1 | awk '{print $3}'); [ -z "$PM" ] && PM=npm
    if [ -n "$T" ]; then runcmd 1500 node-test "$PM run test 2>&1 | tail -n 400"; else log "node_test_script=none"; fi
    for s in lint typecheck "type-check" check; do
      if python3 -c "import json,sys;s=json.load(open('/reb_card.json')).get('package_json',{}).get('scripts',{});sys.exit(0 if '$s' in s else 1)" 2>/dev/null; then runcmd 600 "node-$s" "$PM run $s 2>&1 | tail -n 120"; fi
    done
    ;;
esac
log "done=$(date -u +%FT%TZ)"
