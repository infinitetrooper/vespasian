'use strict';
// The per-game team-order and move-order shuffle (check 4.26a). Moved out of engine/src/worker.js unchanged
// (decisions.md, "Phase 4 shuffle function (4.26)"); the worker requires it from here.
//   shuffleTeam(packed, rng) -> packed           the team's order and each set's move order shuffled (Rng from rng.js)
//   gameShuffle({p1, p2}, gameSeed) -> {p1, p2}  what the worker does for a game with shuffle on: one Rng seeded
//                                                ((gameSeed >>> 0) ^ 0x2545f491) >>> 0, p1's team then p2's

const {Teams} = require('pokemon-showdown');
const {Rng} = require('./rng');

/** The same packed team with its order and each set's move order shuffled (seeded). */
function shuffleTeam(packed, rng) {
	const sets = Teams.unpack(packed);
	if (!sets) throw new Error('shuffle: team does not unpack');
	const shuffle = arr => {
		for (let i = arr.length - 1; i > 0; i--) {
			const j = rng.int(i + 1);
			[arr[i], arr[j]] = [arr[j], arr[i]];
		}
		return arr;
	};
	for (const set of sets) set.moves = shuffle(set.moves.slice());
	return Teams.pack(shuffle(sets));
}

/** Both teams of one game shuffled from the game seed, exactly as the worker does it. */
function gameShuffle(teams, gameSeed) {
	const rng = new Rng(((gameSeed >>> 0) ^ 0x2545f491) >>> 0);
	return {p1: shuffleTeam(teams.p1, rng), p2: shuffleTeam(teams.p2, rng)};
}

module.exports = {shuffleTeam, gameShuffle};
