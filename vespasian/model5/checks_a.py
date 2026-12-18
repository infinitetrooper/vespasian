"""Checks 5.1a-5.1i and 5.2a on sampled real positions (part A's checks, for `verify phase-5` and development runs).

    sample(games, seed, rules="open", hide=False) -> rows
        Real positions from Phase 4's tools, one process at a time (node engine/tools/positions4.js sample, then the
        Rust encoder's filter): each row {obs4, opts, arrays (wire.decode of the Rust block, .n and .kind set), n}.
    run(rows, *, model_seed, half=None, big=512, sens=20, progress=None) -> {check id: row}
        One row per check: {"id", "passed", "count", "measured", "mark"}. Counts are positions (decisions with more
        than one legal option, the only ones the model is asked about), except 5.1i, which counts every decision.
        half: also run 5.2a's half-precision part on the Mac's GPU (None = when MPS is available).
    MARKS: the pass marks (pinned again by thresholds5 / test_thresholds5 in the verify entry).

    python -m vespasian.model5.checks_a --games G --seed S [--register] [--out FILE] [--no-half]
        A development run: samples G games from seed S and prints the rows (with --register, S is appended to the
        development seed registers first: runs/phase-5/seeds-dev.jsonl and $VESPASIAN_DEV_SEED_REGISTER).

What each check measures is the plan's wording (docs/verification/phase-5.md, "Every check"); tests/phase5/
test_model5.py and test_batch5.py are the same checks at a fixed small count.
"""
from __future__ import annotations

import argparse
import base64
import copy
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import numpy as np
import torch

ROOT = Path(__file__).resolve().parents[2]
TOOL = ROOT / "engine" / "tools" / "positions4.js"
CHECK_IDS = ("5.1a", "5.1b", "5.1c", "5.1d", "5.1e", "5.1f", "5.1g", "5.1h", "5.1i", "5.2a")
MARKS = {
    "5.1a": {"min_params": 4_500_000, "max_params": 5_500_000},
    "5.1c": {"mons": 12, "field": 1, "min_facts": 1, "max_facts": 8},
    "5.1d": {"max_sum_diff": 1e-5},
    "5.1f": {"max_prob_sum_diff": 1e-6},
    "5.1g": {"max_prob_diff": 1e-4},
    "5.2a": {"max_diff_fp32": 1e-4, "max_diff_half": 1e-2, "batch": 512},
}


# ------------------------------------------------------------------------------------------------ positions
def sample(games: int, seed: int, rules: str = "open", hide: bool = False) -> list[dict]:
    from vespasian.rsenc import client, wire

    p = subprocess.run(["node", str(TOOL), "sample", "--games", str(int(games)), "--seed", str(int(seed)),
                        "--rules", rules], cwd=ROOT, capture_output=True, text=True, timeout=3600)
    if p.returncode != 0:
        raise RuntimeError(f"positions4.js sample failed: {p.stderr[-2000:]}")
    lines = [json.loads(x) for x in p.stdout.splitlines() if x.strip()]
    out = []
    for r in client.filter_rows(lines, hide=hide):
        if "rs" not in r:
            raise RuntimeError(f"the Rust encoder refused a sampled position: {r.get('rs_error')}")
        a = wire.decode(base64.b64decode(r["rs"]))
        a.n = len(r["opts"])
        a.kind = "preview" if r["obs4"].get("preview") else "turn"
        out.append({"obs4": r["obs4"], "opts": r["opts"], "arrays": a, "n": a.n})
    return out


def _row(cid: str, passed: bool, count: int, measured, mark=None) -> dict:
    return {"id": cid, "passed": bool(passed), "count": int(count), "measured": measured,
            "mark": MARKS.get(cid) if mark is None else mark}


def _chunks(xs, k):
    for i in range(0, len(xs), k):
        yield xs[i:i + k]


