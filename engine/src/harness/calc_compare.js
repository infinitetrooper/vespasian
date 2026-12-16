'use strict';
// TEST ONLY. The comparison harness (checks 3.13a, 3.13d; used by every Phase 3 damage harness).
//
// compareCases({cases, calculator, readInput?, dealt = false, checkLive = true}) -> tally summary
//   cases: [{battle, attacker, target, move, hit?, targetHp?}]  battle = a live Showdown Battle
//   calculator: a handle with damage(input, {attacker, target, move, hit}) (the binding's, or a stub)
//   readInput(battle, side) -> the calculator's input for the attacker's side; default: the state reader
//     with the true spreads known (engine/src/calc/state.js, readState(battle, side, {trueSpreads: true}))
//   dealt: also compare the values after Showdown's Damage event and HP cap (3.2c)
//   checkLive: the live battle must be unchanged by the reference, the reader and the calculator (it is
//     serialized before and after each case; a change is an error, which fails the run)
// For each case the reference (Showdown's own damage function on a copy, roll and crit forced) and the
// calculator are run and compared exactly (engine/src/calc/compare.js). An error on either side, an
// incomplete answer or a changed live battle is never dropped: it fails the run (3.13d). The summary is the
// tally's: {compared, mismatches, uncounted, errors, notComputed, passed, notComputedCauses, examples}.

const {Reference} = require('../reference/damage');
const {compareDamage, Tally} = require('../calc/compare');

function defaultReadInput(battle, side) {
	// Loaded only when used: the state reader is built in a later unit (U2).
	const {readState} = require('../calc/state');
	return readState(battle, side, {trueSpreads: true});
}

function liveState(battle) {
	return JSON.stringify(battle.toJSON());
}

function compareCases({cases, calculator, readInput = defaultReadInput, dealt = false, checkLive = true}) {
	if (!Array.isArray(cases)) throw new Error('compareCases: cases must be an array');
	if (!calculator || typeof calculator.damage !== 'function') throw new Error('compareCases: no calculator');
	const tally = new Tally();
	const refs = new Map(); // battle -> {reference, state}: one snapshot per battle while it is unchanged
	for (const c of cases) {
		const {battle, attacker, target, move} = c;
		const hit = c.hit || 1;
		const context = {attacker, target, move, hit};
		let before = null;
		try {
			before = checkLive ? liveState(battle) : null;
			let entry = refs.get(battle);
			if (!entry || (checkLive && entry.state !== before)) {
				entry = {reference: new Reference(battle), state: before};
				refs.set(battle, entry);
			}
			const ref = entry.reference.damage({attacker, target, move, hit, targetHp: c.targetHp});
			const input = readInput(battle, attacker.slice(0, 2));
			const out = calculator.damage(input, {attacker, target, move, hit});
			tally.add(compareDamage(ref, out, {dealt}), context);
		} catch (err) {
			tally.error(err, context);
		}
		if (checkLive) {
			let after;
			try {
				after = liveState(battle);
			} catch (err) {
				tally.error(err, {...context, stage: 'live battle check'});
				continue;
			}
			if (before !== null && after !== before) {
				tally.error(new Error('the live battle changed during the comparison'), context);
			}
		}
	}
	return tally.summary;
}

module.exports = {compareCases};
