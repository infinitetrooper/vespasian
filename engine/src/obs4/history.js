'use strict';
// STUB (interface only), committed with the Phase 4 plan so tracks E1 and E2 can build at the same time
// (decisions.md, "Phase 4 tracks and interface stubs"). Track E2 replaces the body; the interface stays.
//
// History and counters of one player's view [C7] (checks 4.25a-b), built ONLY from that player's own view lines.
//   const {History} = require('./history');
//   const h = new History(side);          // 'p1' | 'p2': the viewer; 'own' = the viewer's side, 'opp' = the other
//   h.update(viewLines);                  // the player's new view lines, in order (as Game.viewLines gives them)
//   h.snapshot() -> {last: [T0, T1], mons: {'own:<key>' | 'opp:<key>': M}, field: F}
//     T0 = the last completed turn, T1 = the one before; each null when there is none yet, else
//       {turn, actions: {own: {a: A, b: A}, opp: {a: A, b: A}}, first: 'own:a' | 'own:b' | 'opp:a' | 'opp:b' | null}
//       A = {kind: 'move' | 'switch' | 'cant' | 'none', move (id or ''), target ('own:a' | ... | null), mega (bool),
//            damage: [{target, pct}]}   pct: HP lost as % of the target's HP, from the shown HP lines
//     M = {protectStreak, firstTurn (bool: its first turn on the field), lastMove (id or ''),
//          lock: {move, kind, turnsLeft (number | null when not shown)} | null}      key: base species id
//     F = {weather: {id, turnsLeft}, terrain: {id, turnsLeft}, trickRoom: {active, turnsLeft},
//          tailwind: {own: {active, turnsLeft}, opp: {active, turnsLeft}},
//          screens: {own: {reflect, lightscreen, auroraveil}, opp: {...}}   each {active, turnsLeft}}
//   A timer that depends on an opponent's item (Light Clay, the weather rocks, Terrain Extender) is an opponent
//   detail: under closed sheets it may use the item only once the item is revealed (decisions.md, "Phase 4 opponent
//   details that carry markers (4.11)").

class History {
	constructor(side) {
		if (side !== 'p1' && side !== 'p2') throw new Error(`History: bad side ${side}`);
		this.side = side;
	}

	update(_lines) {
		// STUB: track E2
	}

	snapshot() {
		// STUB: track E2. Empty history: no turns, no counters, no field timers.
		return {last: [null, null], mons: {}, field: {}};
	}
}

module.exports = {History};