def _training_batch(b):
    """A training batch: opponent arrays made from each position's own options, actors moved to tokens 7-12."""
    from vespasian.model5.batch import Batch5
    from vespasian.model5.net import _cols

    c = _cols("sopt_cat")
    out = Batch5({k: v.clone() for k, v in b.items()})
    cat = b["sopt_cat"].clone()
    for col in ("actor", "target", "switch_in"):
        v = cat[..., c[col]]
        cat[..., c[col]] = torch.where(v > 0, (v - 1 + 6) % 12 + 1, v)
    cat[..., c["fact_link1"]] = 0
    cat[..., c["fact_link2"]] = 0
    out["o_sopt_cat"] = cat
    out["o_sopt_num"] = b["sopt_num"].clone()
    out["o_sopt_mask"] = b["sopt_mask"].clone()
    out["o_joint"] = b["joint"].clone()
    out["o_preview_opt"] = torch.where(b["preview_opt"] > 0, b["preview_opt"] + 6, b["preview_opt"])
    out["o_n"] = b["n"].clone()
    out["o_opt_mask"] = b["opt_mask"].clone()
    return out


# ------------------------------------------------------------------------------------------------ the checks
def run(rows: list[dict], *, model_seed: int, half=None, big: int = 512, sens: int = 20, progress=None) -> dict:
    from vespasian.dictionary import vectors
    from vespasian.encoder import Encoder4, shuffle_position
    from vespasian.model.sampling import full_probs
    from vespasian.model5.batch import collate5, legal_rows
    from vespasian.model5.layout import LEGAL_ROWS
    from vespasian.model5.net import PARAM_RANGE, _cols, make_model5, match_moves

    say = progress or (lambda msg: None)
    t0 = time.time()
    res: dict = {}
    model = make_model5(seed=model_seed).eval()
    multi = [r for r in rows if r["n"] > 1]
    arrays = [r["arrays"] for r in multi]
    if not arrays:
        raise ValueError("no position with more than one legal option")

    # 5.1i: legal index i is option row i, on every decision
    bad = 0
    for r in rows:
        a = r["arrays"]
        kind, (_, mask) = legal_rows(a)
        other = LEGAL_ROWS["preview" if kind == "turn" else "turn"][1]
        ok = (int(a[mask].sum()) == r["n"] and bool(a[mask][: r["n"]].all()) and int(a[other].sum()) == 0
              and kind == ("preview" if r["obs4"].get("preview") else "turn"))
        bad += not ok
    res["5.1i"] = _row("5.1i", bad == 0, len(rows), {"mismatches": bad}, {"mismatches": 0})
    say(f"5.1i: {len(rows)} decisions, {bad} mismatches")

    # 5.1a: the size
    n_par = model.param_count()
    buf = dict(model.named_buffers())
    ok = (PARAM_RANGE[0] <= n_par <= PARAM_RANGE[1] and n_par == sum(p.numel() for p in model.parameters())
          and "desc_table" in buf)
    res["5.1a"] = _row("5.1a", ok, 1, {"params": n_par, "arch": {"width": model.width, "layers": model.layers}})
    say(f"5.1a: {n_par:,} parameters")

    # 5.1b, 5.1c, 5.1d (sums and slot dependence), 5.1f, 5.1h: chunks of positions
    lay = model.token_layout()
    seen_shapes = []
    hook = model.blocks[0].register_forward_pre_hook(lambda m, a: seen_shapes.append(tuple(a[0].shape)))
    b_ok = c_ok = f_ok = True
    d_sum = 0.0
    d_slot_bad = d_prev_bad = d_match_bad = 0
    inter_abs = []
    f_dev = 0.0
    cs, cv = _cols("sopt_cat"), _cols("move_cat")
    try:
        for chunk in _chunks(arrays, 64):
            b = collate5(chunk)
            with torch.no_grad():
                out = model(b, predict=False)
                s1, s2, inter = model.pair_parts(b)
                pred_none = model(b).pred_logits is None
            B, N = b["opt_mask"].shape
            b_ok &= (out.policy is out.logits and tuple(out.logits.shape) == (B, N) and tuple(out.value.shape) == (B,)
                     and bool(((out.value >= 0) & (out.value <= 1)).all()) and out.pred_logits is None and pred_none)
            mask = b["opt_mask"]
            d_sum = max(d_sum, float(((s1 + s2 + inter) - out.logits)[mask].abs().max()))
            inter_abs.append(inter[mask].abs())
            for i in range(B):
                n = int(b["n"][i])
                if bool(b["preview"][i]):
                    opt = b["preview_opt"][i, :n]
                    if n != 90 or not bool(((opt >= 1) & (opt <= 6)).all()):
                        d_prev_bad += 1
                        continue
                    for cols, s in ((slice(0, 2), s1), (slice(2, 4), s2)):
                        keys = [tuple(sorted(x)) for x in opt[:, cols].tolist()]
                        groups: dict = {}
                        for j, k in enumerate(keys):
                            groups.setdefault(k, set()).add(float(s[i, j]))
                        d_prev_bad += sum(len(v) > 1 for v in groups.values())
                else:
                    for col, s in ((0, s1), (1, s2)):
                        ja = b["joint"][i, :n, col]
                        for k in ja.unique().tolist():
                            v = s[i, :n][ja == k]
                            d_slot_bad += int(float(v.max() - v.min()) != 0.0)
            cat = b["sopt_cat"].reshape(B, 52, -1)
            m = match_moves(cat[..., cs["actor"]], cat[..., cs["move"]], cat[..., cs["move_vec"]],
                            b["move_cat"][..., cv["move"]], b["move_cat"][..., cv["move_vec"]], b["move_mask"])
            used = b["sopt_mask"].reshape(B, 52) & (cat[..., cs["kind"]] == 1) & (cat[..., cs["move"]] > 0)
            d_match_bad += int((m.sum(-1)[used] != 1).sum())
            p = full_probs(out.logits)
            f_ok &= bool((p[~mask] == 0).all()) and bool(torch.isinf(out.logits[~mask]).all())
            f_dev = max(f_dev, float((p.sum(-1) - 1).abs().max()))
    finally:
        hook.remove()
    c_ok = (lay["mons"] == 12 and lay["field"] == 1 and 1 <= lay["facts"] <= 8
            and all(s[1] == 13 + lay["facts"] for s in seen_shapes))
    res["5.1b"] = _row("5.1b", b_ok, len(arrays), {"outputs": ["policy", "value", "pred_logits"]})
    res["5.1c"] = _row("5.1c", c_ok, len(arrays), {"layout": lay, "block0_input": sorted(set(s[1:] for s in seen_shapes))})
    inter_mean = float(torch.cat(inter_abs).mean())
    say(f"5.1b/c: outputs and layout on {len(arrays)} positions")

    # 5.1d / 5.1e (part): an option's own inputs change its score, not other options' and not the value
    sens_bad = sens_n = 0
    turn_idx = [i for i, a in enumerate(arrays) if a.kind == "turn"]
    for i in turn_idx[:sens]:
        b = collate5([arrays[i]])
        na = int(b["sopt_mask"][0, 0].sum())
        ks = [k for k in range(na) if int(b["sopt_cat"][0, 0, k, cs["kind"]]) == 1]
        if na < 2 or not ks:
            continue
        k = ks[0]
        with torch.no_grad():
            base_s1, _, _ = model.pair_parts(b)
            base_v = model(b, predict=False).value
        for col in ("move_vec", "target", "fact_link1"):
            alt = type(b)({key: v.clone() for key, v in b.items()})
            cur = int(alt["sopt_cat"][0, 0, k, cs[col]])
            if col == "fact_link1" and cur == 0:
                continue
            new = {"move_vec": cur + 1, "target": 7 if cur != 7 else 8, "fact_link1": 0}[col]
            alt["sopt_cat"][0, 0, k, cs[col]] = new
            with torch.no_grad():
                s1, _, _ = model.pair_parts(alt)
                v = model(alt, predict=False).value
            n = int(b["n"][0])
            ja = b["joint"][0, :n, 0]
            mine = ja == k
            sens_n += 1
            sens_bad += int(not (float((s1[0, :n][mine] - base_s1[0, :n][mine]).abs().max()) > 0
                                 and torch.equal(s1[0, :n][~mine], base_s1[0, :n][~mine])
                                 and torch.equal(v, base_v)))
    d_ok = (d_sum <= MARKS["5.1d"]["max_sum_diff"] and d_slot_bad == 0 and d_prev_bad == 0 and d_match_bad == 0
            and sens_bad == 0 and sens_n > 0 and inter_mean < 0.05)
    res["5.1d"] = _row("5.1d", d_ok, len(arrays), {
        "max_sum_diff": d_sum, "slot_dependence_violations": d_slot_bad, "preview_violations": d_prev_bad,
        "move_match_failures": d_match_bad, "option_input_changes": sens_n, "option_input_failures": sens_bad,
        "mean_abs_interaction": inter_mean})
    say(f"5.1d: sum diff {d_sum:.2e}, {sens_n} option-input changes")

    # 5.1e: the description table and its squeeze
    table, _ = vectors.load()
    t = model.desc_table
    sq = model.desc_squeeze
    e_ok = ("desc_table" not in {n for n, _ in model.named_parameters()}
            and tuple(t.shape) == (table.shape[0] + 1, 1024) and float(t[0].abs().sum()) == 0.0
            and np.array_equal(t[1:].numpy(), table) and isinstance(sq, torch.nn.Linear) and sq.in_features == 1024
            and sq.weight.requires_grad)
    res["5.1e"] = _row("5.1e", e_ok, 1, {"table": list(t.shape), "squeeze": [sq.in_features, sq.out_features]})

    res["5.1f"] = _row("5.1f", f_ok and f_dev <= MARKS["5.1f"]["max_prob_sum_diff"], len(arrays),
                       {"max_prob_sum_diff": f_dev})
    say(f"5.1f: largest |sum - 1| {f_dev:.2e}")

    # 5.1g: slot and move order shuffled (the Python encoder is the shuffle's answer key)
    enc = Encoder4()
    g_dev = 0.0
    moved = 0
    for chunk in _chunks(list(range(len(multi))), 64):
        a, bb = [], []
        for i in chunk:
            r = multi[i]
            p = enc.encode(r["obs4"], r["opts"])
            p.n = r["n"]
            o, opts = shuffle_position(r["obs4"], r["opts"], 9000 + i)
            q = enc.encode(o, opts)
            q.n = len(opts)
            a.append(p)
            bb.append(q)
            moved += not np.array_equal(p["mon_cat"], q["mon_cat"])
        with torch.no_grad():
            pa = full_probs(model(collate5(a), predict=False).logits)
            pb = full_probs(model(collate5(bb), predict=False).logits)
        g_dev = max(g_dev, float((pa - pb).abs().max()))
    res["5.1g"] = _row("5.1g", g_dev <= MARKS["5.1g"]["max_prob_diff"] and moved > len(multi) // 2, len(multi),
                       {"max_prob_diff": g_dev, "inputs_moved": moved})
    say(f"5.1g: largest probability change {g_dev:.2e}")

    # 5.1h: forward and backward on training batches
    m = copy.deepcopy(model).train()
    h_ok = True
    bare = model.drop_prediction_head()
    for chunk in list(_chunks(arrays, 64))[:4]:
        tb = _training_batch(collate5(chunk))
        out = m(tb)
        tgt = torch.zeros(len(tb), dtype=torch.long)
        loss = (torch.nn.functional.cross_entropy(out.logits, tgt) + (out.value - 0.5).pow(2).mean()
                + 0.1 * torch.nn.functional.cross_entropy(out.pred_logits, tgt))
        m.zero_grad()
        loss.backward()
        h_ok &= bool(torch.isfinite(loss)) and all(p.grad is not None and bool(torch.isfinite(p.grad).all())
                                                   for p in m.parameters())
        with torch.no_grad():
            o1, o2 = model(tb), bare(tb)
        h_ok &= (o1.pred_logits is not None and o2.pred_logits is None and torch.equal(o1.logits, o2.logits)
                 and torch.equal(o1.value, o2.value))
    shared = {id(p) for p in model.shared_parameters()}
    h_ok &= bool(shared) and not any(id(p) in shared for n, p in model.named_parameters() if "pred" in n)
    res["5.1h"] = _row("5.1h", h_ok, 1, {"batches": min(4, len(list(_chunks(arrays, 64))))})
    say("5.1h: forward and backward")

    # 5.2a: alone or inside a batch of 512 (other rows and padding differ)
    res["5.2a"] = _alone_vs_batch(model, arrays, big, half, say)
    for r in res.values():
        r["seconds"] = round(time.time() - t0, 1)
    return {k: res[k] for k in CHECK_IDS}


