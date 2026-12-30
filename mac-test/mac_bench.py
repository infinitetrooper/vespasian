"""How many training games a day can this Mac give a 5M-parameter V3? One command, about an hour, with no training running.

    cd ~/Developer/vespasian && .venv/bin/python /path/to/mac_bench.py [--out result.json] [--smoke] [--only a,b]

It reads the repo and changes nothing in it. It downloads nothing, writes only to a temporary folder that is gone at the end,
and refuses to start while anything of this project trains here. The Showdown bot may stay on.

What runs (each arm in a process of its own; rates leave out the warm-up):
  prepare     plays about 8,192 real V2 decisions, and keeps the inputs of 300 calculator calls
  v2          today's model and learner step (512 rows, fp32), at the start and the end: how much does the hour itself change?
  screen      today's model and a GPU-friendly 5M model ("lean", below), at larger steps and half precision, 80 s each
  plain       a bare 5M transformer: the most this GPU gives a model of this size
  calc        the damage calculator alone on 1, 2 and 4 processes, and 4 on the slow cores: what a decision's facts cost here
  share       the best of the settings above, V2's own model included, learning AND choosing moves in turn, in the proportion of real training
  share+N     the same beside 1, 2 or 4 busy calculator processes; share+slow4: 4 of them on the slow cores
  long        the best of those again for 15 minutes: the reading rests on its last third
"lean" reads the same inputs as V2's model and gives the same outputs, at the same 4x224 trunk, but every shape is fixed, the
lookups are merged and nothing is packed. It is a speed probe, not a proposal for V3's exact layout: nobody has trained it.
"""
from __future__ import annotations

import argparse, json, os, pickle, shutil, signal, subprocess, sys, tempfile, time
from pathlib import Path

PLAYED, TRAINED = 18.9, 13.75       # decisions per game: played (measured 30 Dec) and learned from with half the games against past
#                                     versions (V2's 16.5 at one game in five, times 0.75 / 0.9)
TARGET_DAYS = {100e6: 21, 300e6: 28}
SIM_US_CLOUD = 600.0                # design budget of V3's game side per decision, in cloud-core microseconds
CALC_US_CLOUD = 1080.0              # today's calculator per decision on that cloud core (4,200 real calls): the yardstick for this Mac
DRIFT, LOSS = 0.08, 0.10            # rules fixed before any run: the last v2 arm may be 8% faster than the first; games may cost the GPU 10%
INFER_ROWS = 2048
PREVIEWS = 0.11                     # share of decisions that are team previews: they cost the calculator about four times a turn
SCREEN = [("v2", 1024, False), ("v2", 1024, True), ("lean", 1024, False), ("lean", 1024, True), ("lean", 2048, True)]
SECONDS = {"v2": 270, "screen": 80, "plain": 100, "calc": 50, "share": 240, "beside": 200, "long": 900, "warm": 0.25}
SMOKE = {"v2": 6, "screen": 6, "plain": 5, "calc": 4, "share": 8, "beside": 6, "long": 10, "warm": 0.25}


# ------------------------------------------------------------------------------------------------ the reading (pure arithmetic)
def shared_rate(train_per_s, infer_per_s):
    """Decisions learned from per second when one GPU also makes the moves of the games they come from."""
    return 1.0 / (1.0 / train_per_s + PLAYED / TRAINED / infer_per_s)


def games_per_day(trained_per_s, cores=None, us_per_decision=None):
    """What the GPU can learn from, or what `cores` can play at us_per_decision, whichever is less."""
    g = trained_per_s / TRAINED
    if cores is not None:
        g = min(g, cores * 1e6 / us_per_decision / PLAYED)
    return 86400 * g


def played(x):
    """What a share arm's busy processes would play as V3's game side: their measured calculator rate, scaled to its budget."""
    return CALC_US_CLOUD / SIM_US_CLOUD * x["calc_per_s"]


def day(x):
    """Games a day of a share arm, at the speed of its last third (this Mac slows as it warms)."""
    return 86400 * min(x["late"] / TRAINED, played(x) / PLAYED)


