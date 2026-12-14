"""Phase 0, investigation 0.8 (throwaway): print the attacks where a candidate's prediction misses.

usage: python tools/phase0/inv08_show.py <results.jsonl> [sim|calc|both] [limit]
"""
import json
import sys

path = sys.argv[1]
which = sys.argv[2] if len(sys.argv) > 2 else 'both'
limit = int(sys.argv[3]) if len(sys.argv) > 3 else 100
n = 0
for line in open(path):
    r = json.loads(line)
    miss = [k for k in ('sim', 'calc') if not r[k]['match']]
    if which != 'both':
        miss = [k for k in miss if k == which]
    if not miss:
        continue
    n += 1
    if n > limit:
        continue
    c = r['ctx']
    print(f"#{n} g{r['game']} t{r['turn']} {r['att']}->{r['tgt']} {r['move']} (action {r['actionMove']}{' ' + r['moveFrom'] if r['moveFrom'] else ''}) hit {r['hit']} crit {r['crit']} actual {r['actual']} hpBefore {r['hpBefore']}/{r['maxhp']}  MISS: {miss}")
    for k in ('sim', 'calc'):
        v = r[k]['values']
        print(f"   {k:4} {v[:4]}..{v[-2:]} raw {r[k]['raw'][:2]}..{r[k]['raw'][-1:]} other-crit {r[k]['other'][:2]}..{r[k]['other'][-1:]} err {r[k].get('error')}")
    for side in ('att', 'tgt'):
        p = c[side]
        print(f"   {side} {p['species']} [{p['ability']}] @{p['item']} {p['types']} {({k: v for k, v in p['boosts'].items() if v})} {p['status']} {p['volatiles']}")
    print(f"   field w={c['weather']} t={c['terrain']} pw={c['pseudo']} sides={c['sideConds']}")
    print(f"   live {[(x['type'], x['category'], 'spread' if x['spreadHit'] else '', x['typeMod'], x['crit'], x['result']) for x in r['live']]}")
    if '-v' in sys.argv:
        for l in r.get('actionLines', [])[:30]:
            print('      ' + l)
print(f'{n} attacks with a miss ({which})')
