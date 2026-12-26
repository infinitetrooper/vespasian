"""Every pass mark and check size of the team builder in one place, copied from docs/team-builder-plan.md (section 2;
C15 from 5.6). Tests and `verify` read them from here, never from literals. Marks are frozen: a miss is reported,
not tuned away.

`full` holds the sizes of a formal check, `fast` the smoke-test sizes of `verify --fast` (never a formal result).
"""
from __future__ import annotations

from types import MappingProxyType


def _ro(d: dict) -> MappingProxyType:
    return MappingProxyType({k: _ro(v) if isinstance(v, dict) else v for k, v in d.items()})


# plan 3.3: legal in Reg M-D, with no set in Showdown's random-doubles generator
NEWCOMERS = ("grumpig", "flygon", "zangoose", "seviper", "kecleon", "regirock", "regice", "registeel", "latias",
             "latios", "porygonz", "heatran", "regigigas", "cryogonal", "cobalion", "terrakion", "virizion",
             "greninjabond", "regieleki", "regidrago", "grafaiai", "flamigo", "dondozo", "tatsugiri")

# docs/v2-plan.md 2.2: the marks of a team pack, read by pack.py
PACK = _ro({
    "min_train_top": 2,             # every form is in at least this many train `top` teams ...
    "min_heldout": 1,               # ... and in this many held-out teams of any section
    "six_cap": {"train": 0.02, "heldout": 0.04},    # no six has more of a split's `top` weight than this
    "cap_rounds": 1000,             # how often the caps are gone over before what is left is left to the floors
    "elo_doubles": 100,             # this much more Elo doubles a global best team's weight
    "elo_half": 0.5,                # the share of the mass that goes by Elo; the rest is even over the forms
    "weight_error": 1e-9,           # how far a sum or a weight may be from its value
})

GROUPS = ("top train", "top heldout", "mutant train", "legal train", "legal heldout")
# How narrow a pack may be (docs/verification/v2/w12a.md has the measurements). "effective" teams or sixes: 1 / the sum of
# the squared weights. The marks lie between the pack that a review found too narrow (first number) and one of the search
# that was mended for it (second), both with the synthetic judge at full size:
#   effective teams    top train 1,669 and 871: this mark only stops a search that kept next to nothing.
#                      top heldout 40 and 189: the 100 keep the chance of meeting the same held-out team twice below 1%.
#                      mutant and legal: every team weighs the same, so this counts teams; about a third of what is asked for.
#   effective sixes    top train 7.8 and 257, mutant 9.6 and 324, top heldout 32 and 63: at the marks the two teams of a
#                      training game share all six Pokemon in at most 1% of games, those of a held-out one in 2.5%.
#   forms              all of them everywhere, but only 90% where random teams are drawn for them (`legal` held out).
#   max_elo_gap        268 and 90. 100 Elo is the step that doubles a team's weight; two teams that far apart score 64 to 36.
# The next three came with a second review (docs/verification/v2/w13.md): the first pack of each judge A and B was one core of
# six Pokemon with changes, and passed all of the above. First number: those two packs; second: the ones made after the fix.
#   max_form           0.99 and 0.50. The most common form's share of a train section. pack.FORM_CAP asks for 0.5, and the
#                      search holds enough other teams to reach it; above 0.6 it did not.
#   max_same_4         0.65, 0.49 and 0.13, 0.11. The share of training games whose two teams have four or more forms in common.
#                      0.2 is one game in five, above both good packs and less than half of the better bad one.
#   max_near           0.37 and 0.03, 0.00. The share of the held-out top teams, by weight, with five or six sets of one train
#                      team: a match on those says nothing about teams that were not trained on. At most one in ten.
# A test pack has a hundredth of the teams, so its marks only say that no group is empty or a single team.
PACK_FLOORS = _ro({
    "real": {"effective": dict(zip(GROUPS, (300, 100, 5000, 3000, 300))), "sixes": dict(zip(GROUPS, (100, 40, 100, 3000, 300))),
             "forms": dict(zip(GROUPS, (1.0, 1.0, 1.0, 1.0, 0.9))), "max_elo_gap": 100,
             "max_form": 0.6, "max_same_4": 0.2, "max_near": 0.1},
    "test": {"effective": dict(zip(GROUPS, (20, 5, 20, 10, 1))), "sixes": dict(zip(GROUPS, (10, 3, 5, 5, 1))),
             "forms": dict(zip(GROUPS, (1.0, 0.0, 0.0, 0.0, 0.0))), "max_elo_gap": None,
             "max_form": None, "max_same_4": None, "max_near": None},
})

