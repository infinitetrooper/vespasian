"""Realistic Regulation M-D teams from public team data (docs/realistic-teams.md; decisions.md, "MD V2's training teams
come from public team data").

    python -m vespasian.realteams fetch DATA        usage files, public replays and tournament standings
                                                    -> DATA/usage, DATA/replays, DATA/tournaments
    python -m vespasian.realteams knowledge DATA    what they say about each form   -> DATA/knowledge.json
    python -m vespasian.realteams batch DATA OUT.jsonl --count N --floor K [--known OLD.jsonl ...]
    python -m vespasian.realteams check OUT.jsonl   the marks of a batch; exit 0 only if all hold

A batch is one {"packed", "weight", "source"} a line: the hand-over format of `vespasian.league.teampool add`. Beside it
OUT.jsonl.detail keeps each team as plain data with its id and six, which a later batch reads (--known) so that it holds
only new teams. DATA is a scratch folder outside the repo: the downloads are not ours to pass on.
"""
