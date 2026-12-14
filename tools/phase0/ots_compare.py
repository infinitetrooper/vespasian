#!/usr/bin/env python3
"""Phase 0, investigation 0.4 (throwaway): compare what open team sheets reveal with the true teams.

Reads the JSONL written by tools/phase0/ots_capture.js. For every game, mode and receiving stream
(p1, p2, spectator) it parses every `|showteam|` line with its own parser of Showdown's packed-team
format (independent of Showdown's code), and compares field by field with the true team the battle
was given. It also cross-checks its parser against Showdown's own Teams.unpack, records what else
each player receives about the opponent before battle start, and checks that a player's stream
never carries the opponent's request (which holds exact stats).

Usage: python -I tools/phase0/ots_compare.py <games.jsonl> <out.json>
"""
import json
import re
import sys
from collections import Counter, defaultdict


def to_id(s):
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


# Packed set layout (Showdown sim/teams.ts pack()):
# NAME|SPECIES|ITEM|ABILITY|MOVES|NATURE|EVS|GENDER|IVS|SHINY|LEVEL|HAPPINESS[,HPTYPE,POKEBALL,GMAX,DMAXLEVEL,TERATYPE]
FIELDS = ["name", "species", "item", "ability", "moves", "nature", "evs", "gender", "ivs", "shiny", "level", "happiness"]
MISC = ["hpType", "pokeball", "gigantamax", "dynamaxLevel", "teraType"]


def parse_packed(buf):
    sets = []
    for chunk in buf.split("]"):
        parts = chunk.split("|")
        if len(parts) != 12:
            raise ValueError(f"packed set has {len(parts)} fields, expected 12: {chunk!r}")
        d = dict(zip(FIELDS, parts))
        misc = d["happiness"].split(",")
        d["happiness"] = misc[0]
        d["misc"] = dict(zip(MISC, misc[1:] + [""] * (5 - len(misc[1:])))) if len(misc) > 1 else {k: "" for k in MISC}
        d["moves"] = d["moves"].split(",") if d["moves"] else []
        d["species_resolved"] = d["species"] or d["name"]
        sets.append(d)
    return sets


def compare_set(rev, true, eng):
    """Return {field: (status, revealed, true)}; status in match/mismatch/absent/present."""
    out = {}
    true_gender = "" if true.get("gender") in ("N", None) else true["gender"]
    # Revealed-and-should-match fields (decisions.md: species, items, abilities, moves, mechanic choice)
    out["species"] = to_id(rev["species_resolved"]) == to_id(true["species"]), rev["species_resolved"], true["species"]
    out["item"] = to_id(rev["item"]) == to_id(true.get("item")), rev["item"], true.get("item")
    out["ability"] = to_id(rev["ability"]) == to_id(true.get("ability")), rev["ability"], true.get("ability")
    out["moves"] = [to_id(m) for m in rev["moves"]] == [to_id(m) for m in true["moves"]], rev["moves"], true["moves"]
    # Fields not in decisions.md's list, revealed by Showdown: compare with truth anyway
    out["nature"] = rev["nature"] == (true.get("nature") or ""), rev["nature"], true.get("nature")
    out["gender"] = rev["gender"] == true_gender and rev["gender"] == eng["gender"], rev["gender"], true_gender
    lvl = int(rev["level"]) if rev["level"] else 100
    out["level"] = lvl == eng["level"] == true.get("level", 100), lvl, true.get("level")
    # Nickname: the name field should be the species, not the nickname
    out["nickname_hidden"] = to_id(rev["name"]) == to_id(rev["species_resolved"]), rev["name"], true.get("name")
    return out