THRESHOLDS = _ro({
    # ---- the legal list and teams ---------------------------------------------------------------------------------
    "C1": {"min_forms": 280, "max_forms": 295, "pool": 100, "newcomers": NEWCOMERS, "items": 178, "stones": 85},
    "C2": {"full": {"teams": 10_000}, "fast": {"teams": 1_000},
           "max_redraw_rate": 0.01, "min_form_count": 50, "min_item_count": 1},
    "C3": {"full": {"children": 10_000, "per_operator": 1_000}, "fast": {"children": 600, "per_operator": 60},
           "max_violations": 0},
    "C4": {"full": {"teams": 1_000}, "fast": {"teams": 100}, "max_mismatches": 0},
    "C5": {"full": {"teams": 2_000}, "fast": {"teams": 200}, "max_failures": 0},
    # ---- rating and search ----------------------------------------------------------------------------------------
    # strength_sd and draws are this build's: the plan leaves the spread of the known strengths open
    "C6": {"strength_sd": 200, "draws": 5, "teams": 200, "opponents": 16, "games": 8, "full_max_error": 5.0, "sparse_max_error": 10.0,
           "sampled_min_spearman": 0.90},
    "C7": {"full": {"seeds": (1, 2, 3), "survivors": 200, "children": 600, "generations": 30},
           "fast": {"seeds": (1,), "survivors": 40, "children": 120, "generations": 5},
           "species": 24, "moves": 12, "learn": 8, "items": 8, "random_teams": 20_000, "min_gap_share": 0.80},
    "C8": {"full": {"survivors": 500, "children": 1_500, "generations": 10, "random_teams": 20_000},
           "fast": {"survivors": 60, "children": 180, "generations": 6, "random_teams": 500},
           "judge_seed": 1, "noise": 1.0, "progress_generation": 5, "min_progress": 0.60},
    "C9": {"max_shared_keys": 0},
    "C10": {"kill_after_generation": 2, "sizes": {"survivors": 60, "children": 180, "immigrants": 20, "generations": 7}},
    # ---- the judge on the real model ------------------------------------------------------------------------------
    "C11": {"pairs": 200, "min_outside_share": 0.5, "max_errors": 0, "tolerance": 1e-6},
    "C12": {"games": 20, "blocks": 40},
    "C13": {"games": 200, "max_tainted": 0, "max_discarded": 0, "one_pass_share": 1.0},
    # 4.9: the verdict marks, and the synthetic judge's noise in C14
    "C14": {"full": {"teams": 40, "games": 10}, "fast": {"teams": 6, "games": 2}, "judge_seed": 1, "noise": 0.3,
            "pass": {"min_rank": 0.60, "min_skill": 0.02, "max_gap": 0.08},
            "weak": {"min_rank": 0.30, "min_skill": 0.0}},
    # ---- tournaments (5.6) ----------------------------------------------------------------------------------------
    "C15": {"best_of_three": {"p": 0.6, "sets": 200_000, "expected": 0.648, "tolerance": 0.004},
            "fair_field": {"entries": 128, "tournaments": 2_000, "day2_share": 37 / 256, "tolerance": 0.015,
                           "min_p": 0.001},
            # rock, paper, scissors: the rates of a very large field, worked out without the simulator
            "cycle": {"p": 0.8, "field": (40, 40, 20), "tournaments": 2_000, "max_elo_gap": 1.0,
                      "cut_rates": (0.0105, 0.0150, 0.1126), "tolerance": 0.01},
            "bad_matchup": {"field": 128, "copies": (0, 10, 30), "average_teams": 17, "tournaments": 2_000},
            "odd_field": {"entries": 33, "tournaments": 200},
            "bracket": {"qualifiers": (5, 8, 11, 16)},
            "speed": {"field": 512, "teams": 100, "tournaments": 200, "min_per_s": 20}},
    # ---- the whole pipeline ---------------------------------------------------------------------------------------
    "C16": {"teams": 60, "generations": 3, "finalists": 20, "top": 10, "games_per_pair": 2, "tournaments": 200,
            "field": 32, "max_minutes": 20},
    "C17": {"preview_seconds": 180, "games": 200, "min_pairs_per_s": 60, "min_games_per_s": 3},
    "C18": {"max_changed_files": 0},
    "C19": {"full": {"teams": 500}, "fast": {"teams": 60}, "max_mismatches": 0},
    "C20": {"judges": 4},
    # ---- local, after V1 (2.2) ------------------------------------------------------------------------------------
    "L3": {"pairs": 200, "shuffles": 8, "max_sd": ((0.02, 1), (0.05, 2), (None, 4))},
    "L4": {"min_progress": 0.55, "progress_generation": 5},
    "L5": {"min_spearman": 0.50, "max_optimism": 0.05},
    "L7": {"min_p1_rate": 0.47, "max_p1_rate": 0.53},
})
