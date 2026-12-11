"""locality.py -- change locality in the real commit stream of a repository (no model).
Rule, fixed before counting: take the non-merge commits that precede the latest task base commit of the repository and that
modify at least one existing source file (pins.SRC_EXT, kb3_lib.wanted; added files do not count), newest 2000 at most.
For commit i, F_i = the source files it modifies. locality@N = the share of F_i that at least one of the previous N such
commits also modified, averaged over commits (commits with more than 30 source files are skipped as bulk changes).
Usage: python3 analysis/report/locality.py deepswe|pro
"""
import sys, os, collections, statistics as st
BENCH=sys.argv[1]; sys.argv=['x','report',BENCH]
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), 'reb_obtain'))
import reuse_potential as rp
from common import git
import pins, kb3_lib as kl
G=rp.groups()
tot=collections.defaultdict(list)
for repo,ts in sorted(G.items(), key=lambda kv:-len(kv[1])):
    last=max(ts,key=lambda t:rp.ctime(t))
    t=rp._ALL[last]
    rc,out=git(t['repo'],'log','--no-merges','--diff-filter=M','--name-only','--format=@@%H','-n','6000',t['base'])
    commits=[]; cur=None
    for l in out.splitlines():
        if l.startswith('@@'):
            cur=[]; commits.append(cur)
        elif l.strip() and cur is not None and l.endswith(pins.SRC_EXT) and kl.wanted(l):
            cur.append(l)
    commits=[set(c) for c in commits if c and len(c)<=30][:2000]
    commits.reverse()                       # oldest first
    res={}
    for N in (1,10,50,200):
        xs=[]
        for i in range(max(N,200),len(commits)):
            prev=set().union(*commits[i-N:i])
            xs.append(len(commits[i]&prev)/len(commits[i]))
        res[N]=st.mean(xs) if xs else None
        if xs: tot[N].append(res[N])
    print(f'{BENCH:8s} {repo:34s} commits used {len(commits):5d}  files per commit median {st.median(len(c) for c in commits) if commits else 0}  '
          + '  '.join(f'@{N} {res[N]:.2f}' if res[N] is not None else f'@{N} -' for N in res))
print(BENCH,'mean over repositories: '+'  '.join(f'@{N} {st.mean(v):.2f} (n={len(v)})' for N,v in tot.items()))