def main(inp, outp):
    games = [json.loads(line) for line in open(inp)]
    cells = defaultdict(lambda: {
        "games": 0, "finished": 0, "crashes": 0, "rejected": 0,
        "showteam_lines": Counter(), "sets_checked": 0,
        "field_match": Counter(), "field_mismatch": Counter(), "mismatch_examples": [],
        "spread_present": Counter(), "spread_absent": Counter(), "spread_field_true_nonempty": Counter(),
        "other_absent": Counter(), "other_present": Counter(), "other_true_nonempty": Counter(),
        "parser_vs_showdown_disagree": 0, "parser_vs_showdown_checked": 0,
        "opponent_request_seen": 0, "showteam_before_teampreview_request": Counter(),
        "pre_start_opponent_line_types": Counter(), "uhtml_otsrequest_lines": 0,
        "true_mega_stone_sets": 0, "mega_stone_revealed": 0,
    })
    for g in games:
        c = cells[(g["formatid"], g["mode"])]
        c["games"] += 1
        c["finished"] += int(g["finished"])
        c["crashes"] += len(g["crashErrors"])
        c["rejected"] += len(g["rejectedChoices"])
        truth = {"p1": g["battleTeams"][0], "p2": g["battleTeams"][1]}
        engine = {"p1": g["engineView"][0], "p2": g["engineView"][1]}
        for stream in ("p1", "p2", "spectator"):
            lines = g["received"][stream].split("\n")
            st = [ln for ln in lines if ln.startswith("|showteam|")]
            c["showteam_lines"][f"{stream}:{len(st)}"] += 1
            c["uhtml_otsrequest_lines"] += sum(1 for ln in lines if ln.startswith("|uhtml|otsrequest|"))
            if stream in ("p1", "p2"):
                opp = "p2" if stream == "p1" else "p1"
                # Requests seen by this player must all be its own
                for ln in lines:
                    if ln.startswith("|request|"):
                        body = ln[len("|request|"):]
                        if body:
                            req = json.loads(body)
                            if req.get("side", {}).get("id") != stream:
                                c["opponent_request_seen"] += 1
                # Ordering: sheet lines arrive before the team-preview request?
                idx_req = next((i for i, ln in enumerate(lines) if ln.startswith("|request|") and '"teamPreview":true' in ln), None)
                idx_st = [i for i, ln in enumerate(lines) if ln.startswith("|showteam|")]
                if idx_st:
                    c["showteam_before_teampreview_request"][str(idx_req is not None and max(idx_st) < idx_req)] += 1
                # What lines mention the opponent before |start (team preview phase)?
                for ln in lines:
                    if ln == "|start":
                        break
                    parts = ln.split("|")
                    if len(parts) > 2 and parts[2].startswith(opp):
                        c["pre_start_opponent_line_types"][parts[1]] += 1
            for ln in st:
                parts = ln.split("|")
                side = parts[2]
                rev_sets = parse_packed("|".join(parts[3:]))
                tr = truth[side]
                if len(rev_sets) != len(tr):
                    c["field_mismatch"]["team_size"] += 1
                    continue
                for rev, true, eng in zip(rev_sets, tr, engine[side]):
                    c["sets_checked"] += 1
                    for field, (ok, rv, tv) in compare_set(rev, true, eng).items():
                        if ok:
                            c["field_match"][field] += 1
                        else:
                            c["field_mismatch"][field] += 1
                            if len(c["mismatch_examples"]) < 20:
                                c["mismatch_examples"].append({"game": g["game"], "stream": stream, "side": side, "field": field, "revealed": rv, "true": tv})
                    # Spread fields (Champions: Stat Points stored in evs, IVs fixed 31, nature)
                    true_sp_nonzero = any((true.get("evs") or {}).values())
                    for fname, present, true_nonempty in (
                        ("stat_points(evs)", rev["evs"] != "", true_sp_nonzero),
                        ("ivs", rev["ivs"] != "", True),
                        ("nature", rev["nature"] != "", bool(true.get("nature"))),
                    ):
                        (c["spread_present"] if present else c["spread_absent"])[fname] += 1
                        if true_nonempty:
                            c["spread_field_true_nonempty"][fname] += 1
                    # Other non-sheet fields that should not be shown
                    for fname, present, true_nonempty in (
                        ("shiny", rev["shiny"] != "", bool(true.get("shiny"))),
                        ("happiness", rev["happiness"] != "", true.get("happiness") is not None),
                        ("pokeball", rev["misc"]["pokeball"] != "", bool(true.get("pokeball"))),
                        ("teraType", rev["misc"]["teraType"] != "", bool(true.get("teraType"))),
                        ("hpType", rev["misc"]["hpType"] != "", bool(true.get("hpType"))),
                        ("gigantamax", rev["misc"]["gigantamax"] != "", bool(true.get("gigantamax"))),
                        ("dynamaxLevel", rev["misc"]["dynamaxLevel"] != "", true.get("dynamaxLevel") not in (None, 10)),
                    ):
                        (c["other_present"] if present else c["other_absent"])[fname] += 1
                        if true_nonempty:
                            c["other_true_nonempty"][fname] += 1
                    if to_id(true.get("item")) in set(g["megaStoneIds"]):
                        c["true_mega_stone_sets"] += 1
                        if to_id(rev["item"]) == to_id(true.get("item")):
                            c["mega_stone_revealed"] += 1
                # Cross-check parser vs Showdown's own Teams.unpack (recorded from p1's stream)
                if stream == "p1":
                    sd = next((u for u in g["showdownUnpack"] if u["side"] == side), None)
                    if sd:
                        for rev, s in zip(rev_sets, sd["sets"]):
                            c["parser_vs_showdown_checked"] += 1
                            same = (
                                to_id(rev["species_resolved"]) == to_id(s.get("species") or s.get("name"))
                                and to_id(rev["item"]) == to_id(s.get("item"))
                                and to_id(rev["ability"]) == to_id(s.get("ability"))
                                and [to_id(m) for m in rev["moves"]] == [to_id(m) for m in s.get("moves", [])]
                                and rev["nature"] == (s.get("nature") or "")
                                and rev["gender"] == (s.get("gender") or "")
                                and (int(rev["level"]) if rev["level"] else 100) == (s.get("level") or 100)
                                and (rev["evs"] == "") == (not any((s.get("evs") or {}).values()))
                            )
                            c["parser_vs_showdown_disagree"] += int(not same)
    result = {}
    for (fmt, mode), c in sorted(cells.items()):
        result[f"{fmt}|{mode}"] = {k: (dict(v) if isinstance(v, Counter) else v) for k, v in c.items()}
    json.dump(result, open(outp, "w"), indent=1)
    for key, c in result.items():
        print(key, json.dumps({k: c[k] for k in ("games", "finished", "crashes", "rejected", "sets_checked", "field_mismatch", "spread_present", "other_present", "parser_vs_showdown_disagree", "opponent_request_seen")}))


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