def _alone_vs_batch(model, arrays, big, half, say) -> dict:
    from vespasian.model5.batch import collate5

    def compare(dev, amp):
        mdl = copy.deepcopy(model).to(dev).eval()
        worst = 0.0
        count = 0
        order = list(range(len(arrays)))
        for start in range(0, len(order), big):
            idx = order[start:start + big]
            mix = [arrays[idx[j % len(idx)]] if j < len(idx) else arrays[(7 * j) % len(arrays)] for j in range(big)]
            with torch.no_grad(), torch.autocast(dev, dtype=torch.float16, enabled=amp):
                ob = mdl(collate5(mix).to(dev), predict=False)
                lb, vb = ob.logits.float().cpu(), ob.value.float().cpu()
                for j, i in enumerate(idx):
                    oa = mdl(collate5([arrays[i]]).to(dev), predict=False)
                    n = arrays[i].n
                    worst = max(worst, float((lb[j, :n] - oa.logits.float().cpu()[0, :n]).abs().max()),
                                abs(float(vb[j]) - float(oa.value.float().cpu()[0])))
                    count += 1
        return worst, count

    w32, n32 = compare("cpu", False)
    say(f"5.2a: fp32 largest difference {w32:.2e} over {n32} positions")
    out = {"max_diff_fp32": w32}
    ok = w32 <= MARKS["5.2a"]["max_diff_fp32"]
    use_half = torch.backends.mps.is_available() if half is None else bool(half)
    if use_half:
        w16, _ = compare("mps", True)
        out["max_diff_half"] = w16
        ok &= w16 <= MARKS["5.2a"]["max_diff_half"]
        say(f"5.2a: half precision largest difference {w16:.2e}")
    else:
        out["max_diff_half"] = None
    return _row("5.2a", ok, n32, out)


