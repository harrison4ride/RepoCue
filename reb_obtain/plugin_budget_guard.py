#!/usr/bin/env python3
"""plugin_budget_guard.py -- daily spending limit of the plug-in line (2026-11-21).

Every model call of this line goes through tools/reb_plugin_gateway.py, whose log has the token usage of each call as it
happens. Today's spend = sum over today's log rows of the terra price (uncached input $2.00, cached input $0.20, output
$12.00 per million tokens; fitted exactly on 149 logged responses) plus the fast-model calls ($0.10 per million input).
At LIMIT the guard touches runs/reb_pilot/PAUSE.plugin (run_plugin_deepswe.sh starts no new trial; trials in flight
finish) and removes it when today's spend is below LIMIT again (next UTC day). It never touches runs/reb_pilot/PAUSE.
One-day exceptions: the file
runs/reb_pilot/plugin_gateway/limit_override.json {"YYYY-MM-DD": limit} replaces LIMIT on the UTC days it names, and only on those.
Usage: python3 reb_obtain/plugin_budget_guard.py [LIMIT=190]     Log: runs/reb_pilot/plugin_gateway/budget.log
"""
import json, os, sys, time, datetime
import rc_paths
R = rc_paths.RUNS
BASE_LIMIT = float(sys.argv[1]) if len(sys.argv) > 1 else 190.0
PAUSE = R + '/PAUSE.plugin'
while True:
    day0 = datetime.datetime.now(datetime.timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
    model = fast = 0.0; n = 0
    LIMIT = BASE_LIMIT
    try:
        LIMIT = float(json.load(open(R + '/plugin_gateway/limit_override.json')).get(time.strftime('%F', time.gmtime()), BASE_LIMIT))
    except Exception:
        pass
    try:
        for l in open(R + '/plugin_gateway/gateway.jsonl'):
            d = json.loads(l)
            if d.get('ts', 0) < day0:
                continue
            u = d.get('usage') or {}
            c = u.get('cached')
            if c is None:     # the DeepSeek deployment often omits the cached count; its measured share in earlier runs was 0.84, 0.7 is used here
                c = int(0.7 * (u.get('input') or 0)) if 'deepseek' in str(d.get('model') or '').lower() else 0
            # terra: fitted exactly; DeepSeek on Azure: estimate (input $0.30, cached $0.006, output $1.20 per million)
            pin, pc, pout = (0.30, 0.006, 1.20) if 'deepseek' in str(d.get('model') or '').lower() else (2.0, 0.2, 12.0)
            model += ((max((u.get('input') or 0) - c, 0)) * pin + c * pc + (u.get('output') or 0) * pout) / 1e6
            fast += (d.get('judge_tokens') or 0) * 0.10 / 1e6
            n += 1
    except FileNotFoundError:
        pass
    tot = model + fast
    state = 'PAUSED' if os.path.exists(PAUSE) else 'open'
    if tot >= LIMIT and not os.path.exists(PAUSE):
        open(PAUSE, 'w').close(); state = 'PAUSE set'
    elif tot < LIMIT and os.path.exists(PAUSE):
        os.remove(PAUSE); state = 'PAUSE lifted'
    with open(R + '/plugin_gateway/budget.log', 'a') as f:
        f.write(f'{time.strftime("%F %T", time.gmtime())} today: model ${model:.2f} + fast model ${fast:.2f} = ${tot:.2f} of ${LIMIT:.0f} ({n} calls) {state}\n')
    time.sleep(300)
