#!/usr/bin/env python3
"""Phase 0, investigation 0.4 SUPPLEMENT (throwaway; not product code; does not change 0.4's pass/fail).

Question: is option B2(b) feasible, i.e. can a bridge drop `nature` from the opponent's `|showteam|`
entry and leave everything else exactly as Showdown sent it?

This script never touches the raw-sheet trust check: 0.4 is judged on Showdown's unfiltered sheet
(tools/phase0/ots_compare.py). Here, for every `|showteam|` line a PLAYER received about the
OPPONENT (validated-team modes cmd and force), it:
  1. applies the candidate filter: split the packed team into sets, clear field 5 (NATURE), rejoin;
  2. checks byte-level: the filtered string differs from the original only in the NATURE field of
     each set (same set count, same 12 fields, all 11 other fields byte-identical);
  3. checks with Showdown's own Teams.unpack (tools/phase0/ots_unpack.js): the unpacked filtered team
     equals the unpacked original team on every key except `nature`, and `nature` is empty;
  4. checks the 1.3/4.15-style property the filter must give: a copy of the sheet with every nature
     changed to a different one, after filtering, is byte-identical to the filtered original;
  5. checks scope: the player's own `|showteam|` line is left untouched (the filter only acts on the
     opponent's side id).

Usage: python -I tools/phase0/ots_filter_feasibility.py <games.jsonl> <out.json>
"""
import json
import os
import subprocess
import sys

NATURE = 5  # index of NATURE in a packed set (sim/teams.ts pack())
NATURES = ["Adamant", "Bashful", "Bold", "Brave", "Calm", "Careful", "Docile", "Gentle", "Hardy", "Hasty",
           "Impish", "Jolly", "Lax", "Lonely", "Mild", "Modest", "Naive", "Naughty", "Quiet", "Quirky",
           "Rash", "Relaxed", "Sassy", "Serious", "Timid"]


def split_sets(packed):
    return [chunk.split("|") for chunk in packed.split("]")]


def join_sets(sets):
    return "]".join("|".join(s) for s in sets)


def drop_nature(packed):
    """The candidate bridge filter: clear NATURE in every set of a packed team."""
    sets = split_sets(packed)
    for s in sets:
        s[NATURE] = ""
    return join_sets(sets)


def change_natures(packed):
    """A pair partner: same sheet with every nature replaced by a different nature."""
    sets = split_sets(packed)
    for s in sets:
        s[NATURE] = NATURES[(NATURES.index(s[NATURE]) + 7) % len(NATURES)] if s[NATURE] in NATURES else "Adamant"
    return join_sets(sets)


def filter_stream_line(line, viewer):
    """Apply the filter to a |showteam| line only if it describes the viewer's opponent."""
    parts = line.split("|")
    side = parts[2]
    if side == viewer:
        return line
    return "|".join(parts[:3]) + "|" + drop_nature("|".join(parts[3:]))


def main(inp, outp):
    here = os.path.dirname(os.path.abspath(__file__))
    root = os.path.dirname(os.path.dirname(here))
    c = {"opp_sheets": 0, "sets": 0, "byte_other_fields_changed": 0, "byte_setcount_or_fieldcount_changed": 0,
         "nature_nonempty_before": 0, "nature_empty_after": 0,
         "unpack_sets_compared": 0, "unpack_nonnature_key_diffs": 0, "unpack_nature_nonempty_after": 0,
         "nature_pairs": 0, "nature_pairs_differ_before": 0, "nature_pairs_identical_after": 0,
         "own_sheets": 0, "own_sheets_modified": 0, "diff_examples": []}
    originals, filtered = [], []
    for raw in open(inp):
        g = json.loads(raw)
        if g["mode"] not in ("cmd", "force"):
            continue
        for viewer in ("p1", "p2"):
            for line in g["received"][viewer].split("\n"):
                if not line.startswith("|showteam|"):
                    continue
                side = line.split("|")[2]
                new_line = filter_stream_line(line, viewer)
                if side == viewer:
                    c["own_sheets"] += 1
                    c["own_sheets_modified"] += int(new_line != line)
                    continue
                c["opp_sheets"] += 1
                orig = "|".join(line.split("|")[3:])
                filt = "|".join(new_line.split("|")[3:])
                so, sf = split_sets(orig), split_sets(filt)
                if len(so) != len(sf) or any(len(a) != 12 or len(b) != 12 for a, b in zip(so, sf)):
                    c["byte_setcount_or_fieldcount_changed"] += 1
                    continue
                for a, b in zip(so, sf):
                    c["sets"] += 1
                    c["nature_nonempty_before"] += int(a[NATURE] != "")
                    c["nature_empty_after"] += int(b[NATURE] == "")
                    if any(a[i] != b[i] for i in range(12) if i != NATURE):
                        c["byte_other_fields_changed"] += 1
                partner = change_natures(orig)
                c["nature_pairs"] += 1
                c["nature_pairs_differ_before"] += int(partner != orig)
                c["nature_pairs_identical_after"] += int(drop_nature(partner) == filt)
                originals.append(orig)
                filtered.append(filt)
    # Showdown's own decoder on both versions
    node = subprocess.run(["node", os.path.join(here, "ots_unpack.js")], cwd=root, check=True,
                          input="\n".join(json.dumps(s) for s in originals + filtered) + "\n",
                          capture_output=True, text=True)
    unpacked = [json.loads(x) for x in node.stdout.splitlines() if x.strip()]
    n = len(originals)
    assert len(unpacked) == 2 * n, (len(unpacked), n)
    for uo, uf in zip(unpacked[:n], unpacked[n:]):
        for so, sf in zip(uo, uf):
            c["unpack_sets_compared"] += 1
            c["unpack_nature_nonempty_after"] += int(bool(sf.get("nature")))
            keys = (set(so) | set(sf)) - {"nature"}
            diffs = [k for k in keys if so.get(k) != sf.get(k)]
            if diffs:
                c["unpack_nonnature_key_diffs"] += 1
                if len(c["diff_examples"]) < 10:
                    c["diff_examples"].append({"keys": diffs, "orig": so, "filtered": sf})
    c["pass"] = (c["opp_sheets"] > 0 and c["byte_other_fields_changed"] == 0
                 and c["byte_setcount_or_fieldcount_changed"] == 0 and c["nature_empty_after"] == c["sets"]
                 and c["unpack_nonnature_key_diffs"] == 0 and c["unpack_nature_nonempty_after"] == 0
                 and c["unpack_sets_compared"] == c["sets"]
                 and c["nature_pairs_identical_after"] == c["nature_pairs"] and c["own_sheets_modified"] == 0)
    json.dump(c, open(outp, "w"), indent=1)
    print(json.dumps({k: v for k, v in c.items() if k != "diff_examples"}))


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
