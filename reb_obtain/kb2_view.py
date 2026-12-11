#!/usr/bin/env python3
"""kb2_view.py -- the two read-only views the on-demand reader may call (kb2_ondemand.py, docs 8.38).
  src TASK PATH [A-B]          a repository file at the task's base commit, with line numbers (at most 120 lines per call)
  grep TASK REGEX [PATH ...]   git grep at the base commit (at most 40 lines)
Output passes traj_dump.clean. Nothing else is reachable through this script."""
import os, re, sys
A = sys.argv[1:]; sys.argv = [sys.argv[0]]
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pins
import traj_dump as td


def main():
    if len(A) < 3 or A[0] not in ('src', 'grep') or A[1] not in pins._tasks():
        print('usage: kb2_view.py src TASK PATH [A-B] | grep TASK REGEX [PATH ...]'); return
    t = A[1]
    if A[0] == 'src':
        ls = pins._show(t, A[2]).split('\n')
        if ls == ['']:
            print('no such file at the base commit'); return
        m = re.match(r'^(\d+)-(\d+)$', A[3]) if len(A) > 3 else None
        lo, hi = (int(m.group(1)), int(m.group(2))) if m else (1, 120)
        hi = min(hi, lo + 119, len(ls))
        print(td.clean('\n'.join(f'{i:5d}  {l[:240]}' for i, l in enumerate(ls[lo - 1:hi], lo))))
        print(f'({len(ls)} lines in the file; shown {lo}-{hi})')
    else:
        try:
            rows = pins._grep(t, A[2], A[3:] or ['.'])
        except Exception as e:
            print('grep failed:', type(e).__name__); return
        print(td.clean('\n'.join(f'{p}:{n}: {x[:220]}' for p, n, x in rows[:40])))
        print(f'{len(rows)} lines match' + (' (first 40 shown)' if len(rows) > 40 else ''))


if __name__ == '__main__':
    main()
