'use strict';
// The one place where a real battle is near the look-ahead (docs/think-ahead-plan.md 4.4, producer 2). It hands over text.
//
//   fromGame(game, side, observer, shadow, narrowing, {profile = null}) -> string
//       the root text of `side`'s present turn decision, from the worker's open-sheet path: game (engine/src/game.js),
//       the seat's Observer4 after it has observed this decision, its Shadow (engine/src/lookahead/shadow.js) fed the
//       same view lines, and its Narrowing (InGameNarrowing.narrowing(side)). Only the game's view-limited readers are
//       used: factInput, request, viewLines, and the player's own packed team. The battle is not touched.
//   newShadow(side, {rules}) -> Shadow
//
// The look-ahead's modules are loaded at the first call, never by requiring this file. Closed-sheet seats are
// BotPlayers and use producer 1 (engine/src/lookahead/root.js fromPlayer): the game's own reader knows the whole sheet.
// The worker's wiring is package LA4.

let root = null, Shadow = null;
function load() {
	if (!root) {
		root = require('./lookahead/root');
		({Shadow} = require('./lookahead/shadow'));
	}
}

function newShadow(side, {rules = 'open'} = {}) {
	load();
	return new Shadow(side, {rules});
}

function fromGame(game, side, observer, shadow, narrowing, {profile = null, plant = null} = {}) {
	load();
	if (observer.rules !== 'open') throw new Error('look-ahead: closed-sheet seats use fromPlayer (the game reader knows the whole sheet)');
	const {request, legal} = game.requestAndLegal(side);
	if (!request || legal.kind !== 'move') throw new Error('look-ahead: only turn decisions are looked ahead');
	const input = game.factInput(side);
	return root.rootText({side, rules: 'open', profile, team: game.packedTeams[side], input, request, refused: game._refused[side],
		remaining: root.remainingOf(narrowing, input), observer, shadow, lines: game.viewLines(side),
		plant: plant && (r => plant(r, game, side))}); // plant: TEST ONLY (harness/lookahead_leak.js)
}

module.exports = {fromGame, newShadow};
