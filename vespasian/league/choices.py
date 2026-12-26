"""Does V1 still choose as it did? The benchmark plays V1 with this code, whose fixes changed some of the inputs that V1
was trained with, and with another calculator build. V1 can't play a match against itself on two versions of the code, so
this compares its choices instead (docs/verification/v2/w12b.md; a step before the benchmark).

    python -m vespasian.league.choices --version-file V<n>.pt --old CHECKOUT [--positions N] [--out FILE]

The games of the frozen V1 fixture (tests/v2/fixtures/v1-open-blocks.json.gz: V1's own teams, open sheets, 5,000 decisions)
are played with this code and with CHECKOUT, another folder of this project with its calculator and encoder built, such as
runs/final/code, the copy V1 was trained from. In each, that folder's engine, calculator, encoder and network code turn
every position into V1's probabilities, trimmed as in every match game. Then, position by position:

    expected share      the share of decisions in which V1 would now choose something else: the mean over all positions of
                        half the summed change of the probabilities (two draws made with the same luck differ that often).
                        A position that the other code does not reach at all counts as a decision that changed
    favourite changed   the most likely option is another one

Above LIMIT the owner is told before the benchmark is played. The limit is 1 decision in 100. V1 has about 12 decisions in
one game, so that is about one other choice in 8 games. If each of them cost V1 as much as 5 points of its chance to win, a
match would move by 0.6 points, a fifth of its margin of error (3.1 points at 1,000 games).

    collect(version_file, code, *, positions, seed) -> {"rows", "info"}     compare(old, new) -> dict
    run(version_file, old, *, positions=None) -> the result                 report(result) -> text
Exit codes: 0 within the limit, 1 above it, 2 refused, 3 nothing compared (no --old: it is only shown that V1 plays here).
"""
# Only the standard library up here: the other checkout's Python runs this file too (play_here), with its own packages.
from __future__ import annotations

import argparse
import base64
import gzip
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FIXTURE = ROOT / "tests" / "v2" / "fixtures" / "v1-open-blocks.json.gz"
FIXTURE_JS = ROOT / "tests" / "v2" / "v1_fixture.js"
FORMAT = "vespasian-choices/1"
LIMIT = 0.01
STEPS = (0.001, 0.01, 0.1)              # "changed by more than"
BATCH = 64


class Refused(ValueError):
    pass


# ------------------------------------------------------------------------------------------- in one of the two folders
def play_here(version_file: str, code: str, positions: int, seed: int, out: str) -> None:
    """Runs in a process whose `vespasian` is that of `code`."""
    import torch

    import vespasian
    from vespasian.league import model_api, versions
    from vespasian.model.sampling import full_probs, trimmed
    from vespasian.rsenc import wire

    if Path(vespasian.__file__).resolve().parents[1] != Path(code).resolve():
        raise RuntimeError(f"the code in use is {vespasian.__file__}, not that of {code}")
    model, meta = versions.load_version(version_file)
    enc = model_api.play_encoder()
    p = subprocess.Popen(["node", str(FIXTURE_JS), "--code", code, "--positions", str(positions), "--seed", str(seed),
                          "--blocks"], stdout=subprocess.PIPE, text=True)
    held, summary = [], None
    with open(out, "w") as fh:
        def flush():
            if not held:
                return
            with torch.no_grad():
                logits, _ = model_api.forward(model, enc.collate([pos for _, pos in held]))
            probs = trimmed(full_probs(logits.float()))
            for (r, pos), row in zip(held, probs):
                keep = {k: r[k] for k in ("game", "gameSeed", "side", "turn", "n", "opts_sha256", "sha256")}
                fh.write(json.dumps({**keep, "probs": row[:pos.n].tolist()}) + "\n")
            held.clear()

        for line in p.stdout:
            r = json.loads(line)
            if "summary" in r:
                summary = r["summary"]
                continue
            pos = wire.decode(base64.b64decode(r["block"]))
            pos.n = int(r["n"])
            held.append((r, pos))
            if len(held) == BATCH:
                flush()
        flush()
        if p.wait() != 0 or summary is None:
            raise RuntimeError(f"v1_fixture.js ended with exit code {p.returncode}")
        fh.write(json.dumps({"info": {"weights_sha256": model_api.weights_sha256(model), "version": meta["version"],
                                      "showdown_commit": summary["showdown_commit"],
                                      "calculator_build": summary["calculator_build"],
                                      "encoder_build": summary["encoder"]["buildHash"]}}) + "\n")


# ------------------------------------------------------------------------------------------------------------ this code
def collect(version_file, code, *, positions: int, seed: int) -> dict:
    from vespasian.ops import pin

    code = Path(code).resolve()
    if not (code / "vespasian" / "league" / "versions.py").is_file():
        raise Refused(f"{code} is not a folder of this project")
    with tempfile.TemporaryDirectory(prefix="vespasian-choices-") as d:
        out = Path(d) / "rows.jsonl"
        # -P: this file's own folder must not hide the other checkout's modules
        p = subprocess.run([sys.executable, "-P", str(Path(__file__).resolve()), "--play-here", str(code),
                            "--version-file", str(Path(version_file).resolve()), "--positions", str(positions),
                            "--seed", str(seed), "--out", str(out)], cwd=code, capture_output=True, text=True,
                           env={**os.environ, "PYTHONPATH": str(code), "PYTHONDONTWRITEBYTECODE": "1"})
        if p.returncode != 0:
            raise Refused(f"the games could not be played with the code in {code}: {p.stderr[-3000:].strip()}")
        *rows, last = [json.loads(x) for x in out.read_text().splitlines()]
    if len(rows) != positions:
        raise Refused(f"{len(rows)} positions, not {positions}, with the code in {code}")
    return {"rows": rows, "info": {**last["info"], "commit": pin.commit(code)}}