def verdict(res):
    """The rules, fixed before the run -> list of lines."""
    out, a, b = [], res["v2"], res.get("v2 again")
    if b:
        d = b["train"] / a["train"] - 1
        out.append(f"{'UNCLEAR: ' if d > DRIFT else ''}V2's step ran {d:+.1%} at the end against the start "
                   f"(slower is a warm Mac, which the long run includes; over {DRIFT:.0%} faster means something disturbed the start)")
    calc = res.get("calc", {})
    if "1" not in calc:
        return out + ["no reading: the calculator was not timed here"]
    r = calc["1"] / CALC_US_CLOUD
    us = SIM_US_CLOUD * r
    base = res["share"]["late"]
    out.append(f"V3's game side would cost about {us:.0f} us a decision on this Mac's fast cores (cloud 600, times {r:.2f})")
    rows = {n: x for n, x in res.items() if n.startswith("share+")}
    for name, x in rows.items():
        out.append(f"{name}: GPU learns {x['late']:.0f}/s ({x['late'] / base - 1:+.0%}), games side could play {played(x):.0f}/s"
                   f" -> {day(x) / 1e6:.1f}M games a day")
    if rows:
        name = next((n for n in rows if n.endswith("long")), None) or max(rows, key=lambda n: day(rows[n]))
        x = rows[name]
        for games, days in TARGET_DAYS.items():
            need = games / day(x)
            out.append(f"{games / 1e6:.0f}M games: {need:.0f} days with {name} ({'inside' if need <= days else 'NOT inside'} {days})")
        short = rows.get(name.removesuffix(" long"), x)            # (as long as the arm it is compared with: heat is not blamed on the games)
        how = "at the same time" if short["late"] >= (1 - LOSS) * base else "in turns (playing beside learning costs the GPU too much)"
        out.append(f"play and learn {how}")
    return out


