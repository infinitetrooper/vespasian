'use strict';
// One decision with C1 handling. decide(game, side, decider) asks the decider for a choice from the
// player's own input and the legal list; if Showdown refuses it as [Unavailable choice] (something the
// player had not been shown), the refused option is removed, the player is shown the updated request
// and chooses again [C1]. Every refusal is counted by the Game and kept in its replay record.
//
//   decider.decide({request, view, legal, exclude, factInput}) -> {choice}
//     factInput: () => game.factInput(side), the player's calculator input (engine/src/calc/state.js), read only
//     when called (the max-damage bot reads it at turn decisions; the random bot ignores it) (check 3.8, U14)
//   decide(...) -> {choice, tries, refused: [{choice, kind}]}
//
// An [Invalid choice] is never expected (check 1.2a counts them); if one happens it is counted by the
// Game, removed the same way so the game can go on, and reported in `refused`.

const MAX_TRIES = 64;

function decide(game, side, decider) {
	const exclude = [];
	const refused = [];
	for (let tries = 1; tries <= MAX_TRIES; tries++) {
		const {request, view} = game.playerInput(side);
		const legal = game.legal(side);
		if (!legal.actions.length) {
			throw new Error(`${game.gameId} ${side}: no legal option left after ${refused.length} refusal(s)`);
		}
		const factInput = () => game.factInput(side);
		const {choice} = decider.decide({request, view, legal, exclude: exclude.slice(), factInput});
		const r = game.choose(side, choice);
		if (r.ok) return {choice, tries, refused};
		refused.push({choice, kind: r.kind, message: r.message});
		exclude.push(choice);
	}
	throw new Error(`${game.gameId} ${side}: no accepted choice in ${MAX_TRIES} tries`);
}

module.exports = {decide, MAX_TRIES};