# ------------------------------------------------------------------------------------------------ command line
def _register(seed: int, purpose: str, derived: dict) -> None:
    from vespasian.calc.seeds import SeedRegister

    paths = [ROOT / "runs" / "phase-5" / "seeds-dev.jsonl"]
    ext = os.environ.get("VESPASIAN_DEV_SEED_REGISTER")
    if ext and Path(ext).resolve() != paths[0].resolve():
        paths.append(Path(ext))
    for p in paths:
        SeedRegister(p).add(int(seed), purpose, derived=derived)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m vespasian.model5.checks_a", description=__doc__.split("\n\n")[0])
    ap.add_argument("--games", type=int, required=True)
    ap.add_argument("--seed", type=int, required=True)
    ap.add_argument("--register", action="store_true", help="register the seed as a development seed first")
    ap.add_argument("--out", type=Path, default=None)
    ap.add_argument("--no-half", action="store_true")
    a = ap.parse_args(argv)
    from vespasian.calc.seeds import derive

    derived = {name: derive(a.seed, name) for name in ("5.1-positions", "5.1-model")}
    if a.register:
        _register(a.seed, "phase 5 part A development run of 5.1a-i and 5.2a (vespasian.model5.checks_a)", derived)
    say = lambda m: print(f"[{time.strftime('%H:%M:%S')}] {m}", flush=True)  # noqa: E731
    say(f"sampling {a.games} games from seed {a.seed}")
    rows = sample(a.games, derived["5.1-positions"])
    say(f"{len(rows)} decisions")
    res = run(rows, model_seed=derived["5.1-model"], half=False if a.no_half else None, progress=say)
    out = {"run_seed": a.seed, "formal": False, "games": a.games, "decisions": len(rows), "checks": res}
    text = json.dumps(out, indent=1)
    if a.out:
        a.out.parent.mkdir(parents=True, exist_ok=True)
        a.out.write_text(text)
    for r in res.values():
        say(f"{r['id']}: {'pass' if r['passed'] else 'FAIL'} ({r['count']}) {json.dumps(r['measured'])}")
    return 0 if all(r["passed"] for r in res.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