# ------------------------------------------------------------------------------------------------ the models
def lean_model(width=224, layers=4, hidden=320, emb=80):
    """A 5M model for the same batches as V2's, made for a GPU: fixed shapes, one lookup per tensor, no packing."""
    import torch
    from torch import nn
    import torch.nn.functional as F
    from vespasian.model5 import net

    sizes = {t: [net._vocab_size(t, f["name"]) for f in sorted((f for f in net._schema()["fields"] if f["tensor"] == t),
             key=lambda f: f["column"])] for t in ("mon_cat", "move_cat", "field_cat", "hist_mon_cat", "sopt_cat", "fact_cat")}

    class Cols(nn.Module):
        """Every column of a tensor through one table (each column has rows of its own) -> its columns side by side."""

        def __init__(self, t, dim):
            super().__init__()
            off = [0]
            for s in sizes[t][:-1]:
                off.append(off[-1] + s)
            self.register_buffer("off", torch.tensor(off))
            self.emb, self.out = nn.Embedding(sum(sizes[t]), dim), dim * len(off)
            nn.init.normal_(self.emb.weight, std=0.05)

        def forward(self, c):
            return self.emb(c + self.off).flatten(-2)

    class Head(nn.Module):
        """Scores the slot options, pairs them in one 26x26 table, and the preview's lead and back picks."""

        def __init__(self):
            super().__init__()
            self.cols = Cols("sopt_cat", 16)
            self.own = nn.Linear(self.cols.out + 1, hidden)
            self.who, self.pos = nn.Linear(width, 3 * hidden), nn.Linear(width, hidden)      # (once per Pokémon, then looked up)
            self.l2 = nn.Linear(hidden, 17)
            self.pre = nn.Linear(width, 2 + 32)
            self.register_buffer("three", torch.arange(3))

        def forward(self, tok, ctx, cat, num, joint, pre, preview, mask, own):
            B, _, S, _ = cat.shape
            t = self.who(tok[:, :12]).reshape(B, 36, -1)
            at = torch.stack([cat[..., 1], cat[..., 4], cat[..., 6]], -1).flatten(1)          # actor, target, who comes in; 0 = none
            use = (torch.where(at > 0, (at - 1) * 3 + self.three.repeat(2 * S), 36)).unsqueeze(-1).expand(-1, -1, t.shape[-1])
            t = torch.cat([t, t.new_zeros(B, 1, t.shape[-1])], 1).gather(1, use).reshape(B, 2, S, 3, -1).sum(3)
            x = self.own(torch.cat([self.cols(cat), num], -1)) + t + self.pos(ctx)[:, None, None]
            o = self.l2(F.gelu(x)).float()
            s, u = o[..., 0], o[..., 1:]
            pair = s[:, 0, :, None] + s[:, 1, None, :] + torch.bmm(u[:, 0], u[:, 1].transpose(1, 2)) / 16
            turn = pair.flatten(1).gather(1, joint[..., 0] * S + joint[..., 1])
            p = self.pre(tok[:, own]).float()
            lead = p[..., 0:1] + p[..., 0:1].transpose(1, 2) + torch.bmm(p[..., 2:18], p[..., 18:].transpose(1, 2)) / 16
            i = (pre - 1).clamp(min=0) % 6                         # (the opponent's Pokémon are tokens 7 to 12)
            back = p[..., 1]
            first = lead.flatten(1).gather(1, i[..., 0] * 6 + i[..., 1]) + back.gather(1, i[..., 2]) + back.gather(1, i[..., 3])
            z = 30 * torch.tanh(torch.where(preview[:, None], first, turn) / 30)
            return z.masked_fill(~mask, float("-inf"))

    class Lean(nn.Module):
        def __init__(self):
            super().__init__()
            self.mon, self.hist, self.move = Cols("mon_cat", emb), Cols("hist_mon_cat", 16), Cols("move_cat", emb)
            self.field, self.fact = Cols("field_cat", 16), Cols("fact_cat", 12)
            self.move1, self.move2 = nn.Linear(self.move.out + 28, 128), nn.Linear(128, 256)
            self.mon1 = nn.Linear(self.mon.out + self.hist.out + 58 + 8 + 256, width)
            self.field1 = nn.Linear(self.field.out + 31 + 16 + 2 * 4 * 5 + 2, width)
            self.fact1, self.fact2 = nn.Linear(self.fact.out + 22, 64), nn.Linear(64, width)
            self.kind = nn.Parameter(torch.zeros(20, width))
            self.blocks = nn.ModuleList(net.Block(width, width // 32) for _ in range(layers))
            self.norm = nn.LayerNorm(width)
            self.ctx, self.value = nn.Linear(4 * width, width), nn.Sequential(nn.Linear(width, width), nn.GELU(), nn.Linear(width, 1))
            self.policy, self.pred = Head(), Head()

        def forward(self, b, predict=True):
            B = b["mon_cat"].shape[0]
            mv = self.move2(F.gelu(self.move1(torch.cat([self.move(b["move_cat"]), b["move_num"]], -1))))
            mv = (mv * b["move_mask"][..., None]).sum(2)
            mon = self.mon1(torch.cat([self.mon(b["mon_cat"]), self.hist(b["hist_mon_cat"]), b["mon_num"], b["hist_mon_num"], mv], -1))
            fld = self.field1(torch.cat([self.field(b["field_cat"]), b["field_num"], b["hist_field_num"][:, None],
                                         b["hist_act_num"].reshape(B, 1, -1), b["hist_turn_num"].reshape(B, 1, -1)], -1))
            fc = b["fact_cat"]
            slot = torch.where((fc[..., 0] == 1) & (fc[..., 1] > 6), 6, (fc[..., 0] - 1).clamp(0, 5))
            f = F.gelu(self.fact1(torch.cat([self.fact(fc), b["fact_num"]], -1))) * b["fact_mask"][..., None]
            to = (slot[:, None] == torch.arange(7, device=slot.device)[None, :, None]).to(f.dtype)
            tok = torch.cat([mon, fld, self.fact2(torch.bmm(to, f) / 8)], 1) + self.kind
            for k in self.blocks:
                tok = k(tok)
            tok = self.norm(tok)
            ctx = self.ctx(torch.cat([tok[:, :6].mean(1), tok[:, 6:12].mean(1), tok[:, 12], tok[:, 13:].mean(1)], -1))
            v = torch.sigmoid(self.value(ctx).float()).squeeze(-1)
            pi = self.policy(tok, ctx, b["sopt_cat"], b["sopt_num"], b["joint"], b["preview_opt"], b["preview"], b["opt_mask"], slice(0, 6))
            pr = None
            if predict:
                pr = self.pred(tok, ctx, b["o_sopt_cat"], b["o_sopt_num"], b["o_joint"], b["o_preview_opt"], b["preview"],
                               b["o_opt_mask"], slice(6, 12))
            return net.NetOut5(pi, v, pr)

    return Lean()


def plain_model(width=320, layers=4):
    import torch
    from torch import nn
    from vespasian.model5 import net

    class Plain(nn.Module):
        def __init__(self):
            super().__init__()
            self.a, self.blocks = nn.Linear(256, width), nn.ModuleList(net.Block(width, 5) for _ in range(layers))
            self.z = nn.Linear(width, 128)

        def forward(self, x):
            x = self.a(x)
            for b in self.blocks:
                x = b(x)
            return self.z(x.mean(1)).float()

    return Plain()


# ------------------------------------------------------------------------------------------------ the jobs, a process each
def sync(dev):
    import torch
    if dev == "mps":
        torch.mps.synchronize()


def heat():
    from vespasian import envlog
    try:
        return envlog.THERMAL_NAMES.get(envlog.thermal_state_raw(), "unknown")
    except Exception:                                           # (off macOS there is none)
        return "unknown"


def timed(step, seconds, dev, warm):
    """step() -> rows done. Rows per second after the warm-up share of the time, and in its last third."""
    began, marks, rows = time.perf_counter(), [], 0
    while True:
        rows += step()
        sync(dev)
        t = time.perf_counter() - began
        marks.append((t, rows))
        if t >= seconds and len(marks) >= 4:
            break
    def rate(share):
        i = next((i for i, m in enumerate(marks[:-1]) if m[0] >= share * marks[-1][0]), len(marks) - 2)
        i = min(i, len(marks) - 2)
        return (marks[-1][1] - marks[i][1]) / (marks[-1][0] - marks[i][0])
    return {"rate": rate(warm), "late": rate(2 / 3), "heat": heat()}


def memory_gb(dev):
    import resource, torch
    if dev == "mps":
        return torch.mps.driver_allocated_memory() / 2 ** 30
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 2 ** 20


def v2_trainer(dev, size, half):
    """V2's own model and learner, with another step size or half precision."""
    from vespasian.selfplay import learner
    from vespasian.train import ppo, ppo5
    ppo5.FLAT_ADAM = True                                         # as V2's settings have it
    ppo.MINIBATCH = ppo5.MINIBATCH = size
    m = learner.make_model(0, 1, kind="full5", arch=None).to(dev)          # (the learner process moves it, the trainer does not)
    return ppo5.FastPPOTrainer(m, ppo.PPOConfig(lr=2.6e-5, entropy_coef=0.01, batch_size=8192, gae_lambda=0.95), device=dev, amp=half, seed=1)


class LeanLearner:
    """One pass of the same losses, clip and Adam as V2's learner, on fixed shapes."""

    def __init__(self, ro, dev, size, half, plain=False):
        import torch
        self.t, self.dev, self.size, self.half, self.plain, self.at = torch, dev, size, half, plain, 0
        torch.manual_seed(1)
        self.m = (plain_model() if plain else lean_model()).to(dev)
        self.params = list(self.m.parameters())
        self.opt = torch.optim.Adam(self.params, lr=2.6e-5, foreach=True)
        if plain:
            self.x = torch.randn(max(size, INFER_ROWS) * 2, 16, 256)
            return
        self.b = {k: v for k, v in ro.batch.items() if torch.is_tensor(v)}
        adv = (ro.advantages - ro.advantages.mean()) / (ro.advantages.std() + 1e-8)
        self.y = (ro.actions, ro.old_logp, adv, ro.returns, ro.opp_label)
        self.n = len(ro.actions)
        self.perm = torch.randperm(self.n)

    def rows(self, n):
        if self.at + n > self.n:
            self.at = 0
        i = self.perm[self.at:self.at + n]
        self.at += n
        return i, {k: v[i].to(self.dev) for k, v in self.b.items()}

    def cast(self):
        return self.t.autocast(self.dev, dtype=self.t.float16 if self.dev == "mps" else self.t.bfloat16, enabled=self.half)

    def learn(self):
        from vespasian.train import ppo5
        if self.plain:
            x = self.x[:self.size].to(self.dev)
            with self.cast():
                loss = self.m(x).pow(2).mean()
        else:
            i, b = self.rows(self.size)
            y = [v[i].to(self.dev) for v in self.y]
            with self.cast():
                out = self.m(b)
            loss = ppo5._lean_total(ppo5.lean_losses(out, *y), 0.01)
        self.opt.zero_grad(set_to_none=True)
        loss.backward()
        ppo5._clip_grad_norm(self.params, 0.5)
        self.opt.step()
        self.loss = loss.detach()
        return self.size

    def choose(self):
        """Moves for INFER_ROWS positions: the forward pass and the draw, read back."""
        with self.t.no_grad(), self.cast():
            if self.plain:
                self.m(self.x[:INFER_ROWS].to(self.dev)).argmax(-1).cpu()
            else:
                out = self.m(self.rows(min(INFER_ROWS, self.n))[1], predict=False)
                (self.t.multinomial(out.logits.float().softmax(-1), 1).cpu(), out.value.cpu())
        return min(INFER_ROWS, self.n) if not self.plain else INFER_ROWS


class V2Learner:
    """V2's own learner (updates of two passes, a row counted once per pass) and its move chooser on the same device."""

    def __init__(self, ro, dev, size, half):
        import torch
        self.t, self.ro, self.dev, self.half, self.n = torch, ro, dev, half, len(ro.actions)
        self.tr, self.loss = v2_trainer(dev, size, half), torch.zeros(())

    def learn(self):
        out = self.tr.update(self.ro)
        if out["skipped"]:
            raise RuntimeError("V2's learner skipped an update: a number was not finite")
        return out["passes"] * self.n

    def choose(self):
        """As selfplay/actor.py does it: the batch's inputs worked out on the processor, one copy, one read."""
        t, k = self.t, min(INFER_ROWS, self.n)
        from vespasian.model5 import inputs
        m = self.tr.model.eval()
        b = self.ro.batch.index(t.randperm(self.n)[:k])
        with t.no_grad(), t.autocast(self.dev, dtype=t.float16 if self.dev == "mps" else t.bfloat16, enabled=self.half):
            out = m(inputs.one_copy(inputs.make_inputs(b, self.dev), self.dev)[0], predict=False)
            (t.multinomial(out.logits.float().softmax(-1), 1).cpu(), out.value.cpu())
        m.train()
        return k


def rollout(job, limit=None):
    from vespasian.selfplay import learner
    pay, n = [], 0
    for p, k in pickle.loads(Path(job["pool"]).read_bytes()):     # (written by "prepare" minutes ago, in our own folder)
        pay.append(p)
        n += k
        if limit and n >= limit:
            break
    return learner.make_rollout5(pay)[0]


def job_gpu(job):
    import torch
    torch.set_num_threads(2)
    dev, size, half, S, W = job["dev"], job["size"], job["half"], job["seconds"], job["warm"]
    if job["model"] == "v2":
        L = V2Learner(rollout(job, 1024 if job["smoke"] else None), dev, size, half)
        t, f = timed(L.learn, S * 0.8, dev, W), timed(L.choose, S * 0.2, dev, W)
    else:
        L = LeanLearner(None if job["model"] == "plain" else rollout(job, 1024 if job["smoke"] else None), dev, size, half,
                        plain=job["model"] == "plain")
        t = timed(L.learn, S * 0.75, dev, W)
        if not torch.isfinite(L.loss):
            raise RuntimeError("the loss is not finite")
        f = timed(L.choose, S * 0.25, dev, W)
    out = {"train": t["rate"], "train_late": t["late"], "infer": f["rate"], "shared": shared_rate(t["rate"], f["rate"]),
           "heat": f["heat"], "gb": memory_gb(dev)}
    return out


def job_share(job):
    """Learning and choosing in turn, PLAYED moves chosen for every TRAINED learned from, with the calculators beside it."""
    import torch
    torch.set_num_threads(2)
    L = (V2Learner if job["model"] == "v2" else LeanLearner)(rollout(job, 1024 if job["smoke"] else None), job["dev"], job["size"], job["half"])
    owed = 0.0
    calcs = start_calcs(job, job["busy"], job["slow"]) if job["busy"] else []
    try:
        def step():
            nonlocal owed
            n = L.learn()
            owed += n * PLAYED / TRAINED
            while owed > 0:
                owed -= L.choose()
            return n
        t = timed(step, job["seconds"], job["dev"], job["warm"])
        for p in calcs:
            if p.poll() is not None:
                raise RuntimeError("a calculator process ended early")
    finally:
        done = stop_calcs(calcs)
    if not torch.isfinite(L.loss):
        raise RuntimeError("the loss is not finite")
    return {"trained": t["rate"], "late": t["late"], "heat": t["heat"], "gb": memory_gb(job["dev"]), "calc_per_s": sum(done)}


CALC_JS = r"""
const fs=require('fs'),[,,repo,file]=process.argv,B=require(repo+'/engine/src/calc/binding'),b=B.load({mode:'production'});
const L=fs.readFileSync(file,'utf8').trim().split('\n').map(JSON.parse),C=[];
for(const o of L){if(o.t==='facts')b.loadFactData(o.j,o.nm,o.of,Float64Array.from(o.wt));else if(o.t==='buckets')b.loadBuckets(o.j);
 else C.push([{ints:Int32Array.from(o.i),strings:o.s},{teamSize:o.ts,rows:o.r,remLens:o.l,remFlat:o.f},o.x]);}
for(const [p,o,x] of C)if(b.factsPacked(p,o).text.length!==x)throw new Error('the calculator answers differently here');
let n=0,t0=0,stop=false;const M=[],now=()=>Number(process.hrtime.bigint()-t0)/1e9;process.on('SIGTERM',()=>{stop=true});
const go=()=>{if(!t0)t0=process.hrtime.bigint();for(let k=0;k<20;k++){const c=C[n++%C.length];b.factsPacked(c[0],c[1]);}M.push([now(),n]);
 if(stop||process.ppid===1){const z=M[M.length-1],a=M.find(m=>m[0]>=z[0]*2/3&&m!==z)||[0,0];process.stdout.write(JSON.stringify({n:z[1]-a[1],s:z[0]-a[0]}));process.exit(0);}setImmediate(go);};go();
"""

# keeps the first calls of a real game worker: loaded into it by `node --require`
KEEP_JS = r"""
const fs=require('fs'),b=require(process.env.V3B_REPO+'/engine/src/calc/binding'),out=process.env.V3B_CALLS+'.'+process.pid;let np=0,nt=0;
const w=o=>fs.appendFileSync(out,JSON.stringify(o)+'\n'),load=b.load;
b.load=(...a)=>{const h=load(...a),lf=h.loadFactData,lb=h.loadBuckets,fp=h.factsPacked;
 h.loadFactData=(j,nm,of,wt)=>{w({t:'facts',j,nm:[...nm],of:[...of],wt:[...wt]});return lf(j,nm,of,wt)};
 h.loadBuckets=j=>{w({t:'buckets',j});return lb(j)};
 h.factsPacked=(p,o)=>{const r=fp.call(h,p,o);const pv=r.text.includes('"preview":true');if(pv?np++<60:nt++%4===0&&nt<2000)w({pv,i:[...p.ints],s:p.strings,ts:o.teamSize,r:o.rows,l:o.remLens,f:o.remFlat,x:r.text.length});return r};
 return h};
"""


def start_calcs(job, n, slow):
    js = Path(job["folder"]) / "calc.js"
    js.write_text(CALC_JS)
    front = ["taskpolicy", "-c", "background"] if slow and sys.platform == "darwin" else []
    return [subprocess.Popen([*front, "node", str(js), job["repo"], job["calls"]], stdout=subprocess.PIPE, text=True) for _ in range(n)]


def stop_calcs(ps):
    """-> calls per second of each, in the last third of its time"""
    for p in ps:
        p.send_signal(signal.SIGTERM)
    out = []
    for p in ps:
        try:
            text = p.communicate(timeout=30)[0]
        except subprocess.TimeoutExpired:
            p.kill()
            p.communicate()
            raise RuntimeError("a calculator process did not end") from None
        r = json.loads(text or "{}")
        if not r:
            raise RuntimeError("a calculator process failed")
        out.append(r["n"] / r["s"])
    return out


def job_calc(job):
    out = {}
    for name, n, slow in (("1", 1, False), ("2", 2, False), ("4", 4, False), ("slow4", 4, True)):
        ps = start_calcs(job, n, slow)
        time.sleep(job["seconds"])
        out[name] = 1e6 * n / sum(stop_calcs(ps))                 # microseconds of one core per decision
    return out


def job_prepare(job):
    """Real V2 decisions as the learner gets them (league/trainer5.py with nobody learning), and the calculator's inputs."""
    import argparse as ap, torch
    from vespasian import models
    from vespasian.bridge import server
    from vespasian.league.trainer5 import Trainer5
    from vespasian.ops import run
    from vespasian.selfplay import learner

    folder, keep, repo = Path(job["folder"]), [], Path(job["repo"])
    torch.set_num_threads(2)
    pre, start = folder / "keep.js", folder / "node"
    pre.write_text(KEEP_JS)
    os.environ.update(V3B_REPO=str(repo), V3B_CALLS=str(folder / "calls"))
    start.write_text(f'#!/bin/sh\nexec node --require "{pre}" "$@"\n')
    start.chmod(0o755)

    class Bridge(server.BridgeServer):
        def __init__(self, *a, **kw):
            super().__init__(*a, **{**kw, "node": str(start)})

    server.BridgeServer = Bridge
    want = 1024 if job["smoke"] else 8192

    class Enough(Exception):
        pass

    class Nobody(learner.LearnerProc):
        def __init__(self, spec, ring, ctx):
            super().__init__(spec, ring, ctx)
            self.done = 0

        def start(self, timeout_s=0.0):
            s = self.spec
            m = learner.make_model(s["width"], s["init_seed"], kind=s["model"], arch=s["arch"], any_size=s["any_size"])
            learner.save_weights(learner.cpu_state(m), s["weights_path"])
            self.proc = ap.Namespace(pid=os.getpid(), is_alive=lambda: True)

        def check(self): pass
        def version(self): return self.done
        def set_until(self, n): pass
        def pause(self, timeout_s=0.0): pass
        resume = stop = pause

        def updates(self):
            while self.ring.backlog() >= want:
                keep.extend(self.ring.get(want))
                raise Enough
            return self.done

        def command(self, cmd, timeout_s=0.0):
            learner.save_weights(torch.load(cmd["path"], map_location="cpu", weights_only=True)["weights"], self.spec["weights_path"])
            self.done += 1                                     # (or the chooser never picks these weights up)
            return {"lr": self.spec["ppo"]["lr"]}

    learner.LearnerProc = Nobody
    o = run.trainer_options(models.render(models.load(repo / "models/md-v2.json"), run_seed=90421, k_updates=1))
    o["device"] = "cpu"
    if job["smoke"]:
        o["max_in_flight"] = 8
    tr = Trainer5(folder / "run", 90421, **o)
    try:
        if job["weights"]:
            tr.load(torch.load(job["weights"], map_location="cpu", weights_only=True)["weights"], None)
        tr.resume()
        try:
            tr.train_updates(10 ** 9)
        except Enough:
            pass
    finally:
        tr.close()
    Path(job["pool"]).write_bytes(pickle.dumps(keep))
    files = sorted(folder.glob("calls.*"), key=lambda f: -f.stat().st_size)
    lines = files[0].read_text().splitlines()
    head = [x for x in lines if x.startswith('{"t"')]
    rest = [x for x in lines if not x.startswith('{"t"') and x.endswith("}")]
    team, turn = [[x for x in rest if x.startswith('{"pv":' + v)] for v in ("true", "false")]
    n = min(300, int(len(turn) / (1 - PREVIEWS)), int(len(team) / PREVIEWS))
    calls = team[:round(n * PREVIEWS)] + turn[-(n - round(n * PREVIEWS)):]      # (as many team previews as real play has)
    if len(head) < 2 or len(calls) < (20 if job["smoke"] else 100):
        raise RuntimeError(f"too few calculator calls kept: {len(calls)}")
    Path(job["calls"]).write_text("\n".join(head + calls) + "\n")
    return {"decisions": sum(n for _, n in keep), "calls": len(calls)}


JOBS = {"prepare": job_prepare, "gpu": job_gpu, "share": job_share, "calc": job_calc}


# ------------------------------------------------------------------------------------------------ the hour
def training_here(repo):
    """What of this project runs on this machine, the Showdown bot and what it started left out."""
    out = subprocess.run(["ps", "-A", "-ww", "-o", "pid=,ppid=,command="], capture_output=True, text=True).stdout
    ps = {int(a): (int(b), c) for a, b, c in (x.split(None, 2) for x in out.splitlines() if len(x.split(None, 2)) == 3)}
    def above(p):
        seen = []
        while p in ps and p not in seen:
            seen.append(p)
            p = ps[p][0]
        return seen
    me, found = set(above(os.getpid())), []
    for p, (_, c) in ps.items():
        line = above(p)
        if p in me or os.getpid() in line or any("showdown-live" in ps[q][1] for q in line):
            continue
        words = c.split()
        if ("-m" in words and "vespasian." in c and "python" in words[0].lower()) or ("node" in words[0] and "engine/src/worker.js" in c):
            found.append(f"{p}: {c[:110]}")
    return found


def main():
    a = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    a.add_argument("--repo", default=os.getcwd())
    a.add_argument("--weights", help="weights that play the prepared games (default: the newest iteration of runs/md-v2, else fresh)")
    a.add_argument("--out", help="also write the numbers here")
    a.add_argument("--only", help="arms to run, by name, comma separated (prepare always runs)")
    a.add_argument("--smoke", action="store_true", help="seconds per arm, on the processor: tests the tool, measures nothing")
    a.add_argument("--job", help=argparse.SUPPRESS)
    a = a.parse_args()
    repo = Path(a.repo).resolve()
    sys.path.insert(0, str(repo))
    sys.dont_write_bytecode = True
    if a.job:
        job = json.loads(Path(a.job).read_text())
        os.chdir(repo)
        for s in (signal.SIGTERM, signal.SIGHUP):
            signal.signal(s, lambda *_: sys.exit("stopped"))
        Path(job["result"]).write_text(json.dumps(JOBS[job["kind"]](job)))
        return 0
    if not (repo / "models" / "md-v2.json").exists():
        sys.exit("run this from the vespasian folder (or give --repo)")
    if live := training_here(repo):
        sys.exit("something of this project is running, so nothing was started:\n  " + "\n  ".join(live))
    import torch
    dev = "cpu" if a.smoke else "mps"
    if dev == "mps" and not torch.backends.mps.is_available():
        sys.exit("this needs the Mac's GPU (use --smoke to test the tool elsewhere)")
    weights = a.weights
    if weights is None:
        its = sorted((repo / "runs/md-v2/iterations").glob("I*.pt"), key=lambda f: int("".join(c for c in f.stem if c.isdigit()) or 0))
        its = [f for f in its if f.stem[1:].isdigit()]
        weights = str(its[-1]) if its else None
    for s in (signal.SIGTERM, signal.SIGHUP):                      # (also when the terminal is closed)
        signal.signal(s, lambda *_: sys.exit("stopped"))
    T, only = (SMOKE if a.smoke else SECONDS), set(a.only.split(",")) if a.only else None
    folder, res, began = Path(tempfile.mkdtemp(prefix="v3-bench-")), {}, time.time()
    base = {"repo": str(repo), "folder": str(folder), "pool": str(folder / "pool.pkl"), "calls": str(folder / "calls.jsonl"), "dev": dev,
            "smoke": a.smoke, "warm": T["warm"], "weights": weights}
    failed = []

    def run(name, kind, **more):
        if only is not None and name not in only and kind != "prepare":
            return None
        f = folder / "job.json"
        f.write_text(json.dumps({**base, "kind": kind, "result": str(folder / "result.json"), **more}))
        (folder / "result.json").unlink(missing_ok=True)
        with open(folder / "log.txt", "w") as log:
            p = subprocess.Popen([sys.executable, __file__, "--repo", str(repo), "--job", str(f)], stdout=log, stderr=log, start_new_session=True)
            try:
                code = p.wait(timeout=more.get("seconds", 60) * 6 + 900)
            except BaseException:
                code = None
                raise
            finally:
                try:                                              # whatever the arm started ends with it
                    os.killpg(p.pid, signal.SIGTERM if code is None else signal.SIGKILL)
                    if code is None:
                        time.sleep(3)
                        os.killpg(p.pid, signal.SIGKILL)
                except (ProcessLookupError, PermissionError):
                    pass
                p.wait()
        if code or not (folder / "result.json").exists():
            failed.append(name)
            print(f"{name:26s} FAILED\n" + (folder / "log.txt").read_text()[-1500:], flush=True)
            if kind == "prepare":
                raise SystemExit("no decisions to measure with")
            return None
        res[name] = json.loads((folder / "result.json").read_text())
        print(f"{name:26s} " + "  ".join(f"{k} {v:.0f}" if isinstance(v, float) and v > 20 else f"{k} {v:.2f}" if isinstance(v, float)
                                         else f"{k} {v}" for k, v in res[name].items()), flush=True)
        return res[name]

    try:
        print("(rows or decisions per second, one pass; `shared` is learning while also choosing the moves on the same GPU)", flush=True)
        run("prepare", "prepare")
        r = run("v2", "gpu", model="v2", size=512, half=False, seconds=T["v2"])
        best, top = ("v2", 512, False), r["shared"] if r else 0.0
        for m, size, half in SCREEN:
            r = run(f"screen {m} {size} {'fp16' if half else 'fp32'}", "gpu", model=m, size=size, half=half, seconds=T["screen"])
            if r and r["shared"] > top:
                best, top = (m, size, half), r["shared"]
        run("plain", "gpu", model="plain", size=2048, half=True, seconds=T["plain"])
        run("calc", "calc", seconds=T["calc"])
        more = {"model": best[0], "size": best[1], "half": best[2]}
        print(f"(the share arms use {best[0]}, {best[1]} rows a step, {'fp16' if best[2] else 'fp32'})", flush=True)
        run("share", "share", busy=0, slow=False, seconds=T["share"], **more)
        most, mix = 0.0, (1, False)
        for n, slow in ((2, False), (4, True), (1, False), (4, False)):
            r = run(f"share+{'slow' if slow else ''}{n}", "share", busy=n, slow=slow, seconds=T["beside"], **more)
            if r and day(r) > most:
                most, mix = day(r), (n, slow)
        n, slow = mix
        run(f"share+{'slow' if slow else ''}{n} long", "share", busy=n, slow=slow, seconds=T["long"], **more)
        run("v2 again", "gpu", model="v2", size=512, half=False, seconds=T["v2"] * 0.7)
        print()
        lines = verdict(res) if "v2" in res and "share" in res else ["not enough arms ran for a reading"]
        lines += [f"arms that failed: {', '.join(failed)}"] if failed else []
        lines.append(f"took {(time.time() - began) / 60:.0f} minutes" + ("; SMOKE RUN, no number above means anything" if a.smoke else ""))
        print("\n".join(lines), flush=True)
        if a.out:
            Path(a.out).write_text(json.dumps({"arms": res, "reading": lines, "share uses": best, "smoke": a.smoke}, indent=1) + "\n")
        return 1 if failed else 0
    finally:
        shutil.rmtree(folder, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
