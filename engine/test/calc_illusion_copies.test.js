'use strict';
// Phase 3's copy-based checks after the 8.4c leak fix (hunt round 1, Phase 3 run 2149-r01-3: 3.9b and 3.15b failed),
// written before the fix.
//
// Since the leak fix the state reader (engine/src/calc/state.js illusionShown) reads what the player was shown of an
// opponent's Illusion user from the battle log: its entry is read from the Pokémon only once a line named it as
// itself, and the side's Illusion marker goes off once a '|faint|' line named it. Two test-only battles read by the
// reader had no such history:
//   3.9b  the what-if copy (engine/src/reference/whatif.js) was made from a snapshot with its log emptied, so the
//         copy's input read a revealed (or revealed and fainted) Illusion user as never seen and its marker as on,
//         while the what-if input built from the real input (index.js applyWhatIf) kept both: 16 input mismatches;
//   3.15b the battle rebuilt from the input alone (engine/src/reference/rebuild.js) had only its own start in its
//         log, so its re-read had the same two differences: 6 reread mismatches.
// The truth is the original battle's read (the player did see those lines); the copies must read the same.

const test = require('node:test');
const assert = require('node:assert/strict');
const {P2_ILLUSION, turnOne} = require('./helpers/calc_fixtures');

const state = () => require('../src/calc/state');
const stateHarness = () => require('../src/harness/calc_state');
const RW = () => require('../src/reference/whatif');

const ZOROARK = 0; // P2_ILLUSION's sheet index of Zoroark-Hisui

let CALC = null;
function calc() {
	if (!CALC) CALC = require('../src/calc/binding').load({mode: 'verify'});
	return CALC;
}

/** Turn 1 Zoroark (disguised as Incineroar) attacks; turn 2 Earthquake ends the Illusion ('|replace|' names it). */
function revealed() {
	const b = turnOne({p2: P2_ILLUSION});
	b.turn('move protect, move protect', 'move shadowball 1, move protect');
	b.turn('move earthquake, move thunderbolt 2', 'move shadowball 1, move protect');
	const z = b.battle.p2.pokemon.find(p => p.set === b.battle.p2.team[ZOROARK]);
	assert.ok(!z.illusion && !z.fainted && b.battle.log.some(l => l.startsWith('|replace|p2a: Zoroark|')), 'Illusion ended');
	return {b, z};
}

/** Revealed, then fainted as itself (poison at the turn's end): '|faint|p2a: Zoroark'; p2 then sends Garchomp. */
function faintedAsItself({replaced}) {
	const {b, z} = revealed();
	z.sethp(1);
	z.setStatus('psn');
	b.turn('move protect, move protect', 'move shadowball 1, move protect'); // Zoroark is locked into Shadow Ball
	assert.ok(z.fainted && b.battle.log.includes('|faint|p2a: Zoroark'), 'Zoroark fainted as itself');
	if (replaced) b.turn(null, 'switch 3');
	return {b, z};
}

/** Revealed, then switched out (Garchomp in): a revealed Illusion user on the bench. */
function revealedBenched() {
	const {b, z} = revealed();
	b.turn('move protect, move protect', 'switch 3, move protect');
	assert.ok(!z.isActive && !z.fainted);
	return {b, z};
}

const CASES = [
	['revealed, on the field', () => revealed()],
	['revealed, then benched', () => revealedBenched()],
	['fainted as itself, still in its slot', () => faintedAsItself({replaced: false})],
	['fainted as itself, replaced', () => faintedAsItself({replaced: true})],
];

for (const [name, make] of CASES) {
	test(`3.9b: a what-if copy reads the opponent's Illusion user as the player was shown it (${name})`, () => {
		const {b} = make();
		const orig = state().readState(b.battle, 'p1', {trueSpreads: true});
		assert.equal(orig.sides.p2.mons[ZOROARK].inPlay, true, 'the player was shown Zoroark as itself');
		const bench = b.battle.p1.pokemon.findIndex(p => !p.isActive && !p.fainted);
		const c = RW().withSwitch(b.battle, {slot: 'p1a', bench, effects: false});
		// the copy's input in the original's sheet order (a copy lists the team in its own order)
		const {remap} = require('../src/harness/calc_whatif');
		const copy = remap(state().readState(c.battle, 'p1', {trueSpreads: true}), c.battle, b.battle, orig);
		// p1's own switch changes nothing of p2's side as p1 reads it
		assert.deepEqual(copy.sides.p2, orig.sides.p2);
	});

	test(`3.9b: every computed bench what-if fact equals its copy (${name})`, () => {
		const {b} = make();
		const {factsFromInput} = require('../src/calc/index');
		const {WhatIfChecker} = require('../src/harness/calc_whatif');
		const input = state().readState(b.battle, 'p1', {trueSpreads: true});
		const f = factsFromInput(calc(), input, {trueSpreads: true});
		const checker = new WhatIfChecker(calc());
		checker.position(b.battle, 'p1', input);
		let compared = 0;
		for (const grp of ['theirToMyBench', 'myToTheirNonActive']) {
			for (const x of f.groups[grp] || []) {
				if (x.notComputed) continue;
				const r = checker.check(x);
				if (r.status === 'noCopy') continue;
				compared++;
				assert.equal(r.status, 'equal', `${grp} ${x.attacker}>${x.target} ${x.move}: ${JSON.stringify(r.diffs)}`);
			}
		}
		if (!input.sides.p2.illusion) assert.ok(compared > 0, 'facts were compared');
	});

	test(`3.15b: the battle rebuilt from the input reads back to the same input (${name})`, () => {
		const {b} = make();
		const inputT = state().readState(b.battle, 'p1', {trueSpreads: true});
		const r = stateHarness().roundTrip(b.battle, inputT, 'p1');
		assert.equal(r.reread, 0, JSON.stringify(r.examples));
		assert.equal(r.mismatches, 0, JSON.stringify(r.examples));
	});
}

test('3.15b: the Illusion marker read back from a rebuilt battle follows the input (on until seen fainting as itself)', () => {
	for (const [make, marker] of [[() => revealed(), true], [() => faintedAsItself({replaced: true}), false]]) {
		const {b} = make();
		const inputT = state().readState(b.battle, 'p1', {trueSpreads: true});
		assert.equal(inputT.sides.p2.illusion, marker);
		const rebuilt = require('../src/reference/rebuild').rebuildBattle(inputT);
		assert.equal(state().readState(rebuilt, 'p1', {trueSpreads: true}).sides.p2.illusion, marker);
	}
});
