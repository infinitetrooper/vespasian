"""The replay counter (engine/tools/steps5.js) counts with the worker's own counter (engine/src/stepcount.js)."""
from __future__ import annotations

import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_replay_counter_is_the_workers_counter():
    code = ("const s=require('./engine/tools/steps5');const sc=require('./engine/src/stepcount');"
            "const c=s.installCounters();const {Battle}=require('pokemon-showdown/dist/sim/battle');"
            "const {Game}=require('./engine/src/game');const {TeamSource}=require('./engine/src/teams');"
            "const src=new TeamSource({seed:5});const b0=sc.snapshot();const c0={...c};"
            "const g=new Game({gameId:'m',seed:5,teams:{p1:src.next(),p2:src.next()}});"
            "Battle.fromJSON(g.battle.toJSON());"
            "const a=sc.since(b0);const d=s.countsBetween(c0,{...c});"
            "process.stdout.write(JSON.stringify({a,d}));")
    r = subprocess.run(["node", "-e", code], cwd=ROOT, capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stderr
    import json
    x = json.loads(r.stdout)
    assert x["a"]["steps"] == x["d"]["steps"]
    assert x["a"]["copies"] == x["d"]["copies"] == 3
    assert x["a"]["constructed"] == x["d"]["constructed"] == 2