def _by_game(rows: list) -> dict:
    out: dict = {}
    for r in rows:
        out.setdefault(r["game"], []).append(r)
    return out


def compare(old: list, new: list) -> dict:
    """`rows` of two collections. A game is followed until its decisions are no longer the same ones (another side, turn or
    list of options); from there on its positions are `lost`. The last game, cut off by the number of positions, is
    compared as far as both go."""
    a, b = _by_game(old), _by_game(new)
    last = max({*a, *b})
    compared = lost = inputs = favourite = 0
    total, moved, over = 0.0, [], dict.fromkeys(map(str, STEPS), 0)
    for g in sorted({*a, *b}):
        xs, ys = a.get(g, []), b.get(g, [])
        same = 0
        for x, y in zip(xs, ys):
            if any(x[k] != y[k] for k in ("gameSeed", "side", "turn", "n", "opts_sha256")):
                break
            same += 1
            change = sum(abs(p - q) for p, q in zip(x["probs"], y["probs"])) / 2
            top = [max(range(len(r["probs"])), key=r["probs"].__getitem__) for r in (x, y)]
            compared += 1
            total += change
            inputs += x["sha256"] != y["sha256"]
            favourite += top[0] != top[1]
            for s in STEPS:
                over[str(s)] += change > s
            if change > STEPS[0]:
                moved.append({"game": g, "decision": same - 1, "side": x["side"], "turn": x["turn"], "change": round(change, 4),
                              "favourite_changed": top[0] != top[1], "same_inputs": x["sha256"] == y["sha256"]})
        cut_off = g == last and same == min(len(xs), len(ys))
        lost += 0 if cut_off else max(len(xs), len(ys)) - same
    of = compared + lost
    share = (total + lost) / of
    return {"positions": of, "compared": compared, "lost": lost, "inputs_changed": inputs, "favourite_changed": favourite,
            "changed_by_more_than": over, "expected_share": share, "largest": sorted(moved, key=lambda m: -m["change"])[:10],
            "limit": LIMIT, "within": share <= LIMIT}


def run(version_file, old, *, positions: int | None = None) -> dict:
    from vespasian.league import names                       # not at the top: the old code, which runs this file too, has none

    fx = json.loads(gzip.decompress(FIXTURE.read_bytes()))
    n, seed = positions or len(fx["positions"]), fx["source"]["seed"]
    new = collect(version_file, ROOT, positions=n, seed=seed)
    out = {"format": FORMAT, "name": names.of_file(version_file) or f"V{new['info']['version']}", "positions": n, "fixture_seed": seed, "new": new["info"], "old": None}
    if old is None:
        return out
    before = collect(version_file, old, positions=n, seed=seed)
    if before["info"]["weights_sha256"] != new["info"]["weights_sha256"]:
        raise Refused("the two folders do not read the same weights from the file")
    return {**out, "old": before["info"], **compare(before["rows"], new["rows"])}


def report(r: dict) -> str:
    def code(what, i):
        return (f"  {what:<9} commit {str(i['commit'])[:12]}, calculator {i['calculator_build'][:12]}, "
                f"encoder {i['encoder_build'][:12]}")
    out = [f"{r['name']} (weights {r['new']['weights_sha256'][:12]}), the {r['positions']} fixture positions",
           code("this code", r["new"])]
    if r["old"] is None:
        return "\n".join(out + ["NOT COMPARED: give the code it was trained with as --old"])
    n = r["positions"]

    def share(x):
        return f"{x} of {n} ({100 * x / n:.2f}%)"
    out += [code("old code", r["old"]),
            f"  inputs changed            {share(r['inputs_changed'])}",
            *(f"  choice moved by > {100 * float(s):<5g} % {share(k)}" for s, k in r["changed_by_more_than"].items()),
            f"  another favourite option  {share(r['favourite_changed'])}",
            f"  positions not reached     {share(r['lost'])}",
            f"  expected other choices    {100 * r['expected_share']:.3f}% of the decisions (limit {100 * r['limit']:g}%)"]
    out += [f"    game {m['game']} decision {m['decision']} ({m['side']}, turn {m['turn']}): moved {100 * m['change']:.1f}%"
            + ("" if m["same_inputs"] else ", inputs changed") for m in r["largest"][:5]]
    return "\n".join(out + ["WITHIN THE LIMIT" if r["within"] else
                            "ABOVE THE LIMIT: tell the owner before the benchmark is played. This code plays V1 differently "
                            "from the code it was trained with"])


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m vespasian.league.choices", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--version-file", required=True, help="V1's chosen version, V<n>.pt")
    ap.add_argument("--old", help="a built checkout of the code it was trained with (default: none, nothing is compared)")
    ap.add_argument("--positions", type=int, help="fewer than the fixture's 5,000, for a try")
    ap.add_argument("--out", help="also write the result here, as JSON")
    ap.add_argument("--play-here", help=argparse.SUPPRESS)
    ap.add_argument("--seed", type=int, help=argparse.SUPPRESS)
    a = ap.parse_args(argv)
    if a.play_here:
        play_here(a.version_file, a.play_here, a.positions, a.seed, a.out)
        return 0
    try:
        if not Path(a.version_file).is_file():
            raise Refused(f"no such file: {a.version_file}")
        r = run(a.version_file, a.old, positions=a.positions)
    except Refused as e:
        print(f"refused: {e}", file=sys.stderr)
        return 2
    print(report(r))
    if a.out:
        Path(a.out).parent.mkdir(parents=True, exist_ok=True)
        Path(a.out).write_text(json.dumps(r, indent=1) + "\n")
    return 3 if r["old"] is None else 0 if r["within"] else 1


if __name__ == "__main__":
    sys.exit(main())
