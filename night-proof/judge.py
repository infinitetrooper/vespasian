"""The overnight proof's verdict, on the computer that holds the models (processors only): the fast recipe against the plain one, three pairs.

    python judge.py --repo REPO --out OUT --i2 I2.pt --i10 I10.pt [--pairs 5000] [--games 2000] [--jobs 8]

OUT holds run-01 to run-06. Strength: each pair's fast against its plain, 2 x pairs games. Guess and judge: the same turns of I2's and I10's
games for all six, fast less plain. Health: the runs' metrics by fifths. Writes OUT/verdict/; started again it goes on.
"""
import argparse, json, multiprocessing as mp, sys, time
from pathlib import Path

PAIRS = {"1": ("run-02", "run-01"), "2": ("run-03", "run-04"), "3": ("run-06", "run-05")}      # fast, plain
RUNS, SEED, CHUNK, Z = [r for p in PAIRS.values() for r in p], 20261231, 125, 1.96


def one(job):
    import numpy as np, torch
    torch.set_num_threads(1)
    kind, file, a, b, first, last = job
    if not Path(file).is_file():
        from vespasian.score import report
        part = Path(str(file) + ".part")
        if kind == "make": report._make(a, first, last, SEED, part)
        else:
            rows = report._match(a, b, first, last, SEED + 1, True, None)["rows"] if kind == "match" else report._fixed(a, b)["rows"]
            with open(part, "wb") as f: np.save(f, rows)
        part.replace(file)
    return file


def main(a):
    import numpy as np
    from vespasian.score import measure, report
    out, to = Path(a.out), Path(a.out) / "verdict"; to.mkdir(exist_ok=True); f = lambda r: str(out / r / "final.pt"); t0 = time.time()
    steps = lambda n: [(i, min(i + CHUNK, n)) for i in range(0, n, CHUNK)]
    with mp.get_context("spawn").Pool(a.jobs) as pool:
        do = lambda jobs, what: (list(pool.imap_unordered(one, jobs)), print(f"{(time.time() - t0) / 60:.1f} min: {what}", flush=True))
        sets = [("make", str(to / f"positions-{n}-{i:05d}.npz"), m, None, i, j) for n, m in (("I2", a.i2), ("I10", a.i10)) for i, j in steps(a.games // 2)]
        do(sets, "the fixed games")
        fixed = [("fixed", str(to / f"{r}-{Path(s[1]).stem}.npy"), f(r), s[1], 0, 0) for s in sets for r in RUNS]; do(fixed, "guess and judge")
        games = [("match", str(to / f"match-{s}-{i:05d}.npy"), f(PAIRS[s][0]), f(PAIRS[s][1]), i, j) for i, j in steps(a.pairs) for s in PAIRS]; do(games, "the games")
    lines, both = [], []
    ranged = lambda v, z, k=1: f"{k * v:+.4f} ({k * (v - Z * z):+.4f} to {k * (v + Z * z):+.4f})"
    points = {s: np.concatenate([np.load(j[1]) for j in games if f"match-{s}-" in j[1]])[:, 0].reshape(-1, 2).mean(1) for s in PAIRS}
    for name, x in (*((f"pair {s}", points[s]) for s in PAIRS), ("all", np.concatenate(list(points.values())))):
        m, z = 100 * x.mean(), 196 * x.std(ddof=1) / len(x) ** .5; lines.append(f"strength, fast against plain, {name}: {m:.2f}% ({m - z:.2f} to {m + z:.2f}) over {2 * len(x)} games")
    rows = {r: np.concatenate([np.load(j[1]) for j in fixed if Path(j[1]).name.startswith(r)]) for r in RUNS}
    got = {r: report._measures(x, np.arange(len(x)) // 2) for r, x in rows.items()}
    for key, what in (("guess_known", "guess, loss above a perfect reader (lower is better)"), ("guess_turn", "guess, whole turns right"), ("guess_too_sure", "guess, too sure"), ("judge", "judge's miss (lower is better)")):
        lines.append(f"{what}: " + ", ".join(f"{r} {got[r][key][0]:.4f}" for r in RUNS)); d = {}
        for s in PAIRS:
            v = got[PAIRS[s][0]][key][0] - got[PAIRS[s][1]][key][0]; i = got[PAIRS[s][0]][key][1] - got[PAIRS[s][1]][key][1]; d[s] = v, i
            lines.append(f"    fast less plain, pair {s}: {ranged(v, (i ** 2).sum() ** .5)}")
        i = sum(d[s][1] for s in PAIRS) / 3; lines.append(f"    all: {ranged(sum(d[s][0] for s in PAIRS) / 3, (i ** 2).sum() ** .5)}")
    for r in RUNS:
        m = [json.loads(x) for x in (out / r / "metrics.jsonl").read_text().splitlines()]
        num = [k for k in m[-1] if k in ("approx_kl", "grad_norm", "value", "value_loss", "v_loss", "opp_loss", "entropy", "opponent", "policy", "lr") or "grad" in k]
        lines.append(f"{r}: {sum(bool(x['skipped']) for x in m)} skipped of {len(m)}")
        for k in num:
            v = np.array([float(x.get(k) or 0) for x in m]); lines.append(f"    {k:14s} " + " ".join(f"{p.mean():.4g}" for p in np.array_split(v, 5)) + f"  largest {v.max():.4g}")
    (to / "verdict.txt").write_text("\n".join(lines) + "\n"); print("\n".join(lines))


if __name__ == "__main__":
    p = argparse.ArgumentParser(); [p.add_argument(f"--{x}", required=True) for x in ("repo", "out", "i2", "i10")]
    p.add_argument("--pairs", type=int, default=5000); p.add_argument("--games", type=int, default=2000); p.add_argument("--jobs", type=int, default=8)
    a = p.parse_args(); sys.path.insert(0, str(Path(a.repo).resolve())); a.i2, a.i10 = str(Path(a.i2).resolve()), str(Path(a.i10).resolve()); a.out = str(Path(a.out).resolve()); main(a)
