'use strict';
// Test helper (not product code): stub calculators for check 3.13a ("against a stub calculator the
// harness fails") and 3.13d (a skipped or errored comparison fails the run). They have the same shape as
// the real calculator handle returned by engine/src/calc/binding.js (load()):
//   calc.damage(input, {attacker, target, move, hit}) -> {kind, rolls[16], critRolls[16], typeMod, accuracy,
//                                                         notComputed: false | {cause}}
// where attacker / target are slot ids ('p1a', 'p2b', ...), move a move id, input the state reader's output.

/** Always answers 16 zeros and 16 zeros: wrong for every real attack. */
const zeros = {
	binding: 'stub',
	damage() {
		return {kind: 'damage', rolls: new Array(16).fill(0), critRolls: new Array(16).fill(0), typeMod: 0,
			accuracy: 100, notComputed: false};
	},
};

/** Answers only 15 values: the comparison must not be counted, and the run must fail (3.13d). */
const short = {
	binding: 'stub-short',
	damage() {
		return {kind: 'damage', rolls: new Array(15).fill(1), critRolls: new Array(16).fill(1), typeMod: 0,
			accuracy: 100, notComputed: false};
	},
};

/** Throws on every call: the run must fail (3.13d). */
const throwing = {
	binding: 'stub-throwing',
	damage() { throw new Error('stub calculator: planted error'); },
};

module.exports = {zeros, short, throwing};
